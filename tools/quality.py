"""Ask the local vision model whether a parse matches the page it came from.

The gate exists because "the parser finished" and "the text is right" are different
claims. `gb10_queue` already checks bytes; this checks the transcription: crop the
block from the source PDF, let a vision model copy it back, and keep only the places
where the stored text and the page disagree on a character we know the fonts lose.
"""
from __future__ import annotations

import base64
import difflib
import json
import os
import re
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

import crop
import knowledge

SUSPECT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\u0152\u0160\u201a\u201e\u2026\u2030\u02c6"
                     r"\u02c7\u02db\u02da\u02d9\u00a4\u0131\u0237\u0192]")
COSMETIC = {("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"'),
            ("\u2013", "-"), ("\u2014", "-"), ("\u00a0", " ")}
EQUIVALENT = {"\u223c": "~", "\u02dc": "~", "\uff5e": "~",
              "\u02da": "\u00b0", "\u25e6": "\u00b0",
              "\u03b9": "\u01b1", "\u0131": "\u01b1",
              "\u0398": "\u03b8", "\u03d1": "\u03b8", "\u03c2": "\u03c3"}
FLOOR, STRONG = 0.90, 0.70
DEFAULTS = {"model": "", "dpi": 220, "max_tokens": 900, "timeout": 180}

TRANSCRIBE = (
    "Transcribe every line of text in this image exactly as printed, one line per "
    "text line, no translation, no explanation, no markdown tables. Keep Greek "
    "letters, digits and punctuation as printed. If a symbol is unreadable write ?."
)
LATEX = (
    "Transcribe the formulas in this image as a single line of LaTeX each. Output "
    "only the formulas, no prose, no explanation."
)


# ---------------------------------------------------------------- normalisation

def key(text: str) -> str:
    """Length-preserving normalisation, so diff offsets index the raw string.

    Characters are swapped one for one and never dropped; whitespace collapses to a
    single space instead of vanishing, which keeps line breaks from reading as
    differences and keeps every offset valid against the original text.
    """
    out = []
    for char in text:
        if char in EQUIVALENT:
            out.append(EQUIVALENT[char])
        elif SUSPECT.match(char):
            out.append("\u0001")
        elif char.isspace():
            out.append(" ")
        else:
            out.append(char.lower())
    return "".join(out)


def collapsed(text: str) -> str:
    """Whitespace-free form, for containment tests only."""
    return re.sub(r"\s+", "", key(text))


def similarity(left: str, right: str) -> float:
    return difflib.SequenceMatcher(a=key(left), b=key(right), autojunk=False).ratio()


# ---------------------------------------------------------------- model access

def endpoint() -> str:
    """Where the vision model lives.

    The ML service (bge-m3) and the vision model usually share a host but not a port,
    so an explicit LIBRARY_VLM_URL wins; otherwise borrow the host from
    LIBRARY_ML_URLS and use the vision port.
    """
    explicit = (os.environ.get("LIBRARY_VLM_URLS") or "").strip()
    if explicit:
        return explicit.split(",")[0].strip().rstrip("/")
    configured = str(knowledge.setting("LIBRARY_VLM_URL", "")).strip()
    if configured:
        return configured.rstrip("/")
    for url in str(knowledge.setting("LIBRARY_ML_URLS", "")).split(","):
        url = url.strip().rstrip("/")
        if not url:
            continue
        host = url.split("//", 1)[-1].split(":")[0]
        if url.endswith("/v1"):
            return url
        if host:
            return f"http://{host}:8888/v1"
    return "http://127.0.0.1:8888/v1"


def model_name() -> str:
    explicit = os.environ.get("LIBRARY_VLM_MODEL") or DEFAULTS["model"]
    if explicit:
        return explicit
    try:
        with _opener().open(endpoint() + "/models", timeout=10) as response:
            models = json.loads(response.read().decode("utf-8")).get("data", [])
        if models:
            name = models[0].get("id", "")
            DEFAULTS["model"] = name
            return name
    except (urllib.error.URLError, OSError, ValueError):
        pass
    return ""


def _opener():
    """The model service is LAN traffic; a machine-wide proxy would break it."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def probe(timeout: float = 5.0) -> dict:
    url = endpoint()
    try:
        with _opener().open(url + "/models", timeout=timeout) as response:
            models = [m.get("id", "") for m in json.loads(response.read().decode()).get("data", [])]
        return {"ok": bool(models), "endpoint": url, "models": models}
    except (urllib.error.URLError, OSError, ValueError) as error:
        return {"ok": False, "endpoint": url, "error": str(error)}


def ask(image: bytes, prompt: str, max_tokens: int | None = None) -> str:
    """One transcription request against the OpenAI-compatible endpoint."""
    model = model_name()
    payload = {"model": model, "temperature": 0,
               "max_tokens": max_tokens or DEFAULTS["max_tokens"],
               "messages": [{"role": "user", "content": [
                   {"type": "text", "text": prompt},
                   {"type": "image_url", "image_url": {
                       "url": "data:image/png;base64," + base64.b64encode(image).decode()}}]}]}
    request = urllib.request.Request(endpoint() + "/chat/completions",
                                     data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
    with _opener().open(request, timeout=DEFAULTS["timeout"]) as response:
        body = json.loads(response.read().decode("utf-8"))
    return (body["choices"][0]["message"]["content"] or "").strip()


# ---------------------------------------------------------------- document side

def doc_of(prefix: str) -> dict:
    db = sqlite3.connect(knowledge.DB)
    db.row_factory = sqlite3.Row
    try:
        identifier = knowledge.resolve_id(db, prefix)
        row = db.execute("select id, title, pages, folder from documents where id = ?",
                         (identifier,)).fetchone()
    finally:
        db.close()
    if row is None:
        raise SystemExit(f"no document matches {prefix!r}")
    return {"id": row["id"], "title": row["title"], "pages": row["pages"],
            "folder_path": knowledge.ROOT / row["folder"],
            "sha256": Path(row["folder"]).name.rstrip("/")}


def candidates(prefix: str, kinds=("text", "ref_text", "table", "equation"),
               limit: int | None = None) -> list[dict]:
    """Blocks worth checking, the suspect ones first."""
    document = doc_of(prefix)
    db = sqlite3.connect(knowledge.DB)
    db.row_factory = sqlite3.Row
    try:
        rows = db.execute("select id, pdf_page, block, kind, section, body, asset, bbox "
                          "from passages where id = ? and kind in (%s) "
                          "order by pdf_page, block" % ",".join("?" * len(kinds)),
                          (document["id"], *kinds)).fetchall()
    finally:
        db.close()
    items = []
    for row in rows:
        body = row["body"] or ""
        if not body.strip():
            continue
        items.append({"prefix": prefix, "document": document["id"], "pdf_page": row["pdf_page"],
                      "block": row["block"], "kind": row["kind"], "section": row["section"],
                      "text": body, "asset": row["asset"], "bbox": row["bbox"],
                      "suspect": bool(SUSPECT.search(body))})
    items.sort(key=lambda item: (not item["suspect"], item["pdf_page"], item["block"]))
    return items[:limit] if limit else items


# ---------------------------------------------------------------- comparison

def propose(stored: str, seen: str, span: tuple[int, int], other: tuple[int, int]) -> list[dict]:
    """Turn one diff span into a repair, widened until it is unique in the block.

    textrepair replaces the first match, so a one-character `from` would hit whatever
    comes first in the block. Context is grown around the span until the fragment
    occurs exactly once; a span that cannot be made unique is dropped rather than
    guessed at.
    """
    i1, i2 = span
    j1, j2 = other
    old, new = stored[i1:i2], seen[j1:j2]
    if not old or len(old) > 4 or not new or len(new) > 4:
        return []
    if any(char in old + new for char in "$\\{}") or new.isspace():
        return []
    if not SUSPECT.search(old) and len(old) > 2:
        return []
    if (old, new) in COSMETIC:
        return []
    fragment = old
    for width in (6, 10, 16, 24):
        left, right = i1, i2
        while left > 0 and i1 - left < width and not SUSPECT.match(stored[left - 1]):
            left -= 1
        while right < len(stored) and right - i2 < width and not SUSPECT.match(stored[right]):
            right += 1
        fragment = stored[left:right]
        if stored.count(fragment) == 1:
            break
    else:
        return []
    return [{"from": fragment, "to": fragment.replace(old, new, 1), "glyph": old, "read": new}]


def dedupe(stored: str, repairs: list[dict]) -> list[dict]:
    """Keep only repairs that still apply, in order, to a copy of the block.

    Adjacent glyphs produce overlapping candidates (one per span, each widened for
    context). Replaying them on a working copy keeps the first edit per position and
    drops the ones an earlier edit already consumed.
    """
    working, kept = stored, []
    for repair in repairs:
        fragment = repair["from"]
        if not fragment or working.count(fragment) != 1:
            continue
        working = working.replace(fragment, repair["to"], 1)
        kept.append(repair)
    return kept


def compare(prefix: str, item: dict, dpi: int | None = None) -> dict:
    """Crop the block, transcribe it, and keep the disagreements that are repairable."""
    image, _info = crop.render(prefix, item["pdf_page"], item["block"], dpi=dpi or DEFAULTS["dpi"])
    prompt = LATEX if item["kind"] == "equation" else TRANSCRIBE
    seen = ask(image, prompt)
    stored = item["text"]
    score = similarity(stored, seen)
    repairs = []
    left, right = key(stored), key(seen)
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=left, b=right, autojunk=False).get_opcodes():
        if tag == "replace" and (i2 - i1) <= 6:
            repairs.extend(propose(stored, seen, (i1, i2), (j1, j2)))
    return {"pdf_page": item["pdf_page"], "block": item["block"], "kind": item["kind"],
            "section": item["section"], "suspect": item["suspect"], "similarity": round(score, 4),
            "repairs": dedupe(stored, repairs), "preview": seen[:220]}


def check(prefix: str, limit: int | None = None, write: bool = True, sample: int = 0) -> dict:
    """Scan a document and, when asked, leave a quality.json beside the parse.

    A whole book is thousands of blocks at seconds each, so the default scan is every
    block that carries a suspect character plus a thin even sample of the clean ones:
    the first group is what the gate can repair, the second is the baseline that says
    whether the parse is sound at all.
    """
    document = doc_of(prefix)
    pool = candidates(prefix)
    suspect = [item for item in pool if item["suspect"]]
    clean = [item for item in pool if not item["suspect"]]
    if sample and len(clean) > sample:
        clean = clean[:: max(1, len(clean) // sample)][:sample]
    items = (suspect + clean)
    if limit:
        items = items[:limit]
    results, flagged, weak = [], [], []
    for item in items:
        try:
            row = compare(prefix, item)
        except (urllib.error.URLError, OSError, ValueError) as error:
            results.append({"pdf_page": item["pdf_page"], "block": item["block"],
                            "kind": item["kind"], "error": str(error)})
            continue
        results.append(row)
        if row["repairs"]:
            flagged.append(row)
        elif not row["suspect"] and row["similarity"] < FLOOR:
            weak.append(row)
    payload = {"document": document["id"], "endpoint": endpoint(), "model": model_name(),
               "dpi": DEFAULTS["dpi"], "sample": sample, "suspect_blocks": len(suspect),
               "checked": len(results), "flagged": len(flagged), "weak": len(weak),
               "verdict": verdict(results), "results": results}
    if write:
        path = document["folder_path"] / "quality.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        payload["written"] = str(path)
    return payload


def verdict(results: list[dict]) -> str:
    """One word for the queue: ok / warn / fail / empty."""
    scores = [row["similarity"] for row in results if "similarity" in row]
    if not scores:
        return "empty"
    median = float(np.median(scores))
    if median < STRONG:
        return "fail"
    if any(row.get("repairs") for row in results) or median < FLOOR:
        return "warn"
    return "ok"


# ---------------------------------------------------------------- repairs

def plan_from(payload: dict, note: str = "") -> dict:
    """Convert a quality report into the side-car that tools/textrepair.py applies."""
    repairs = []
    for row in payload.get("results", []):
        for repair in row.get("repairs") or []:
            repairs.append({"pdf_page": row["pdf_page"], "block": row["block"],
                            "from": repair["from"], "to": repair["to"]})
    return {"source_sha256": _sha(payload["document"]), "generated": _now(),
            "note": note or "vision gate", "repairs": repairs}


def apply(prefix: str, dry_run: bool = False, quality_path: str | None = None) -> dict:
    document = doc_of(prefix)
    payload = json.loads(Path(quality_path).read_text(encoding="utf-8")) if quality_path else \
        json.loads((document["folder_path"] / "quality.json").read_text(encoding="utf-8"))
    plan = plan_from(payload)
    path = document["folder_path"] / "quality-plan.json"
    path.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    import textrepair
    result = textrepair.apply(document, str(path), dry_run=dry_run)
    return {"plan": str(path), "repairs": len(plan["repairs"]), "result": result}


# ---------------------------------------------------------------- calibration

def gold(prefix: str, limit: int = 12) -> dict:
    """Score the gate against repairs a human already accepted.

    For each block that carries a side-car repair, ask the model what the page says and
    check which side of the repair it agrees with: the stored (repaired) text or the
    original defect. Agreement on the stored side means the gate would have made the
    same call.
    """
    document = doc_of(prefix)
    side = document["folder_path"] / "text-repairs.json"
    if not side.exists():
        raise SystemExit(f"no side-car at {side}")
    repairs = json.loads(side.read_text(encoding="utf-8")).get("repairs", [])
    by_block = {}
    for repair in repairs:
        by_block.setdefault((repair["pdf_page"], repair["block"]), []).append(repair)
    items = [item for item in candidates(prefix, kinds=("text", "ref_table", "table", "ref_text"))
             if (item["pdf_page"], item["block"]) in by_block][:limit]
    rows, agree = [], 0
    for item in items:
        image, _info = crop.render(prefix, item["pdf_page"], item["block"], dpi=DEFAULTS["dpi"])
        seen = collapsed(ask(image, TRANSCRIBE))
        stored = collapsed(item["text"])
        detail, votes = [], []
        for repair in by_block[(item["pdf_page"], item["block"])]:
            fixed = collapsed(repair["to"]) if repair["to"] else ""
            raw = collapsed(repair["from"])
            saw_fixed = bool(fixed) and fixed in seen
            saw_raw = bool(raw) and raw in seen
            detail.append({"from": repair["from"], "to": repair["to"],
                           "saw_fixed": saw_fixed, "saw_raw": saw_raw})
            if saw_fixed and not saw_raw:
                votes.append(True)
            elif saw_raw and not saw_fixed:
                votes.append(False)
        score = similarity(item["text"], seen)
        agrees = None
        if votes:
            agrees = all(votes)
            agree += 1 if agrees else 0
        rows.append({"pdf_page": item["pdf_page"], "block": item["block"],
                     "similarity": round(score, 4), "agrees": agrees, "detail": detail})
    decided = sum(1 for row in rows if row["agrees"] is not None)
    return {"document": document["id"], "model": model_name(), "blocks": decided,
            "agrees": agree, "agree_rate": round(agree / decided, 3) if decided else 0.0,
            "results": rows}


# ---------------------------------------------------------------- helpers

def _sha(document_id: str) -> str:
    return document_id


def _now() -> str:
    import datetime
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def main(argv: list[str]) -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("probe", help="is the vision model reachable")
    check_cmd = sub.add_parser("check", help="check one document and write quality.json")
    check_cmd.add_argument("document")
    check_cmd.add_argument("--limit", type=int, default=None)
    check_cmd.add_argument("--sample", type=int, default=None)
    check_cmd.add_argument("--no-write", action="store_true")
    apply_cmd = sub.add_parser("apply", help="turn the report into text repairs")
    apply_cmd.add_argument("document")
    apply_cmd.add_argument("--quality", default=None)
    apply_cmd.add_argument("--dry-run", action="store_true")
    gold_cmd = sub.add_parser("gold", help="score the gate against accepted repairs")
    gold_cmd.add_argument("document")
    gold_cmd.add_argument("--limit", type=int, default=12)
    args = parser.parse_args(argv)

    if args.command == "probe":
        payload = probe()
    elif args.command == "check":
        sample = args.sample if args.sample is not None else int(
            knowledge.setting("LIBRARY_GATE_SAMPLE", 40))
        payload = check(args.document, args.limit, write=not args.no_write, sample=sample)
    elif args.command == "apply":
        payload = apply(args.document, args.dry_run, args.quality)
    else:
        payload = gold(args.document, args.limit)
    if args.command in ("check", "gold"):
        payload = {key: value for key, value in payload.items() if key != "results"} | {
            "results": payload.get("results", [])[:8]}
    print(json.dumps(payload, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(__import__("sys").argv[1:]))
