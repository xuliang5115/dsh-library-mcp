"""Vector retrieval and cross-encoder reranking for the library.

Two halves that both degrade quietly when the local model service is down:

* an index (`build`) that stores one bge-m3 vector per passage block in
  `catalog/knowledge.sqlite3`, keyed like every other library table by
  (document id, pdf_page, block);
* a query path (`search`) that ranks the stored vectors by cosine and can
  rerank the top candidates with bge-reranker-v2-m3.

The service is `tools/ml_service.py` (FastAPI on 8077). It normally runs on the
GB10 box and falls back to this Windows machine; `LIBRARY_ML_URL` pins one
address, otherwise the candidates are probed in order on first use.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
import urllib.error
import urllib.request

import numpy as np

def _candidates():
    """LIBRARY_ML_URLS (comma separated), then LIBRARY_ML_URL, then localhost."""
    raw = os.environ.get("LIBRARY_ML_URLS", "")
    single = os.environ.get("LIBRARY_ML_URL", "")
    if not (raw or single):
        try:
            import knowledge
            raw = knowledge.setting("LIBRARY_ML_URLS", "") or ""
            single = knowledge.setting("LIBRARY_ML_URL", "") or ""
        except (ImportError, AttributeError):
            pass
    urls = [url.strip().rstrip("/") for url in f"{raw},{single}".split(",") if url.strip()]
    urls.append("http://127.0.0.1:8077")
    return tuple(dict.fromkeys(urls))


CANDIDATES = _candidates()
# The model service is LAN traffic; the machine-wide HTTP proxy cannot reach it.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_active = {"url": None, "at": 0.0}
TTL = 30.0  # seconds; a dead GB10 costs one slow probe per half minute, not per query

EMBED_MODEL = os.environ.get("LIBRARY_EMBED_MODEL", "BAAI/bge-m3")
BATCH = 32
MIN_CHARS = 40
SKIP_KINDS = {"equation", "chart", "image", "table"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS vectors(
    id TEXT NOT NULL, pdf_page INTEGER NOT NULL, block INTEGER NOT NULL,
    kind TEXT, section TEXT, body TEXT, asset TEXT,
    model TEXT NOT NULL, dim INTEGER NOT NULL, vec BLOB NOT NULL,
    PRIMARY KEY(id,pdf_page,block)
);
CREATE INDEX IF NOT EXISTS vectors_by_document ON vectors(id);
"""


def _service(timeout=0.6, refresh=False):
    """Return the first candidate that answers /health, caching the choice."""
    now = time.monotonic()
    if not refresh and now - _active["at"] < TTL:
        return _active["url"]
    for url in CANDIDATES:
        try:
            with _OPENER.open(url + "/health", timeout=timeout) as response:
                if json.loads(response.read().decode("utf-8")).get("ok", False):
                    _active.update(url=url, at=now)
                    return url
        except (urllib.error.URLError, OSError, ValueError):
            continue
    _active.update(url=None, at=now)
    return None


def _post(path, payload, timeout=120):
    url = _service() or CANDIDATES[0]
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url + path, data=data, method="POST",
                                     headers={"Content-Type": "application/json"})
    with _OPENER.open(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def available(timeout=1.5):
    """True when some model service answers; never raises."""
    return _service(timeout) is not None


def embed(texts, timeout=180):
    vectors = []
    for start in range(0, len(texts), BATCH):
        chunk = [text[:6000] for text in texts[start:start + BATCH]]
        answer = _post("/embed", {"texts": chunk}, timeout=timeout)
        vectors.extend(answer["vectors"])
    return np.asarray(vectors, dtype=np.float32)


def rerank(query, documents, top_n=None, timeout=180):
    if not documents:
        return []
    answer = _post("/rerank", {"query": query, "documents": [d[:3000] for d in documents],
                               "top_n": top_n}, timeout=timeout)
    return answer["scores"]


def ensure(db):
    db.executescript(SCHEMA)
    db.commit()


def pending(db):
    """Passages that carry enough prose to embed and have no vector yet."""
    rows = db.execute("""
        SELECT p.id, p.pdf_page, p.block, p.kind, p.section, p.body, p.asset
        FROM passages p
        LEFT JOIN vectors v ON v.id=p.id AND v.pdf_page=p.pdf_page AND v.block=p.block
        WHERE v.vec IS NULL AND length(p.body)>=? AND p.kind NOT IN ('equation','chart','image','table')
        ORDER BY p.id, p.pdf_page, p.block""", (MIN_CHARS,))
    return [dict(row) for row in rows]


def build(db, log=None, limit=None):
    """Embed every passage that has no vector yet. Returns a small report."""
    ensure(db)
    todo = pending(db)
    if limit is not None:
        todo = todo[:limit]
    written = 0
    for start in range(0, len(todo), BATCH):
        batch = todo[start:start + BATCH]
        vectors = embed([row["body"] for row in batch])
        db.executemany(
            "INSERT OR REPLACE INTO vectors(id,pdf_page,block,kind,section,body,asset,model,dim,vec) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            [(row["id"], row["pdf_page"], row["block"], row["kind"], row["section"] or "",
              row["body"], row["asset"] or "", EMBED_MODEL, int(v.shape[0]), v.tobytes())
             for row, v in zip(batch, vectors)])
        db.commit()
        written += len(batch)
        if log:
            log(written, len(todo))
    return {"embedded": written, "remaining": len(todo) - written, "model": EMBED_MODEL}


_CACHE = {}


def _load(db):
    """Rows plus the whole matrix, cached per database state.

    Reading every vector back from SQLite costs ~0.3 ms per row, which is the
    whole query budget once a library reaches tens of thousands of blocks; the
    matrix is therefore loaded once and filtered in memory afterwards.
    """
    stamp = tuple(db.execute(
        "SELECT count(*), coalesce(max(rowid),0), coalesce(sum(length(vec)),0) FROM vectors").fetchone())
    path = db.execute("PRAGMA database_list").fetchone()[2] or ""
    key = (path, stamp)
    cached = _CACHE.get(key)
    if cached:
        return cached
    rows = db.execute("SELECT id,pdf_page,block,kind,section,body,asset,dim,vec FROM vectors").fetchall()
    if not rows:
        return [], np.zeros((0, 0), dtype=np.float32)
    matrix = np.vstack([np.frombuffer(row["vec"], dtype=np.float32) for row in rows])
    if len(_CACHE) >= 2:
        _CACHE.clear()
    _CACHE[key] = (rows, matrix)
    return rows, matrix


def search(db, text, limit=8, doc_id=None, rerank_top=None):
    """Cosine ranking over stored vectors, optionally reranked by a cross-encoder."""
    rows, matrix = _load(db)
    if not rows:
        return {"mode": "vector", "hits": [], "note": "no vectors stored; run tools/knowledge.py embed"}
    query = embed([text])[0]
    metadata = {row["document"]: dict(row) for row in db.execute(
        "SELECT substr(id,1,8) AS document, title, source FROM documents")}
    scores = matrix @ query.astype(np.float32)
    if doc_id:
        keep = np.array([row["id"] == doc_id for row in rows], dtype=bool)
        if not keep.any():
            return {"mode": "vector", "hits": [], "note": f"no vectors for {doc_id[:8]}"}
        scores = np.where(keep, scores, np.float32(-1.0))
    order = np.argsort(-scores)[: max(limit * 4, 20)]
    hits = []
    for index in order:
        row = rows[int(index)]
        info = metadata.get(row["id"][:8], {})
        hits.append({"document": row["id"][:8], "pdf_page": row["pdf_page"], "block": row["block"],
                     "kind": row["kind"], "section": row["section"], "score": round(float(scores[index]), 4),
                     "title": info.get("title", ""), "source": info.get("source", ""),
                     "excerpt": (row["body"] or "")[:600], "asset": row["asset"] or ""})
    mode = "vector"
    if rerank_top:
        top = hits[:rerank_top]
        scores_text = rerank(text, [hit["excerpt"] for hit in top])
        for hit, score in zip(top, scores_text):
            hit["vector_score"] = hit["score"]
            hit["score"] = round(float(score), 4)
        top.sort(key=lambda hit: -hit["score"])
        hits = top + hits[rerank_top:]
        mode = "vector+rerank"
    return {"mode": mode, "model": EMBED_MODEL, "hits": hits[:limit]}


def status(db):
    try:
        total = db.execute("SELECT count(*) FROM vectors").fetchone()[0]
        docs = db.execute("SELECT count(DISTINCT id) FROM vectors").fetchone()[0]
    except sqlite3.Error:
        total = docs = 0
    return {"vectors": total, "documents": docs, "model": EMBED_MODEL, "service": available()}
