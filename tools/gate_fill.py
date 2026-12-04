"""Backfill the quality gate over documents parsed before the gate existed.

Every document gets a verdict (sampled clean blocks included), and the queue job
record is updated so "done" means "gate passed" instead of "parser returned".

    python tools/gate_fill.py [--sample 6] [--limit N] [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import knowledge  # noqa: E402
import quality  # noqa: E402

ROOT = knowledge.ROOT
JOBS = ROOT / "catalog" / "gb10-queue"
GATE_SAMPLE = 6          # enough for MIN_SAMPLE to mean anything
OUT = ROOT / "staging" / "gate-fill.json"


def documents() -> list[dict]:
    import sqlite3
    db = sqlite3.connect(knowledge.DB)
    db.row_factory = sqlite3.Row
    rows = [dict(row) for row in db.execute("select id, title, pages, folder from documents")]
    return rows


def report_path(document: dict) -> pathlib.Path:
    return pathlib.Path(ROOT) / document["folder"] / "quality.json"


def job_path(document: dict) -> pathlib.Path:
    return JOBS / f"{document['id']}.json"


def write_job(document: dict, gate: str, payload: dict, state: str) -> str:
    path = job_path(document)
    if not path.exists():
        return "no job"
    job = json.loads(path.read_text(encoding="utf-8"))
    job["quality"] = {"gate": "on", "verdict": gate, "checked": payload.get("checked"),
                      "suspect": payload.get("suspect_blocks"), "weak": payload.get("weak"),
                      "repairs": payload.get("flagged")}
    if state != job.get("state"):
        job["state"] = state
    job["updated"] = time.time()
    path.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    return f"job {state}"


def state_for(gate: str) -> str:
    return "review" if gate == "fail" else "done"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=GATE_SAMPLE)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true", help="re-check documents that already have a report")
    args = parser.parse_args(argv)

    targets = [d for d in documents() if args.force or not report_path(d).exists()]
    if args.limit:
        targets = targets[:args.limit]
    print(f"targets {len(targets)} documents, sample {args.sample}, dry_run {args.dry_run}", flush=True)
    if args.dry_run:
        for d in targets:
            print(f"  {d['id'][:8]} {d['pages']:>4}p {d['title'][:60]}", flush=True)
        return 0

    health = quality.probe()
    if not health.get("ok"):
        print(f"no vision service at {health.get('endpoint')}", flush=True)
        return 1

    started = time.time()
    summary, failures = [], 0
    for index, document in enumerate(targets, 1):
        t0 = time.time()
        try:
            payload = quality.check(document["id"], sample=args.sample, write=True)
            gate = payload["verdict"]
            job = write_job(document, gate, payload, state_for(gate))
            summary.append({"document": document["id"][:8], "pages": document["pages"], "verdict": gate,
                            "checked": payload.get("checked"), "flagged": payload.get("flagged"),
                            "suspect": payload.get("suspect_blocks"), "seconds": round(time.time() - t0, 1)})
            print(f"[{index}/{len(targets)}] {document['id'][:8]} {document['pages']:>4}p {gate:5} "
                  f"checked={payload.get('checked')} flagged={payload.get('flagged')} "
                  f"{time.time() - t0:.0f}s {job}", flush=True)
        except Exception as exc:  # noqa: BLE001 - one bad document must not stop the run
            failures += 1
            summary.append({"document": document["id"][:8], "error": f"{type(exc).__name__}: {exc}"})
            print(f"[{index}/{len(targets)}] {document['id'][:8]} error {type(exc).__name__}: {exc}", flush=True)
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps({"targets": len(targets), "sample": args.sample,
                                   "seconds": round(time.time() - started, 1),
                                   "failures": failures, "documents": summary},
                                  ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"done {len(summary)} documents in {(time.time() - started) / 60:.1f} min, {failures} errors", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
