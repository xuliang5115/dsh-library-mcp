"""GB10-side durable MinerU jobs. Commands receive only validated IDs and extensions."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(os.environ.get("LIBRARY_WORK_ROOT") or Path(__file__).resolve().parent)
VENV = Path(os.environ.get("LIBRARY_MINERU_PYTHON") or (Path.home() / "mineru-venv/bin/python"))

def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()

def save(path, data):
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)

def state(work):
    path = work / "status.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"state": "new"}

def pid_exists(pid):
    try:
        os.kill(pid, 0)
        # A zombie has exited, even though kill(0) succeeds.
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError, TypeError):
        return False

def kick(work, args):
    with (work / "dispatch.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = state(work)
        if (work / "result/manifest.json").is_file():
            return {"state": "done"}
        if current["state"] == "failed" and current.get("attempt") == args.attempt:
            return current
        if current["state"] == "running" and pid_exists(current.get("pid")):
            return current
        source = work / ("source" + args.suffix)
        if not source.is_file():
            return {"state": "needs_input"}
        with (work / "mineru.log").open("ab", buffering=0) as log:
            process = subprocess.Popen(
                [str(VENV), str(Path(__file__).resolve()), "run", args.hash, args.suffix, args.attempt],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
                env={**os.environ, "HF_HUB_OFFLINE": "1", "MINERU_MODEL_SMALL_BACKEND": "onnx"},
            )
        result = {"state": "running", "attempt": args.attempt, "pid": process.pid}
        save(work / "status.json", result)
        return result

def run(work, args):
    with (work / "dispatch.lock").open("a") as dispatch:
        fcntl.flock(dispatch, fcntl.LOCK_EX)
    with (ROOT / "mineru.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (work / "result/manifest.json").is_file():
            return
        source = work / ("source" + args.suffix)
        t0 = time.monotonic()
        try:
            if digest(source) != args.hash:
                raise ValueError("Source SHA-256 mismatch")
            folder = work / f"partial-{args.attempt}-{os.getpid()}"
            folder.mkdir()
            from mineru.parser import parse
            from mineru.parser.writer import FileBasedDataWriter

            result = parse(source, tier="basic")
            result.save(FileBasedDataWriter(str(folder)))
            if not (folder / "markdown.md").read_text(encoding="utf-8").strip():
                raise ValueError("MinerU returned empty Markdown")
            files = []
            for file in sorted(folder.rglob("*")):
                if file.is_file():
                    files.append({"path":file.relative_to(folder).as_posix(), "bytes":file.stat().st_size,
                                  "sha256":digest(file)})
            save(folder / "manifest.json", {
                "source_sha256":args.hash, "suffix":args.suffix, "tier":"basic",
                "seconds":round(time.monotonic()-t0,3), "pages":len(result.pages), "files":files,
            })
            folder.rename(work / "result")
            save(work / "status.json", {"state":"done", "attempt":args.attempt})
        except Exception as exc:
            save(work / "status.json", {"state":"failed", "attempt":args.attempt,
                                        "error":f"{type(exc).__name__}: {exc}"[:600]})
            raise

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("probe","commit","kick","status","run"))
    p.add_argument("hash")
    p.add_argument("suffix", choices=(".pdf",".docx"))
    p.add_argument("attempt")
    args = p.parse_args()
    if not re.fullmatch("[0-9a-f]{64}", args.hash) or not re.fullmatch("[0-9a-f]{32}", args.attempt):
        p.error("Invalid job or attempt")
    work = ROOT / "jobs" / args.hash
    work.mkdir(parents=True, exist_ok=True)
    source = work / ("source" + args.suffix)
    if args.command == "probe":
        response = {"has_source": source.is_file()}
    elif args.command == "commit":
        upload = work / ("upload-" + args.attempt)
        if digest(upload) != args.hash:
            raise ValueError("Uploaded SHA-256 mismatch")
        upload.replace(source)
        response = {"has_source": True}
    elif args.command == "kick":
        response = kick(work, args)
    elif args.command == "status":
        response = state(work)
    else:
        run(work, args)
        return
    print(json.dumps(response, ensure_ascii=False))

if __name__ == "__main__":
    main()
