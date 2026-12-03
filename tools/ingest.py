"""Send PDFs from anywhere on the machine into the parsing inbox.

The queue (`gb10_queue.py`, run by the `LiteratureLibrary-GB10-Inbox` logon task)
watches `inbox/`, hashes each file, hands it to MinerU on the GB10 box and writes
the result back under `store/`. This module is the missing front door: it copies
files the way `AGENTS.md` requires (temporary name first, then rename), skips
anything the library already holds, and reports what the queue will do next.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import knowledge

INBOX = knowledge.ROOT / "inbox"
JOBS = knowledge.ROOT / "catalog/gb10-queue"
SUFFIXES = {".pdf"}
LIMIT = 200


def digest(path: Path, chunk: int = 1 << 20) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            hasher.update(block)
    return hasher.hexdigest()


def expand(paths, limit: int = LIMIT):
    """Flatten files and directories into a de-duplicated list of PDFs."""
    found: list[Path] = []
    seen: set[Path] = set()

    def add(candidate: Path):
        resolved = candidate.resolve()
        if resolved in seen:
            return
        seen.add(resolved)
        found.append(resolved)

    for raw in paths:
        item = Path(raw).expanduser()
        if item.is_file() and item.suffix.lower() in SUFFIXES and not item.name.startswith("."):
            add(item)
        elif item.is_dir():
            for child in sorted(item.rglob("*")):
                if len(found) >= limit:
                    break
                if (child.is_file() and child.suffix.lower() in SUFFIXES
                        and not child.name.startswith(".")
                        and not any(part.startswith(".") for part in child.relative_to(item).parts)):
                    add(child)
        elif not item.exists():
            found.append(item)  # reported as missing below
    return found[:limit]


def name_for(source: Path) -> str:
    """Keep the original name, but never overwrite a different file in the inbox."""
    target = INBOX / source.name
    if not target.exists():
        return source.name
    stem, suffix = source.stem, source.suffix
    for index in range(2, 1000):
        candidate = f"{stem} ({index}){suffix}"
        if not (INBOX / candidate).exists():
            return candidate
    raise RuntimeError(f"too many files named like {source.name}")


def place(source: Path) -> Path:
    """Copy under a temporary name, then rename it into view (AGENTS.md rule)."""
    INBOX.mkdir(parents=True, exist_ok=True)
    target = INBOX / name_for(source)
    partial = target.with_name(target.name + ".partial")
    shutil.copy2(source, partial)
    partial.replace(target)
    return target


def job_state(sha: str):
    meta = JOBS / f"{sha}.json"
    if not meta.exists():
        return None
    try:
        return json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def queue_state():
    """Counts by state plus the job closest to finishing."""
    counts: dict[str, int] = {}
    for meta in JOBS.glob("*.json"):
        if meta.name.startswith("."):
            continue
        try:
            state = json.loads(meta.read_text(encoding="utf-8")).get("state", "?")
        except (OSError, ValueError):
            state = "?"
        counts[state] = counts.get(state, 0) + 1
    waiting = sorted(INBOX.glob("*.pdf")) if INBOX.is_dir() else []
    return {"by_state": counts, "waiting_in_inbox": len(waiting),
            "waiting_names": [path.name for path in waiting[:10]]}


def registered(sha: str):
    """Kind and reading index of the document with this hash, or None.

    Covers hand-registered papers in `library/` too, which have no store manifest.
    """
    if not knowledge.DB.exists():
        return None
    try:
        with closing(sqlite3.connect(knowledge.DB.as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute("SELECT kind, reading_index FROM documents WHERE id=?", (sha,)).fetchone()
    except sqlite3.Error:
        return None
    return {"kind": row[0], "reading_index": row[1]} if row else None


def ingest(paths, dry_run: bool = False, limit: int = LIMIT):
    """Queue PDFs, skipping anything already parsed, registered or already queued."""
    queue = queue_state()
    results = []
    for source in expand(paths, limit):
        if not source.exists():
            results.append({"source": str(source), "action": "missing"})
            continue
        sha = digest(source)
        destination = knowledge.object_path(sha)
        existing = destination / "manifest.json"
        job = job_state(sha)
        known = registered(sha)
        if existing.exists():
            action, detail = "already-parsed", str(destination)
        elif known:
            action, detail = "already-registered", str(known.get("readers_path") or known.get("reading_index") or "")
        elif job and job.get("state") in {"waiting", "running", "done"}:
            action, detail = "already-queued", job.get("state")
        elif not dry_run:
            target = place(source)
            action, detail = "queued", target.name
        else:
            action, detail = "would-queue", source.name
        results.append({"source": str(source), "sha256": sha[:16], "action": action, "detail": detail})
    tally: dict[str, int] = {}
    for row in results:
        tally[row["action"]] = tally.get(row["action"], 0) + 1
    return {"dry_run": dry_run, "counts": tally, "files": results, "queue": queue,
            "note": ("Nothing was copied." if dry_run else
                     "Parsing runs in the background; a book takes about 40 minutes. "
                     "Ask for the document again once `queue.by_state.done` grows.")}


def main(argv=None):
    import argparse
    import sys
    parser = argparse.ArgumentParser(description="Queue PDFs into the parsing inbox.")
    parser.add_argument("paths", nargs="+", help="files or directories")
    parser.add_argument("--dry-run", action="store_true", help="report only, copy nothing")
    parser.add_argument("--limit", type=int, default=LIMIT, help="stop after this many files")
    args = parser.parse_args(argv)
    result = ingest(args.paths, args.dry_run, args.limit)
    json.dump(result, sys.stdout, ensure_ascii=False, indent=1)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
