"""Local embedding + rerank service for the literature library.

Runs on the Windows box (RTX 3060) and speaks plain HTTP JSON:

    GET  /health                     -> model state
    POST /embed   {"texts": [...]}   -> {"dim": 1024, "vectors": [[...], ...]}
    POST /rerank  {"query": "...", "documents": [...], "top_n": 6}
                                     -> {"scores": [...], "order": [...]}

Models: BAAI/bge-m3 (dense, CLS pooling, L2 normalised) and
BAAI/bge-reranker-v2-m3. Both stay resident in fp16 on CUDA when available.

Start with:
    & "$env:USERPROFILE\\.conda\\envs\\torch_env\\python.exe" -X utf8 -B tools\\ml_service.py
"""
from __future__ import annotations

import os
import threading
import time
from typing import List, Optional

import torch
import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from transformers import AutoModel, AutoModelForSequenceClassification, AutoTokenizer

def _models_dir() -> str:
    """LIBRARY_MODELS_DIR, else ~/models, else D:\models (the old default here)."""
    chosen = os.environ.get("LIBRARY_MODELS_DIR")
    if not chosen:
        try:
            import knowledge
            chosen = knowledge.setting("LIBRARY_MODELS_DIR")
        except (ImportError, AttributeError):
            chosen = None
    if chosen:
        return chosen
    home = os.path.join(os.path.expanduser("~"), "models")
    if os.path.isdir(home):
        return home
    fallback = r"D:\models"
    return fallback if os.path.isdir(fallback) else home


MODELS_DIR = _models_dir()


def _pick(env_name: str, repo: str) -> str:
    """Env override wins; otherwise use the local ModelScope copy when it exists.

    The scheduled task starts without the shell environment of a manual run, so a
    plain repo id there would silently fall back to a HuggingFace download. Point
    it at the local directory instead.
    """
    chosen = os.environ.get(env_name)
    if chosen:
        return chosen
    local = os.path.join(MODELS_DIR, repo.rsplit("/", 1)[-1])
    return local if os.path.isfile(os.path.join(local, "config.json")) else repo


EMBED_MODEL = _pick("LIBRARY_EMBED_MODEL", "BAAI/bge-m3")
RERANK_MODEL = _pick("LIBRARY_RERANK_MODEL", "BAAI/bge-reranker-v2-m3")
PORT = int(os.environ.get("LIBRARY_ML_PORT", "8077"))
MAX_TEXTS = 64

DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
DTYPE = torch.float16 if DEVICE == "cuda" else torch.float32

app = FastAPI(title="library-ml", version="1.0")
_lock = threading.Lock()
_state: dict = {"embed": None, "embed_tok": None, "rerank": None, "rerank_tok": None, "loaded_at": None}


def _load(model_id: str, kind: str):
    tok = AutoTokenizer.from_pretrained(model_id)
    cls = AutoModel if kind == "embed" else AutoModelForSequenceClassification
    kwargs = {"torch_dtype": DTYPE}
    if kind == "rerank":
        kwargs["num_labels"] = 1
    model = cls.from_pretrained(model_id, **kwargs).to(DEVICE).eval()
    return tok, model


def ensure(kind: str):
    key = "embed" if kind == "embed" else "rerank"
    if _state[key] is not None:
        return _state[key + "_tok"], _state[key]
    with _lock:
        if _state[key] is None:
            model_id = EMBED_MODEL if kind == "embed" else RERANK_MODEL
            tok, model = _load(model_id, kind)
            _state[key + "_tok"] = tok
            _state[key] = model
            _state["loaded_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    return _state[key + "_tok"], _state[key]


class EmbedIn(BaseModel):
    texts: List[str] = Field(..., min_length=1, max_length=MAX_TEXTS)


class RerankIn(BaseModel):
    query: str
    documents: List[str] = Field(..., min_length=1, max_length=MAX_TEXTS)
    top_n: Optional[int] = None


@app.get("/health")
def health():
    return {
        "ok": True,
        "device": DEVICE,
        "dtype": str(DTYPE),
        "embed_model": EMBED_MODEL,
        "rerank_model": RERANK_MODEL,
        "embed_ready": _state["embed"] is not None,
        "rerank_ready": _state["rerank"] is not None,
        "loaded_at": _state["loaded_at"],
    }


@torch.no_grad()
def _embed(texts: List[str]):
    tok, model = ensure("embed")
    batch = tok(texts, padding=True, truncation=True, max_length=512, return_tensors="pt").to(DEVICE)
    out = model(**batch).last_hidden_state[:, 0]
    out = torch.nn.functional.normalize(out.float(), p=2, dim=1)
    return out.cpu().numpy()


@torch.no_grad()
def _rerank(query: str, documents: List[str]):
    tok, model = ensure("rerank")
    pairs = [[query, d] for d in documents]
    batch = tok(pairs, padding=True, truncation=True, max_length=512, return_tensors="pt").to(DEVICE)
    logits = model(**batch).logits.view(-1).float()
    return torch.sigmoid(logits).cpu().numpy()


@app.post("/embed")
def embed(body: EmbedIn):
    if not any(t.strip() for t in body.texts):
        raise HTTPException(status_code=400, detail="texts are empty")
    vectors = _embed([t[:8000] for t in body.texts])
    return {"dim": int(vectors.shape[1]), "model": EMBED_MODEL, "vectors": vectors.tolist()}


@app.post("/rerank")
def rerank(body: RerankIn):
    scores = _rerank(body.query, [d[:4000] for d in body.documents])
    order = list(range(len(scores)))
    order.sort(key=lambda i: -float(scores[i]))
    if body.top_n is not None:
        order = order[: body.top_n]
    return {"scores": [float(s) for s in scores], "order": order, "model": RERANK_MODEL}


if __name__ == "__main__":
    # pythonw.exe (the scheduled task) has no stdout/stderr; uvicorn's logging and
    # our own write() calls die with "Bad file descriptor" unless they are pointed
    # at a real file. Run from a console and this block is a no-op.
    import logging
    import sys

    repo_staging = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "staging")
    default_log = os.path.join(repo_staging, "ml_service.log") if os.path.isdir(repo_staging) else \
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "ml_service.log")
    log_path = os.path.abspath(os.environ.get("LIBRARY_ML_LOG", default_log))
    if sys.stdout is None or sys.stderr is None:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        handle = open(log_path, "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or handle
        sys.stderr = sys.stderr or handle
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler(log_path, encoding="utf-8"), logging.StreamHandler(sys.stderr)],
    )
    uvicorn.run(app, host=os.environ.get("LIBRARY_ML_HOST", "0.0.0.0"), port=PORT, log_level="info", log_config=None)

