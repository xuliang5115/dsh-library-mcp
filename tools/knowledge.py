"""Search this library by title, passage and PDF page."""
import argparse
from contextlib import closing
from difflib import SequenceMatcher
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

SCRIPT_DIR = Path(__file__).resolve().parent.parent


def _read_env(path: Path) -> dict:
    values: dict = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _boot() -> dict:
    """Settings known before the root is: $LIBRARY_CONFIG, then library.env beside the code."""
    values = _read_env(Path(os.environ.get("LIBRARY_CONFIG") or (SCRIPT_DIR / "library.env")))
    if os.environ.get("LIBRARY_CONFIG"):
        values.update(_read_env(SCRIPT_DIR / "library.env"))
    return values


_BOOT = _boot()
ROOT = Path(os.environ.get("LIBRARY_ROOT") or _BOOT.get("LIBRARY_ROOT") or SCRIPT_DIR)


def env_file() -> dict:
    """Read KEY=value pairs from $LIBRARY_CONFIG, <root>/library.env and library.env beside the code."""
    values = dict(_read_env(SCRIPT_DIR / "library.env"))
    values.update(_read_env(ROOT / "library.env"))
    explicit = os.environ.get("LIBRARY_CONFIG")
    if explicit:
        values.update(_read_env(Path(explicit)))
    return values


def setting(name, default=None):
    """Environment variable, then library.env, then the default."""
    return os.environ.get(name) or env_file().get(name) or default
STORE = ROOT / "store"
DB = Path(os.environ.get("LIBRARY_DB") or ROOT / "catalog/knowledge.sqlite3")
_NEARBY = ROOT.parent / "papers"
_DEFAULT_SOURCE = (_NEARBY if _NEARBY.is_dir()
                   else Path.home() / "papers")
SOURCE = Path(setting("LIBRARY_SOURCE", str(_DEFAULT_SOURCE)))
SCHEMA = """
CREATE TABLE IF NOT EXISTS documents(
    id TEXT PRIMARY KEY, title TEXT, topic TEXT, folder TEXT, source TEXT,
    reading_index TEXT, pages INTEGER, kind TEXT
);
CREATE TABLE IF NOT EXISTS page_lookup(
    rowid INTEGER PRIMARY KEY, id TEXT NOT NULL, pdf_page INTEGER NOT NULL, block INTEGER NOT NULL,
    UNIQUE(id,pdf_page,block)
);
CREATE VIRTUAL TABLE IF NOT EXISTS passages USING fts5(
    id UNINDEXED, pdf_page UNINDEXED, block UNINDEXED, kind UNINDEXED,
    title, section, body, terms, asset UNINDEXED, bbox UNINDEXED,
    tokenize='unicode61'
);
"""

def object_path(sha):
    if not re.fullmatch("[0-9a-f]{64}", sha):
        raise ValueError("Invalid document SHA-256")
    return STORE / sha[:2] / sha[2:4] / sha

def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))

def terms(text):
    grams = []
    for token in re.findall(r"[a-zA-Z0-9]+|[\u3400-\u9fff]+", text.lower()):
        if re.match(r"[\u3400-\u9fff]", token) and len(token) > 1:
            grams.extend(token[i:i+2] for i in range(len(token)-1))
        else:
            grams.append(token)
    return grams

# Function words carry little retrieval signal and crowd out content words in a
# long natural-language question. Kept deliberately short: method descriptions
# use words such as "through", "before" and "using" too often to discard safely.
_STOPWORDS = frozenset((
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "but", "by",
    "can", "could", "did", "do", "does", "for", "from", "had", "has", "have",
    "having", "he", "her", "here", "hers", "him", "his", "how", "i", "if", "in",
    "into", "is", "it", "its", "may", "me", "might", "more", "most", "my", "no",
    "nor", "not", "of", "on", "or", "our", "ours", "out", "over", "should", "so",
    "some", "such", "than", "that", "the", "their", "them", "then", "there",
    "these", "they", "this", "those", "to", "too", "under", "up", "was", "we",
    "were", "what", "when", "where", "which", "while", "who", "whom", "why",
    "will", "with", "would", "you", "your",
))


def query_terms(text, limit=24):
    """Distinct searchable terms for a query, ignoring English function words.

    A natural-language question can have more unique words than the keyword cap.
    Dropping function words first keeps the informative words; if a query is
    still longer, the first `limit` terms are used rather than rejecting it.
    """
    words = list(dict.fromkeys(terms(text)))
    useful = [word for word in words if word not in _STOPWORDS]
    return (useful or words)[:limit]

def relative(path):
    return path.relative_to(ROOT).as_posix()

def repairs(folder):
    """Read ordered text replacements, ignoring an unreadable or invalid sidecar."""
    try:
        data = read(folder / "text-repairs.json")
        if not re.fullmatch("[0-9a-f]{64}", data["source_sha256"]):
            return {}
        if not isinstance(data["repairs"], list):
            return {}
        result = {}
        for entry in data["repairs"]:
            page, block = entry["pdf_page"], entry["block"]
            old, new = entry["from"], entry["to"]
            if (type(page) is not int or page < 1 or type(block) is not int or block < 1
                    or not isinstance(old, str) or not old or not isinstance(new, str)):
                return {}
            result.setdefault((page, block), []).append((old, new))
        return result
    except (OSError, ValueError, TypeError, KeyError):
        return {}

def rows(folder, title, *, apply_repairs=True):
    substitutions = repairs(folder) if apply_repairs else {}
    for payload in (folder/"structured_content.json", folder/"parsed/structured_content.json"):
        if payload.is_file():
            break
    else:
        import fitz
        with fitz.open(folder/"paper.pdf") as pdf:
            for page in pdf:
                for block, data in enumerate(page.get_text("blocks", sort=True), 1):
                    text = data[4].strip()
                    if text and data[-1] == 0:
                        for old, new in substitutions.get((page.number+1, block), ()):
                            text = text.replace(old, new, 1)
                        yield (page.number+1,block,"text",title,"",text,"",json.dumps(data[:4]))
        return
    section = ""
    reviewed_file = folder / "reviewed-formulas.json"
    reviewed = read(reviewed_file) if reviewed_file.is_file() else {}
    for page in read(payload)["pages"]:
        number = page["page_idx"] + 1
        for block, item in enumerate(page["blocks"], 1):
            kind = item["type"]
            if kind in {"header","footer","page_number","aside_text"}:
                continue
            text = item.get("content") or ""
            if kind == "equation" and reviewed:
                label = re.search(r"\\tag\s*\{\s*([0-9.]+)\s*\}", text)
                if label and label[1] in reviewed:
                    tag = label[1]
                    text = reviewed[tag] + "\\tag{" + tag + "}"
            captions = [c["content"] for c in item.get("captions", []) if c.get("content")]
            if captions:
                text = "\n".join([text, *captions]).strip()
            image = item.get("image_source")
            asset = ""
            if image:
                path = (payload.parent / image).resolve()
                if path.is_relative_to(folder) and path.is_file():
                    asset = relative(path) if path.is_relative_to(ROOT) else path.as_posix()
            if not text and not asset:
                continue
            if kind != "equation":
                for old, new in substitutions.get((number, block), ()):
                    text = text.replace(old, new, 1)
            if kind == "paragraph_title" and text:
                section = text
            yield (number,block,kind,title,section,text,asset,json.dumps(item.get("bbox")))

def upsert(db, sha, folder, title, topic, kind, source, page_count):
    old = db.execute("SELECT folder, kind FROM documents WHERE id=?", (sha,)).fetchone()
    if old and (old[0] == relative(folder) or (old[1] == "registered" and kind == "parsed")):
        return
    records = list(rows(folder,title))
    db.execute("DELETE FROM passages WHERE rowid IN (SELECT rowid FROM page_lookup WHERE id=?)", (sha,))
    db.execute("DELETE FROM page_lookup WHERE id=?", (sha,))
    index = folder / "INDEX.md"
    db.execute("INSERT OR REPLACE INTO documents VALUES (?,?,?,?,?,?,?,?)",
               (sha,title,topic,relative(folder),relative(source),relative(index) if index.exists() else "",
                page_count or max((x[0] for x in records),default=0),kind))
    db.executemany("INSERT INTO page_lookup(id,pdf_page,block) VALUES (?,?,?)",
                   [(sha,page,block) for page,block,*_ in records])
    keys = {(page,block):rowid for rowid,page,block in
            db.execute("SELECT rowid,pdf_page,block FROM page_lookup WHERE id=?", (sha,))}
    db.executemany("INSERT INTO passages(rowid,id,pdf_page,block,kind,title,section,body,terms,asset,bbox) VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
        (keys[page,block],sha,page,block,kind,title,section,text," ".join(terms(" ".join((title,topic,section,text)))),asset,bbox)
        for page,block,kind,title,section,text,asset,bbox in records
    ])

def add_parse(db, folder, name, manifest):
    source = folder / "source.pdf"
    if not source.is_file():
        raise FileNotFoundError(source)
    sha = manifest["source_sha256"]
    upsert(db,sha,folder,Path(name).stem,"","parsed",source,manifest.get("pages",0))

def register_parse(folder, name, manifest):
    with closing(sqlite3.connect(DB,timeout=15)) as db, db:
        db.executescript(SCHEMA)
        add_parse(db, folder, name, manifest)

def registered_papers():
    catalog = ROOT/"catalog/library.sqlite"
    with closing(sqlite3.connect(catalog.as_uri()+"?mode=ro", uri=True)) as db:
        return db.execute("SELECT sha256,folder,title,topic FROM papers").fetchall()

def rebuild():
    papers = registered_papers()
    registered = {}
    for job in (ROOT/"catalog/gb10-queue").glob("*.json"):
        row = read(job)
        registered[row["sha256"]] = row["name"]
    with closing(sqlite3.connect(DB,timeout=30)) as db, db:
        db.executescript(SCHEMA)
        db.execute("DELETE FROM passages")
        db.execute("DELETE FROM page_lookup")
        db.execute("DELETE FROM documents")
        for sha,location,title,topic in papers:
            folder = (ROOT/location).resolve()
            source = folder/"paper.pdf"
            if not folder.is_relative_to(ROOT/"library") or not source.is_file():
                raise ValueError(f"Invalid registered source: {location}")
            upsert(db,sha,folder,title,topic,"registered",source,0)
        for path in STORE.glob("[0-9a-f][0-9a-f]/[0-9a-f][0-9a-f]/*/manifest.json"):
            manifest = read(path)
            add_parse(db,path.parent,registered.get(manifest["source_sha256"],path.parent.name),manifest)
        return {"documents":db.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
                "passages":db.execute("SELECT COUNT(*) FROM passages").fetchone()[0]}

def resolve_id(db, prefix):
    if not re.fullmatch("[0-9a-f]{8,64}",prefix):
        raise ValueError("Use the first eight or more characters of a document ID")
    rows = db.execute("SELECT id FROM documents WHERE id LIKE ? LIMIT 2", (prefix+"%",)).fetchall()
    if len(rows) != 1:
        raise ValueError("Document ID does not identify a unique PDF")
    return rows[0][0]

def pdfs_on_disk():
    """PDFs sitting in the source folder, unique by file name."""
    if not SOURCE.is_dir():
        return []
    return sorted({path.name for path in SOURCE.rglob("*.pdf")})


_COVERAGE = {"at": 0.0, "value": None}


def coverage(db, refresh=False):
    """What this library holds now, and how much of the source folder is still outside it."""
    import time
    now = time.monotonic()
    if not refresh and _COVERAGE["value"] and now - _COVERAGE["at"] < 60:
        return _COVERAGE["value"]
    held = db.execute("SELECT count(*), coalesce(sum(pages),0) FROM documents").fetchone()
    value = {"documents": held[0], "pages_in_library": held[1],
             "pdfs_on_disk": len(pdfs_on_disk()), "source": str(SOURCE)}
    _COVERAGE.update(at=now, value=value)
    return value


def vector_note(count, dense=4096):
    """Say when the in-memory exact search stops being comfortable.

    Exact cosine over every vector is what makes search miss nothing; it costs
    count * dim * 4 bytes of RAM per process. These are the points where that
    stops being free, not hard limits.
    """
    megabytes = count * dense / 2**20
    if count >= 500_000:
        return (f"{megabytes:.0f} MB per process: time to switch to an approximate "
                "index (HNSW or IVF) and keep this exact path for spot checks.")
    if count >= 200_000:
        return (f"{megabytes:.0f} MB per process: store vectors as float16 or mmap them "
                "before adding many more documents.")
    if count >= 50_000:
        return f"{megabytes:.0f} MB per process: exact search is still comfortable."
    return f"{megabytes:.0f} MB per process: nothing to do."


def search_mode():
    """How search is answering right now: hybrid when the vector layer is reachable."""
    try:
        import semantic
        return "hybrid" if semantic.available() else "bm25"
    except (ImportError, OSError, ValueError):
        return "bm25"


def search(db, text, limit, prefix):
    words = query_terms(text, 24)
    if not words:
        raise ValueError("Use at least one search term")
    pattern = " AND ".join(f'"{word}"' for word in words)
    params = [pattern]
    where = ""
    if prefix:
        where = " AND d.id=?"
        params.append(resolve_id(db,prefix))
    params.append(limit)
    return [dict(r) for r in db.execute("""
        SELECT substr(d.id,1,8) AS document,d.title,d.source,
               p.pdf_page,p.block,p.kind,p.section,
               CASE WHEN p.kind='equation' THEN substr(p.body,1,600)
                    ELSE substr(snippet(passages,6,'[',']','…',35),1,600) END AS excerpt, p.asset
        FROM passages p JOIN documents d ON p.id=d.id
        WHERE passages MATCH ?""" + where + """
        ORDER BY bm25(passages,0,0,0,0,1.5,1.3,1,0.7,0,0), p.block LIMIT ?
        """, params)]

def hybrid(db, text, limit=8, doc_id=None, rerank_top=None):
    """BM25 and vector rankings merged with reciprocal rank fusion, then reranked."""
    full = None
    if doc_id:
        full = document(db, doc_id)["id"]
    bm25 = search(db, text, max(limit * 4, 24), doc_id)
    if not bm25:
        # A long natural-language question rarely contains every content word in
        # one block. Keep a keyword candidate set through OR matching so RRF still
        # gets both signals; explicit `mode="bm25"` keeps all-term precision.
        bm25 = any_terms(db, text, max(limit * 4, 24), full)
    vectors = []
    try:
        import semantic
        if semantic.available():
            vectors = semantic.search(db, text, max(limit * 4, 24), full)["hits"]
    except (sqlite3.Error, OSError, ValueError, ImportError):
        vectors = []
    if not vectors:
        return {"mode": "bm25", "hits": bm25[:limit], "coverage": coverage(db),
                "note": "vector layer unavailable (no vectors or model service down)"}
    fused, order = {}, []
    for rank, hit in enumerate(bm25):
        key = (str(hit["document"])[:8], hit["pdf_page"], hit["block"])
        if key not in fused:
            fused[key] = dict(hit, sources=["bm25"])
            order.append(key)
        fused[key]["bm25_rank"] = rank + 1
        fused[key]["rrf"] = fused[key].get("rrf", 0.0) + 1.0 / (60 + rank + 1)
    for rank, hit in enumerate(vectors):
        key = (str(hit["document"])[:8], hit["pdf_page"], hit["block"])
        if key not in fused:
            fused[key] = {"document": hit["document"], "pdf_page": hit["pdf_page"],
                          "block": hit["block"], "kind": hit["kind"], "section": hit["section"],
                          "title": hit.get("title", ""), "source": hit.get("source", ""),
                          "excerpt": hit["excerpt"], "asset": hit["asset"], "sources": []}
            order.append(key)
        fused[key]["sources"].append("vector")
        fused[key]["vector_rank"] = rank + 1
        fused[key]["cosine"] = hit.get("score")
        fused[key]["rrf"] = fused[key].get("rrf", 0.0) + 1.0 / (60 + rank + 1)
    merged = sorted((fused[key] for key in order), key=lambda hit: -hit["rrf"])
    for hit in merged:
        hit["rrf"] = round(hit["rrf"], 5)
    mode = "hybrid"
    if rerank_top:
        top = merged[:rerank_top]
        try:
            import semantic
            scores = semantic.rerank(text, [hit["excerpt"] for hit in top])
        except (OSError, ValueError, ImportError):
            scores = []
        if scores:
            for hit, score in zip(top, scores):
                hit["rerank_score"] = round(float(score), 4)
            top.sort(key=lambda hit: -hit["rerank_score"])
            merged = top + merged[rerank_top:]
            mode = "hybrid+rerank"
    hits = []
    for hit in merged[:limit]:
        hit.pop("rrf", None)
        hits.append(hit)
    return {"mode": mode, "hits": hits, "coverage": coverage(db)}


def page(db, prefix, number, first, count):
    doc_id = resolve_id(db,prefix)
    doc = dict(db.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone())
    if not 1 <= number <= doc["pages"]:
        raise ValueError("PDF page is out of bounds")
    hits = [
        dict(r) for r in db.execute("""
        SELECT l.block,p.kind,p.section,substr(p.body,1,1400) AS text,length(p.body)>1400 AS truncated,p.asset,p.bbox
        FROM page_lookup l JOIN passages p ON l.rowid=p.rowid
        WHERE l.id=? AND l.pdf_page=? AND l.block>=?
        ORDER BY l.block LIMIT ?""", (doc_id,number,first,count))
    ]
    return {"title":doc["title"],"source":doc["source"],"pdf_page":number,"reading_index":doc["reading_index"],"blocks":hits}

def documents(db):
    """List the documents this library can read, newest title order."""
    return [dict(r) for r in db.execute("""
        SELECT substr(id,1,8) AS document,title,pages,kind,reading_index
        FROM documents ORDER BY title""")]

def document(db, prefix):
    return dict(db.execute("SELECT * FROM documents WHERE id=?", (resolve_id(db,prefix),)).fetchone())

def blocks(db, doc_id, number):
    """Every block of one PDF page, untruncated."""
    return [dict(r) for r in db.execute("""
        SELECT l.block,p.kind,p.section,p.body AS text,p.asset,p.bbox
        FROM page_lookup l JOIN passages p ON l.rowid=p.rowid
        WHERE l.id=? AND l.pdf_page=? ORDER BY l.block""", (doc_id,number))]

def any_terms(db, text, limit, doc_id=None):
    """Fallback search: any term matches, best bm25 first."""
    words=query_terms(text,64)
    if not words:
        raise ValueError("Use at least one search term")
    pattern=" OR ".join(f'"{word}"' for word in words)
    query="""SELECT substr(d.id,1,8) AS document,d.title,d.source,p.pdf_page,p.block,p.kind,p.section,
               CASE WHEN p.kind='equation' THEN substr(p.body,1,600)
                    ELSE substr(p.body,1,600) END AS excerpt,p.asset
        FROM passages p JOIN documents d ON p.id=d.id WHERE passages MATCH ?"""
    params=[pattern]
    if doc_id:
        query+=" AND p.id=?"
        params.append(doc_id)
    query+=" ORDER BY bm25(passages,0,0,0,0,1.5,1.3,1,0.7,0,0),p.block LIMIT ?"
    params.append(limit)
    return [dict(r) for r in db.execute(query,params)]

def brief(db, prefix, topic, budget=8000):
    """An evidence pack: the pages that answer a topic, with equations and captions."""
    doc=document(db,prefix)
    budget=max(1500,min(40000,budget))
    pack=hybrid(db,topic,30,prefix)
    hits=pack["hits"] if isinstance(pack,dict) else pack
    matched=pack.get("mode","bm25") if isinstance(pack,dict) else "bm25"
    fallback=False
    if not hits:
        hits=any_terms(db,topic,30,doc["id"])
        fallback=True
    if not hits:
        raise ValueError("No page in this document matches those terms")
    pages,groups,order=[],{},[]
    for hit in hits[:24]:
        key=hit["section"] or ""
        if key not in groups:
            groups[key]={"section":key,"pages":[],"kinds":[],"rank":len(order)}
            order.append(key)
        bucket=groups[key]
        if hit["pdf_page"] not in bucket["pages"]:
            bucket["pages"].append(hit["pdf_page"])
        if hit["kind"] not in bucket["kinds"]:
            bucket["kinds"].append(hit["kind"])
    used=0
    sections=[]
    chosen=order[:3]
    share=max(1500,budget//max(1,len(chosen)))
    for key in chosen:
        bucket=groups[key]
        body={"section":bucket["section"],"pages":[],"text":[],"equations":[],"figures":[]}
        section_used=0
        for number in sorted(bucket["pages"])[:3]:
            if used>=budget or section_used>=share:
                break
            if number not in body["pages"]:
                body["pages"].append(number)
            if number not in pages:
                pages.append(number)
            for block in blocks(db,doc["id"],number):
                kind,text=block["kind"],(block["text"] or "").strip()
                if not text:
                    continue
                if kind=="equation":
                    if len(body["equations"])<6 and section_used<share and used<budget:
                        body["equations"].append({"pdf_page":number,"block":block["block"],"latex":text[:700]})
                        section_used+=len(text[:700]); used+=len(text[:700])
                elif kind in ("chart","image","table"):
                    if len(body["figures"])<4 and section_used<share and used<budget:
                        body["figures"].append({"pdf_page":number,"block":block["block"],
                                                "kind":kind,"caption":text[:300],"asset":block["asset"]})
                        section_used+=len(text[:300]); used+=len(text[:300])
                else:
                    room=min(share-section_used,budget-used,1500)
                    if room<=200:
                        continue
                    body["text"].append({"pdf_page":number,"block":block["block"],"kind":kind,"text":text[:room]})
                    section_used+=len(text[:room]); used+=len(text[:room])
        if body["text"] or body["equations"] or body["figures"]:
            sections.append(body)
        if used>=budget:
            break
    return {"document":{k:doc[k] for k in ("title","source","pages","reading_index")},
            "topic":topic,"match":"any-term" if fallback else ("all-term" if matched=="bm25" else matched),
            "budget":budget,"chars":used,"truncated":used>=budget,
            "pages_read":sorted(pages),"sections":sections,"coverage":coverage(db),
            "note":"Text is post-repair library text. Quote pdf_page when citing; formulas are text, not rendered."}

def normalise(text):
    return re.sub(r"\s+"," ",text).strip().lower()

def page_match(db, doc_id, number, target):
    """Best match of a normalised quote against one page."""
    page_blocks=blocks(db,doc_id,number)
    best={"score":0.0,"block":None,"kind":None,"matched":""}
    for block in page_blocks:
        text=normalise(block["text"] or "")
        if not text:
            continue
        matcher=SequenceMatcher(None,target,text,autojunk=False)
        match=matcher.find_longest_match(0,len(target),0,len(text))
        score=match.size/len(target)
        if score>best["score"]:
            best={"score":score,"block":block["block"],"kind":block["kind"],
                  "matched":(block["text"] or "")[match.b:match.b+match.size][:300]}
    joined=" ".join(normalise(block["text"] or "") for block in page_blocks)
    if joined:
        matcher=SequenceMatcher(None,target,joined,autojunk=False)
        match=matcher.find_longest_match(0,len(target),0,len(joined))
        score=match.size/len(target)
        if score>best["score"]:
            best={"score":score,"block":None,"kind":"page","matched":joined[match.b:match.b+match.size][:300]}
    return best

def verify(db, prefix, number, quote):
    """Check a citation: exact, partial, moved (found on another page) or missing."""
    doc=document(db,prefix)
    if not 1<=number<=doc["pages"]:
        raise ValueError("PDF page is out of bounds")
    target=normalise(quote)
    if len(target)<8:
        raise ValueError("Quote must contain at least 8 characters")
    best=page_match(db,doc["id"],number,target)
    score=round(best.pop("score"),3)
    if score>=0.5:
        return {"verdict":"exact" if score>=0.95 else "partial","score":score,
                "pdf_page":number,**best}
    try:
        candidates=[hit["pdf_page"] for hit in any_terms(db,quote,12,doc["id"])]
    except ValueError:
        candidates=[]
    found=[]
    for page_number in dict.fromkeys(candidates):
        if page_number==number:
            continue
        other=page_match(db,doc["id"],page_number,target)
        if other["score"]>=0.9:
            other.pop("score")
            found.append({"pdf_page":page_number,**other})
        if len(found)>=3:
            break
    if found:
        return {"verdict":"moved","score":1.0,"requested_page":number,"found":found,
                "hint":f"该句不在第 {number} 页，第 {found[0]['pdf_page']} 页有原文"}
    return {"verdict":"missing","score":score,"pdf_page":number,"best_effort":best.get("matched",""),
            "hint":"该页找不到这句原文：请换关键词检索，或核对页码"}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    subs=p.add_subparsers(dest="command",required=True)
    find=subs.add_parser("search")
    find.add_argument("query")
    find.add_argument("--limit",type=int,default=8)
    find.add_argument("--id")
    find.add_argument("--mode",choices=("bm25","hybrid","vector"),default="hybrid")
    find.add_argument("--rerank",type=int,default=0,help="rerank the top N fused hits")
    view=subs.add_parser("page")
    view.add_argument("document")
    view.add_argument("number",type=int)
    view.add_argument("--from-block",type=int,default=1)
    view.add_argument("--count",type=int,default=6)
    pack=subs.add_parser("brief")
    pack.add_argument("document")
    pack.add_argument("topic")
    pack.add_argument("--budget",type=int,default=8000)
    check=subs.add_parser("verify")
    check.add_argument("document")
    check.add_argument("number",type=int)
    check.add_argument("quote")
    subs.add_parser("list")
    subs.add_parser("rebuild")
    subs.add_parser("doctor")
    embed=subs.add_parser("embed")
    embed.add_argument("--limit",type=int,default=0,help="stop after N passages (0 = all)")
    embed.add_argument("--status",action="store_true",help="only report how many vectors exist")
    embed.add_argument("--rebuild",action="store_true",help="drop existing vectors first")
    args=p.parse_args()
    try:
        if args.command=="rebuild":
            result=rebuild()
        elif args.command=="embed":
            import semantic
            if args.status:
                with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True)) as db:
                    db.row_factory=sqlite3.Row
                    result=semantic.status(db)
            else:
                with closing(sqlite3.connect(DB)) as db:
                    db.row_factory=sqlite3.Row
                    if args.rebuild:
                        dropped=db.execute("SELECT COUNT(*) FROM vectors").fetchone()[0]
                        db.execute("DELETE FROM vectors")
                        db.commit()
                        print(f"dropped {dropped} vectors")
                    result=semantic.build(db,limit=args.limit or None,
                                          log=lambda done,total: print(f"\r{done}/{total}",end="",flush=True))
                    print()
                    result["status"]=semantic.status(db)
        else:
            with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True)) as db:
                db.row_factory=sqlite3.Row
                if args.command=="search":
                    if args.mode=="bm25":
                        result={"mode":"bm25","hits":search(db,args.query,max(1,min(20,args.limit)),args.id),
                                "coverage":coverage(db)}
                    elif args.mode=="vector":
                        import semantic
                        result=semantic.search(db,args.query,max(1,min(20,args.limit)),args.id,
                                               rerank_top=args.rerank or None)
                    else:
                        result=hybrid(db,args.query,max(1,min(20,args.limit)),args.id,
                                      rerank_top=args.rerank or None)
                elif args.command=="page":
                    result=page(db,args.document,args.number,max(1,args.from_block),max(1,min(15,args.count)))
                elif args.command=="brief":
                    result=brief(db,args.document,args.topic,args.budget)
                elif args.command=="verify":
                    result=verify(db,args.document,args.number,args.quote)
                elif args.command=="doctor":
                    vectors=db.execute("SELECT COUNT(*) FROM vectors").fetchone()[0] \
                        if db.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='vectors'").fetchone()[0] \
                        else 0
                    result={"root":str(ROOT),"database":str(DB),"database_exists":DB.exists(),
                            "source":str(SOURCE),"coverage":coverage(db,refresh=True),
                            "search_mode":search_mode(),
                            "vectors":vectors,
                            "vector_memory_mb":round(vectors*4096/2**20,1),
                            "vector_note":vector_note(vectors)}
                else:
                    result={"coverage":coverage(db,refresh=True),"documents":documents(db)}
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except (sqlite3.Error,OSError,ValueError) as exc:
        p.exit(1,f"{exc}\n")

if __name__=="__main__":
    main()
