"""Turn the gate's proposals into applied repairs, without repeating old ones.

`quality check` leaves proposals in `quality.json`; `quality apply` merges them into
`text-repairs.json`, but the merge is additive, so running it again over a document
whose proposals were already applied duplicates every entry. This walks the library
instead: keep a proposal only if it passes the current guards and its `from` is not
already in the sidecar, apply just those, then hand them to the reviewer.

    python tools/gate_apply.py                # everything that has a quality.json
    python tools/gate_apply.py --limit 3 --dry-run
    python tools/gate_apply.py --no-review --doc d92d7ed5
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sqlite3
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import knowledge
import quality
import textrepair


def documents() -> list[dict]:
    """Every parsed document that carries a quality report, newest first."""
    rows = []
    db = sqlite3.connect(knowledge.DB)
    try:
        for document_id, title, pages in db.execute(
                "SELECT id, title, pages FROM documents ORDER BY pages DESC"):
            folder = knowledge.object_path(document_id)
            if folder is None:
                continue
            report = folder / "quality.json"
            if not report.exists():
                continue
            rows.append({"id": document_id, "title": title, "pages": pages, "folder": folder})
    finally:
        db.close()
    return rows


def stored_from(prefix: str) -> set[str]:
    """The `from` fragments already applied to a document."""
    document = quality.doc_of(prefix)
    sidecar = textrepair.sidecar(document)
    if not sidecar.exists():
        return set()
    try:
        payload = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {entry.get("from") for entry in payload.get("repairs", [])}


def keep(repair: dict) -> bool:
    """The guards that `propose()` applies, restated for repairs already written down."""
    old, new = repair.get("from") or "", repair.get("to") or ""
    if not old or old == new:
        return False
    if any(char in old + new for char in "$\\{}"):
        return False
    if (old.count("<"), old.count(">")) != (new.count("<"), new.count(">")):
        return False
    if "^" in new and "^" not in old:
        return False
    if quality.cosmetic_only(old, new):
        return False
    # `from` carries context (propose widens it until unique), so its length says
    # nothing about how much text changes; the reviewer is what stops insertions.
    return True


def fresh(prefix: str) -> list[dict]:
    """Proposals that pass the guards and are not in the sidecar yet."""
    document = quality.doc_of(prefix)
    report = pathlib.Path(document["folder"]) / "quality.json"
    if not report.exists():
        return []
    payload = json.loads(report.read_text(encoding="utf-8"))
    have = stored_from(prefix)
    picked, seen = [], set()
    for row in payload.get("results", []):
        for repair in row.get("repairs") or []:
            old = repair.get("from")
            if old in have or old in seen or not keep(repair):
                continue
            seen.add(old)
            picked.append({"pdf_page": repair.get("pdf_page") or row.get("pdf_page"),
                           "block": repair.get("block") or row.get("block"),
                           "from": old, "to": repair.get("to") or ""})
    return picked


def apply(prefix: str, repairs: list[dict], dry_run: bool = False) -> dict:
    document = quality.doc_of(prefix)
    plan = {"source_sha256": document["sha256"],
            "generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "note": "repairs proposed by tools/quality.py", "repairs": repairs}
    path = pathlib.Path(document["folder"]) / "gate-plan.json"
    path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return textrepair.apply(document, str(path), dry_run=dry_run)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--doc", default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-review", action="store_true")
    args = parser.parse_args(argv)

    targets = documents()
    if args.doc:
        targets = [d for d in targets if d["id"].startswith(args.doc)]
    if args.limit:
        targets = targets[:args.limit]

    started, applied, reviewed, failed = time.time(), 0, 0, 0
    summary = []
    for index, document in enumerate(targets, 1):
        prefix = document["id"][:8]
        try:
            repairs = fresh(prefix)
            if not repairs:
                summary.append({"document": prefix, "fresh": 0, "applied": 0})
                print(f"[{index}/{len(targets)}] {prefix} nothing new", flush=True)
                continue
            result = apply(prefix, repairs, dry_run=args.dry_run)
            count = int(result.get("applied") or 0)
            applied += count
            reviewed_here = None
            if count and not args.dry_run and not args.no_review:
                report = quality.review(prefix, write=True)
                reviewed_here = {"kept": report["kept"], "dropped": report["dropped"],
                                 "revived": report.get("revived", 0)}
                reviewed += report["kept"]
            summary.append({"document": prefix, "fresh": len(repairs), "applied": count,
                            "review": reviewed_here})
            print(f"[{index}/{len(targets)}] {prefix} fresh={len(repairs)} applied={count} "
                  f"review={reviewed_here} {int(time.time() - started)}s", flush=True)
        except Exception as error:                       # one bad document must not stop the run
            failed += 1
            summary.append({"document": prefix, "error": f"{type(error).__name__}: {error}"})
            print(f"[{index}/{len(targets)}] {prefix} error {type(error).__name__}: {error}",
                  flush=True)

    payload = {"seconds": round(time.time() - started, 2), "targets": len(targets),
               "applied": applied, "kept": reviewed, "errors": failed, "documents": summary}
    out = knowledge.ROOT / "staging" / "gate-apply.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"done {len(targets)} documents, applied {applied}, kept {reviewed}, "
          f"errors {failed} in {payload['seconds'] / 60:.1f} min")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
