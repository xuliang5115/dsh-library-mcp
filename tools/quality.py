"""Ask the local vision model whether a parse matches the page it came from.

The gate exists because "the parser finished" and "the text is right" are different
claims. `gb10_queue` already checks bytes; this checks the transcription: crop the
block from the source PDF, let a vision model copy it back, and keep only the places
where the stored text and the page disagree on a character we know the fonts lose.
"""
from __future__ import annotations

import base64
import time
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
import bookindex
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
MIN_SAMPLE = 6        # below this many checked blocks a low score is a hint, not a verdict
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

MARKUP_LINK = re.compile(r"\[([^\]\n]*)\]\([^)\n]*\)")
MARKUP_URL = re.compile(r"https?://[^\s)\]]+")
MARKUP_TEX = re.compile(r"\\[a-zA-Z]+")
MARKUP_TEXT = re.compile(r"\$|\)\]|https?://|<sup|<sub|<[a-z]+[ >]|\\[a-zA-Z]")


def scrub(text: str) -> str:
    """Blank markup spans, keeping the length so diff offsets still index the raw text.

    MinerU keeps Markdown links, inline LaTeX and HTML fragments in the body. A page
    image never shows them, so comparing the two literally reports a 0.34 similarity
    for a perfectly correct block (an author list with profile URLs, for instance).
    """
    out = list(text)

    def blank(match, keep=None):
        start, end = match.span()
        if keep:
            a, b = match.span(1)
            for i in range(start, a):
                out[i] = " "
            for i in range(b, end):
                out[i] = " "
        else:
            for i in range(start, end):
                out[i] = " "

    for match in MARKUP_LINK.finditer(text):
        blank(match, keep=True)
    for match in MARKUP_URL.finditer(text):
        blank(match)
    for match in MARKUP_TEX.finditer(text):
        blank(match)
    for i, char in enumerate(text):
        if char in "{}^_`*#$\"":
            out[i] = " "
    return "".join(out)


def key(text: str) -> str:
    """Length-preserving normalisation, so diff offsets index the raw string.

    Characters are swapped one for one and never dropped; whitespace collapses to a
    single space instead of vanishing, which keeps line breaks from reading as
    differences and keeps every offset valid against the original text.
    """
    out = []
    for char in scrub(text):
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


def slim(text: str) -> str:
    """Whitespace-collapsed form for scoring: blanked markup leaves long runs of spaces."""
    return re.sub(r" {2,}", " ", key(text)).strip()


def similarity(left: str, right: str) -> float:
    return difflib.SequenceMatcher(a=slim(left), b=slim(right), autojunk=False).ratio()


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
    """The document row bookindex hands out, plus the folder hash textrepair wants.

    Delegating keeps the key set identical to every other tool: `root`, `source`, `db`
    and `folder_path` are all expected downstream, and a hand-built dict silently loses
    them until something reads one.
    """
    document = bookindex.document(prefix)
    document["sha256"] = Path(document["folder"]).name.rstrip("/")
    # bookindex hands out folders relative to the library root, which only works when
    # the caller happens to sit in that directory. Anchor them once, here.
    for field in ("folder", "folder_path"):
        value = document.get(field)
        if value and not Path(value).is_absolute():
            document[field] = str(knowledge.ROOT / value)
    return document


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

QUOTES = str.maketrans({"\u201c": chr(34), "\u201d": chr(34), "\u2018": chr(39),
                      "\u2019": chr(39), "\u2212": "-", "\u2013": "-", "\u2014": "-",
                      # full-width forms the model tends to "correct" in Chinese text
                      "\uff0c": ",", "\u3002": ".", "\uff1a": ":", "\uff1b": ";",
                      "\uff08": "(", "\uff09": ")", "\uff01": "!", "\uff1f": "?",
                      "\u3001": ","})


def cosmetic_only(old: str, new: str) -> bool:
    """True when the only difference is quote or dash style.

    The page may well print a curly quote where the parse kept a straight one, but
    rewriting the text changes nothing a reader can use, and inside LaTeX it can
    break the math. These never count as repairs.
    """
    return old != new and old.translate(QUOTES) == new.translate(QUOTES)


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
    if (old, new) in COSMETIC or cosmetic_only(old, new):
        return []
    # A replacement must not straddle markup. One document's entire plan was twelve
    # repairs that cut through <sup>, turning `δ\x07<sup>P</sup>` into `δ^p>P</sup>`.
    if (old.count("<"), old.count(">")) != (new.count("<"), new.count(">")):
        return []
    if "^" in new and "^" not in old:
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
    repairs = dedupe(stored, repairs)
    if repairs and knowledge.setting("LIBRARY_GATE_ADJUDICATE", ""):
        repairs = adjudicate(stored, seen, repairs)
    return {"pdf_page": item["pdf_page"], "block": item["block"], "kind": item["kind"],
            "section": item["section"], "suspect": item["suspect"], "similarity": round(score, 4),
            "markup": bool(MARKUP_TEXT.search(stored)), "repairs": repairs,
            "preview": seen[:220]}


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
    if not sample:
        clean = []  # a gate run without sampling checks suspects only; a whole book is hours
    elif len(clean) > sample:
        clean = clean[:: max(1, len(clean) // sample)][:sample]
    items = (suspect + clean)
    if limit:
        items = items[:limit]
    results, flagged, weak = [], [], []
    for index, item in enumerate(items, 1):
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
        if write and index % 10 == 0:
            # A book takes tens of minutes; leave a trail so a stalled run is visible.
            progress = {"document": document["id"], "checked": index, "total": len(items),
                        "flagged": len(flagged)}
            (Path(document["folder_path"]) / "quality-progress.json").write_text(
                json.dumps(progress, ensure_ascii=False), encoding="utf-8")
    errors = [row for row in results if row.get("error")]
    payload = {"document": document["id"], "endpoint": endpoint(), "model": model_name(),
               "dpi": DEFAULTS["dpi"], "sample": sample, "suspect_blocks": len(suspect),
               "checked": len(results), "flagged": len(flagged), "weak": len(weak),
               "errors": len(errors), "verdict": verdict(results), "results": results}
    if write:
        path = document["folder_path"] / "quality.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        payload["written"] = str(path)
    return payload


def verdict(results: list[dict]) -> str:
    """One word for the queue: ok / warn / fail / empty."""
    scored = [row for row in results if row.get("similarity") is not None]
    # A block holding LaTeX, a Markdown link or an HTML fragment is never going to
    # match a transcription of the printed page; count it for repairs, not for the
    # verdict, unless nothing plain is left.
    plain = [row for row in scored if not row.get("markup")]
    scores = [row["similarity"] for row in (plain or scored)]
    if not scores:
        # Nothing could be compared: usually no page image to crop, which is not a
        # verdict on the text. Say so instead of calling a document "empty".
        return "unavailable" if any(row.get("error") for row in results) else "empty"
    median = float(np.median(scores))
    if median < STRONG:
        # Two disagreeing blocks are a hint, not a verdict: the gate samples suspects
        # first, so a short document can reach 100% disagreement on two pages.
        return "fail" if len(scores) >= MIN_SAMPLE else "warn"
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


# ---------------------------------------------------------------- second opinion

# The reviewer runs on the cheap model: pro cost several times more, took 17 s per
# entry, and on this corpus did not judge glyphs better than flash once thinking was
# on. Pro is opt-in through LIBRARY_GATE_MODEL when something needs arguing about.
DEEPSEEK = {"endpoint": "https://api.deepseek.com/v1", "model": "deepseek-flash",
            "fast": "deepseek-flash", "flash_below": "0"}

ADJUDICATE_PROMPT = (
    "You are checking a PDF parser's output against a transcription of the same region "
    "made by a vision model. The transcription may itself be wrong, and the stored text "
    "may contain characters a broken font encoding left behind. You get, for one block, "
    "the stored text, the transcription, and candidate repairs as JSON: each candidate "
    "replaces one fragment with another. Reply with JSON only: "
    '{"keep": [<index>, ...], "drop": [<index>, ...], "why": "<one short sentence>"}. '
    "KEEP a candidate when it restores a character the page really prints but the stored "
    "text lost or encoded differently: an accented or dotless letter in a name, a Greek "
    "or script letter standing where a Latin one appeared, a control character that "
    "carries a symbol such as a degree sign, a minus, a bracket or an end-of-proof box, a "
    "superscript digit, a ligature. Notation may differ in style as long as the meaning "
    "is the same. "
    "DROP a candidate when it changes a number, a variable, an identifier or a formula, "
    "when it adds text the transcription did not show, when it only moves punctuation "
    "around, or when you cannot tell which side the page supports."
)


def deepseek_key() -> str:
    """API key from the environment, the library config, or the harness credentials."""
    key = os.environ.get("LIBRARY_DEEPSEEK_KEY") or knowledge.setting("LIBRARY_DEEPSEEK_KEY", "")
    if key:
        return key
    path = Path(os.path.expanduser("~/.dsh/.credentials.yaml"))
    if path.exists():
        match = re.search(r"(sk-[A-Za-z0-9_\-]{20,})", path.read_text(encoding="utf-8", errors="ignore"))
        if match:
            return match.group(1)
    return ""


def deepseek_model() -> str:
    return os.environ.get("LIBRARY_GATE_MODEL") or knowledge.setting("LIBRARY_GATE_MODEL",
                                                                     DEEPSEEK["model"])


def fast_model() -> str:
    return (os.environ.get("LIBRARY_GATE_FAST_MODEL")
            or knowledge.setting("LIBRARY_GATE_FAST_MODEL", DEEPSEEK["fast"]))


def model_for(entries: int) -> str:
    """Pick the auditing model for this many entries.

    A forced `LIBRARY_GATE_MODEL` wins. Otherwise small audits go to the cheap model:
    below `LIBRARY_GATE_FLASH_BELOW` entries the whole review costs a fraction of a
    cent either way, so spend the latency instead of the reasoning budget. Large
    batches are where the strong model earns its price.
    """
    forced = os.environ.get("LIBRARY_GATE_MODEL") or knowledge.setting("LIBRARY_GATE_MODEL", "")
    if forced:
        return forced
    try:
        threshold = int(os.environ.get("LIBRARY_GATE_FLASH_BELOW")
                        or knowledge.setting("LIBRARY_GATE_FLASH_BELOW", DEEPSEEK["flash_below"]))
    except ValueError:
        threshold = int(DEEPSEEK["flash_below"])
    return fast_model() if entries <= threshold else DEEPSEEK["model"]


def deepseek_ask(user: str, system: str | None = None, max_tokens: int = 2000,
                 timeout: int = 120, model: str | None = None,
                 thinking: bool = True) -> str:
    """One text-only request to the DeepSeek endpoint; raises when the key is missing.

    Thinking stays on by default: measured on 120 hand-verified repairs, turning it
    off made even the strong model drop a fifth of correct entries, because the call
    is a judgement about what a glyph was, not a lookup. `max_tokens` must be large
    enough for the reasoning stream, or the reply comes back empty with finish=length.
    """
    key = deepseek_key()
    if not key:
        raise RuntimeError("no DeepSeek key: set LIBRARY_DEEPSEEK_KEY or sign in with the harness")
    messages = ([{"role": "system", "content": system}] if system else []) + \
               [{"role": "user", "content": user}]
    body = {"model": model or deepseek_model(), "temperature": 0, "max_tokens": max_tokens,
            "messages": messages}
    if not thinking:
        body["thinking"] = {"type": "disabled"}
    request = urllib.request.Request(
        (os.environ.get("LIBRARY_GATE_ENDPOINT") or DEEPSEEK["endpoint"]).rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    with _opener().open(request, timeout=timeout) as response:
        reply = json.loads(response.read().decode("utf-8"))
    choice = reply["choices"][0]
    content = (choice["message"].get("content") or "").strip()
    if not content and choice.get("finish_reason") == "length" and max_tokens < 4000:
        # A reasoning model can spend the whole budget thinking and return nothing;
        # retry once with room, then fail loudly instead of pretending it answered.
        return deepseek_ask(user, system, max_tokens=min(4000, max_tokens * 4), timeout=timeout,
                            model=model, thinking=thinking)
    if not content:
        raise ValueError(f"empty reply (finish={choice.get('finish_reason')!r})")
    return content


def deepseek_json(user: str, system: str | None = None, max_tokens: int = 2000,
                  model: str | None = None) -> dict | list:
    """Ask for JSON and take the outermost JSON document out of the reply."""
    text = deepseek_ask(user, system, max_tokens, model=model)
    for opening, closing in (("{", "}"), ("[", "]")):
        start, end = text.find(opening), text.rfind(closing)
        if start >= 0 and end > start:
            try:
                return json.loads(text[start:end + 1])
            except json.JSONDecodeError:
                continue
    raise ValueError(f"no JSON in the reply: {text[:160]!r}")


def adjudicate(stored: str, seen: str, repairs: list[dict]) -> list[dict]:
    """Keep only the candidate repairs a stronger text model agrees with."""
    if not repairs:
        return []
    listing = [{"index": index, "from": item["from"], "to": item["to"],
                "context": item.get("ctx", "")} for index, item in enumerate(repairs)]
    request = ("Stored text:\n" + stored[:4000] + "\n\nVision transcription:\n" + seen[:4000] +
               "\n\nCandidates:\n" + json.dumps(listing, ensure_ascii=False))
    try:
        reply = deepseek_json(request, ADJUDICATE_PROMPT, max_tokens=2000)
    except (urllib.error.URLError, OSError, ValueError, KeyError, RuntimeError):
        return repairs
    keep = reply.get("keep") if isinstance(reply, dict) else None
    if not isinstance(keep, list):
        return repairs
    chosen = {index for index in keep if isinstance(index, int)}
    return [item for index, item in enumerate(repairs) if index in chosen]


def _audit(entries: list[dict], batch: int, model: str) -> tuple[list[bool], list[str], int]:
    """Ask one model to keep or drop these entries; unmentioned entries are kept."""
    system = ("You audit repairs made to a machine-read PDF. Each entry replaces a fragment "
              "that a broken font encoding left behind. Keep an entry when the replacement is "
              "clearly what the page shows, drop it when it is a typographic preference, a "
              "guess, or a change of meaning. Reply with JSON only: "
              '{"keep": [<index>, ...], "drop": [<index>, ...], "why": "<short reason>"}.')
    flags: list[bool] = []
    reasons: list[str] = []
    failed = 0
    for start in range(0, len(entries), batch):
        chunk = entries[start:start + batch]
        listing = [{"index": index, "page": item.get("pdf_page"), "from": item.get("from"),
                    "to": item.get("to"), "context": item.get("ctx", "")}
                   for index, item in enumerate(chunk)]
        try:
            reply = deepseek_json("Entries:\n" + json.dumps(listing, ensure_ascii=False),
                                  system, max_tokens=2000, model=model)
        except (urllib.error.URLError, OSError, ValueError, RuntimeError) as exc:
            failed += 1
            reasons.append(f"{type(exc).__name__}: {str(exc)[:80]}")
            flags.extend([True] * len(chunk))
            continue
        keep = set(reply.get("keep", [])) if isinstance(reply, dict) else set()
        drop = set(reply.get("drop", [])) if isinstance(reply, dict) else set()
        for index in range(len(chunk)):
            flags.append(False if index in drop else True)
        if isinstance(reply, dict) and reply.get("why"):
            reasons.append(str(reply["why"])[:160])
        del keep  # unmentioned entries stay kept, which `drop` alone decides
    return flags, reasons, failed


def review(prefix: str, write: bool = False, batch: int = 8, limit: int | None = None) -> dict:
    """Audit an existing repair plan with DeepSeek, entry by entry.

    The vision pass proposes repairs one block at a time and cannot see whether a
    replacement is a typographic habit or a real fix. This pass shows a text model each
    entry with its context and asks it to keep or drop the entry.

    Small audits go to the cheap model, but its drops are re-checked by the strong one:
    measured on 120 hand-verified entries the cheap model threw away real repairs, and a
    dropped real repair is a defect that stays in the library, while resurrecting one
    costs a single small request.
    """
    document = doc_of(prefix)
    path = document["folder_path"] / "text-repairs.json"
    if not path.exists():
        return {"document": document["id"], "entries": 0, "kept": 0, "dropped": 0, "note": "no repairs"}
    plan = json.loads(path.read_text(encoding="utf-8"))
    entries = plan.get("repairs", [])
    if limit:
        entries = entries[:limit]
    model = model_for(len(entries))
    flags, reasons, failed = _audit(entries, batch, model)
    revived = 0
    second = DEEPSEEK["model"]
    if not knowledge.setting("LIBRARY_GATE_SECOND_OPINION", ""):
        second = model
    if model != second and not any(flags):
        pass
    elif model != second:
        dropped_index = [index for index, flag in enumerate(flags) if not flag]
        if dropped_index:
            subset = [entries[index] for index in dropped_index]
            verdicts, why, more = _audit(subset, batch, second)
            failed += more
            reasons.extend(why)
            for position, index in enumerate(dropped_index):
                if verdicts[position]:
                    flags[index] = True
                    revived += 1
    kept = [entry for entry, flag in zip(entries, flags) if flag]
    dropped = [entry for entry, flag in zip(entries, flags) if not flag]
    # The reviewer never edits the sidecar. Measured here it drops about half of a
    # small document's repairs and roughly half of those drops are wrong (a dotless i
    # in a name, a control character standing for an end-of-proof box), so its verdict
    # is recorded as a hint for a human, not applied.
    if write and dropped:
        report = document["folder_path"] / "review-report.json"
        report.write_text(json.dumps({"document": document["id"], "model": model,
                                      "second_opinion": second if model != second else None,
                                      "kept": len(kept), "dropped": len(dropped),
                                      "revived": revived, "suspicious": dropped[:40],
                                      "note": "advisory only; nothing was removed"},
                                     ensure_ascii=False, indent=1), encoding="utf-8")
    return {"document": document["id"], "entries": len(entries), "kept": len(kept),
            "dropped": len(dropped), "revived": revived, "model": model,
            "second_opinion": second if model != second else None, "failed_batches": failed,
            "why": reasons[:3], "suspicious": dropped[:20], "write": bool(write),
            "pruned": False}


# ---------------------------------------------------------------- the loop

def iterate(prefix: str, rounds: int = 3, sample: int = 0) -> dict:
    """Read, repair, read again, until a round has nothing left to fix.

    One pass only reaches the first of two adjacent broken glyphs: the second repair's
    context contains the first one, so it stops matching once the first is applied.
    Repairing shifts the text, and the next pass finds what the previous one could not.
    """
    history = []
    for index in range(1, max(1, rounds) + 1):
        payload = check(prefix, sample=sample, write=True)
        step = {"round": index, "checked": payload["checked"], "repaired": payload["flagged"],
                "verdict": payload["verdict"]}
        history.append(step)
        if not payload["flagged"]:
            break
        added = int(apply(prefix).get("applied") or 0)
        step["applied"] = added
        if not added:
            break
    return {"document": _sha(prefix), "rounds": history,
            "verdict": history[-1]["verdict"] if history else "empty",
            "applied": sum(step.get("applied", 0) for step in history)}


def suspect_documents() -> list[dict]:
    """Every document whose stored text still carries a suspect character."""
    import sqlite3
    connection = sqlite3.connect(knowledge.DB)
    try:
        rows = connection.execute("SELECT substr(id, 1, 8), title, body FROM passages").fetchall()
    finally:
        connection.close()
    counts: dict[str, int] = {}
    titles: dict[str, str] = {}
    for short, title, body in rows:
        if body and SUSPECT.search(body):
            counts[short] = counts.get(short, 0) + 1
            titles.setdefault(short, title or short)
    return [{"document": short, "title": titles[short], "blocks": count}
            for short, count in sorted(counts.items(), key=lambda pair: -pair[1])]


def sweep(rounds: int = 3, limit: int | None = None, out: str | None = None) -> dict:
    """Run the gate over every damaged document, looping until each stops changing."""
    targets = suspect_documents()
    if limit:
        targets = targets[:limit]
    rows, started = [], time.time()
    for index, target in enumerate(targets, 1):
        try:
            result = iterate(target["document"], rounds=rounds)
        except Exception as exc:  # one bad document must not end the sweep
            result = {"document": target["document"], "error": f"{type(exc).__name__}: {exc}",
                      "verdict": "error", "applied": 0, "rounds": []}
        result["title"] = target["title"]
        result["suspect_blocks"] = target["blocks"]
        rows.append(result)
        print(f'[{index}/{len(targets)}] {result["document"]} {result["verdict"]:5} '
              f'suspect={target["blocks"]:3} applied={result["applied"]:3} '
              f'rounds={len(result["rounds"])} {result.get("error", "")}'.rstrip(), flush=True)
    summary = {"targets": len(targets), "seconds": round(time.time() - started, 1),
               "applied": sum(row.get("applied", 0) for row in rows),
               "failed": sorted(row["document"] for row in rows if row["verdict"] == "fail"),
               "warned": sorted(row["document"] for row in rows if row["verdict"] == "warn"),
               "errors": sorted(row["document"] for row in rows if row["verdict"] == "error"),
               "documents": rows}
    path = Path(out) if out else Path(__file__).resolve().parent.parent / "staging" / "gate-sweep.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    summary["written"] = str(path)
    return summary


# ---------------------------------------------------------------- calibration

def triage(write: bool = True) -> dict:
    """Collect every reviewer suspicion into one list a human can skim.

    Nothing here changes text: the reviewer only ranks repairs as "probably wrong",
    and this gathers those ranks across the library, largest documents first, so a
    person can sample the ones that matter instead of reading 900 entries.
    """
    documents = []
    for report in sorted(knowledge.ROOT.glob("store/*/*/*/review-report.json")):
        try:
            payload = json.loads(report.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        suspicious = payload.get("suspicious") or []
        if not suspicious:
            continue
        documents.append({"document": payload.get("document", "")[:8],
                          "model": payload.get("model"),
                          "kept": payload.get("kept"), "dropped": payload.get("dropped"),
                          "entries": suspicious})
    documents.sort(key=lambda row: -len(row["entries"]))
    payload = {"documents": len(documents),
               "suspicious": sum(len(row["entries"]) for row in documents),
               "items": documents}
    if write:
        out = knowledge.ROOT / "staging" / "gate-triage.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return payload


def broken(entry: dict) -> bool:
    """A deterministic test for repairs the generator itself got wrong.

    These are not the reviewer's opinion: the replacement changes the markup structure
    (cuts through `<sup>`, introduces a LaTeX command, invents a caret) or empties the
    fragment. They come from a bug that has since been fixed in propose(), but the
    entries they produced are still sitting in side-cars.
    """
    old = entry.get("from") or ""
    new = entry.get("to")
    if new is None:
        return True
    if (old.count("<"), old.count(">"), old.count("\\")) != \
       (new.count("<"), new.count(">"), new.count("\\")):
        return True
    return "^" in new and "^" not in old


def prune(write: bool = True) -> dict:
    """Remove repairs that fail `broken()`, keeping a backup beside each side-car."""
    removed, touched = [], 0
    for path in sorted(knowledge.ROOT.glob("store/*/*/*/text-repairs.json")):
        plan = json.loads(path.read_text(encoding="utf-8"))
        entries = plan.get("repairs", [])
        bad = [entry for entry in entries if broken(entry)]
        if not bad:
            continue
        if write:
            path.with_name(path.name + time.strftime(".prune-%Y%m%d-%H%M%S")).write_text(
                json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
            plan["repairs"] = [entry for entry in entries if not broken(entry)]
            plan["pruned"] = plan.get("pruned", 0) + len(bad)
            path.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
        touched += 1
        removed.append({"document": path.parent.name[:8], "removed": bad[:8]})
    return {"documents": touched, "removed": sum(len(row["removed"]) for row in removed),
            "detail": removed}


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
    loop_cmd = sub.add_parser("iterate", help="check, repair and check again for one document")
    loop_cmd.add_argument("document")
    loop_cmd.add_argument("--rounds", type=int, default=3)
    loop_cmd.add_argument("--sample", type=int, default=0)
    sweep_cmd = sub.add_parser("sweep", help="run the loop over every damaged document")
    sweep_cmd.add_argument("--rounds", type=int, default=3)
    sweep_cmd.add_argument("--limit", type=int, default=None)
    sweep_cmd.add_argument("--out", default=None)
    review_cmd = sub.add_parser("review", help="audit repairs with a stronger text model")
    review_cmd.add_argument("document")
    review_cmd.add_argument("--limit", type=int, default=None)
    review_cmd.add_argument("--write", action="store_true")
    review_cmd.add_argument("--batch", type=int, default=8)
    triage_cmd = sub.add_parser("triage", help="gather reviewer suspicions for a human to sample")
    triage_cmd.add_argument("--dry-run", action="store_true")
    prune_cmd = sub.add_parser("prune", help="drop repairs the generator itself broke")
    prune_cmd.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    if args.command == "probe":
        payload = probe()
    elif args.command == "check":
        sample = args.sample if args.sample is not None else int(
            knowledge.setting("LIBRARY_GATE_SAMPLE", 40))
        payload = check(args.document, args.limit, write=not args.no_write, sample=sample)
    elif args.command == "apply":
        payload = apply(args.document, args.dry_run, args.quality)
    elif args.command == "iterate":
        payload = iterate(args.document, rounds=args.rounds, sample=args.sample)
    elif args.command == "sweep":
        payload = sweep(args.rounds, args.limit, args.out)
    elif args.command == "review":
        payload = review(args.document, args.write, args.batch, args.limit)
    elif args.command == "triage":
        payload = triage(write=not args.dry_run)
    elif args.command == "prune":
        payload = prune(write=not args.dry_run)
    else:
        payload = gold(args.document, args.limit)
    if args.command in ("check", "gold"):
        payload = {key: value for key, value in payload.items() if key != "results"} | {
            "results": payload.get("results", [])[:8]}
    print(json.dumps(payload, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(__import__("sys").argv[1:]))
