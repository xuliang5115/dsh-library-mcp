"""Windows inbox, status and terminal controls for GB10 document parsing."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import logging
from logging.handlers import RotatingFileHandler
try:  # POSIX has no msvcrt; the lock is only needed on Windows
    import msvcrt
except ImportError:  # pragma: no cover
    msvcrt = None
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import uuid

import knowledge

ROOT = knowledge.ROOT
INBOX = ROOT / "inbox"
JOBS = ROOT / "catalog/gb10-queue"
OUTPUT = knowledge.STORE
SUFFIXES = {".pdf"}
REMOTE = knowledge.setting("LIBRARY_GB10_SSH", "")
REMOTE_ROOT = knowledge.setting("LIBRARY_REMOTE_ROOT", "papers/gb10-inbox")
LOCAL = REMOTE.strip().lower() in ("", "local", "none")
WORK_ROOT = Path(knowledge.setting("LIBRARY_WORK_ROOT") or (JOBS / "worker"))
WORKER = Path(__file__).with_name("gb10_worker.py")
SSH_DIR = Path(knowledge.setting("LIBRARY_SSH_DIR", str(Path.home() / ".ssh")))
SSH_KEY = Path(knowledge.setting("LIBRARY_SSH_KEY", str(SSH_DIR / "id_ed25519")))
SSH_KNOWN = Path(knowledge.setting("LIBRARY_SSH_KNOWN_HOSTS", str(SSH_DIR / "known_hosts")))
SSH_OPTIONS = [
    "-i", str(SSH_KEY),
    "-o", f"UserKnownHostsFile={SSH_KNOWN}",
    "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
    "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=20", "-o", "ServerAliveCountMax=3",
]

class TransportError(RuntimeError):
    pass

class ParserError(RuntimeError):
    pass

def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()

def read(path):
    return json.loads(path.read_text(encoding="utf-8"))

def write(path, data):
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)

def invoke(program, *args, timeout=300):
    try:
        p = subprocess.run([program, *SSH_OPTIONS, *args], stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise TransportError(str(exc)) from exc
    if p.returncode:
        raise TransportError((p.stderr.strip() or p.stdout.strip() or str(p.returncode))[-650:])
    return p.stdout

def worker(command, sha, suffix, attempt):
    # No submitted file names enter the remote shell.
    if suffix not in SUFFIXES or not re.fullmatch("[0-9a-f]{64}",sha) or not re.fullmatch("[0-9a-f]{32}",attempt):
        raise ValueError("Invalid GB10 job")
    if not LOCAL:
        return json.loads(invoke("ssh", REMOTE, f"python3 {REMOTE_ROOT}/gb10_worker.py {command} {sha} {suffix} {attempt}"))
    if os.name != "posix":
        raise ParserError("Parsing on this machine needs POSIX: the worker serialises jobs with fcntl. "
                          "Point LIBRARY_GB10_SSH at a Linux host, or run the library on that host.")
    python = knowledge.setting("LIBRARY_MINERU_PYTHON") or sys.executable
    env = {**os.environ, "LIBRARY_WORK_ROOT": str(WORK_ROOT)}
    try:
        p = subprocess.run([python, str(WORKER), command, sha, suffix, attempt], env=env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise TransportError(str(exc)) from exc
    if p.returncode:
        raise TransportError((p.stderr.strip() or p.stdout.strip() or str(p.returncode))[-650:])
    return json.loads(p.stdout)

def validate(folder, sha):
    manifest = read(folder / "manifest.json")
    if manifest["source_sha256"] != sha:
        raise ValueError("Result source SHA-256 mismatch")
    paths = set()
    for row in manifest["files"]:
        name = PurePosixPath(row["path"])
        if name.is_absolute() or ".." in name.parts or "\\" in row["path"] or ":" in row["path"]:
            raise ValueError("Invalid result path")
        path = folder.joinpath(*name.parts)
        if path.stat().st_size != row["bytes"] or digest(path) != row["sha256"]:
            raise ValueError(f"Result digest mismatch: {name}")
        paths.add(name.as_posix())
    if not {"markdown.md", "middle_json.json", "structured_content.json"} <= paths:
        raise ValueError("Incomplete result")
    return manifest

def parse_file(source, destination, sha=None, attempt=None):
    """Send a document and recover a verified result. A repeat reuses the GB10 result."""
    sha = sha or digest(source)
    if destination.exists():
        return validate(destination, sha)
    suffix = source.suffix.lower()
    attempt = attempt or uuid.uuid4().hex
    if not worker("probe", sha, suffix, attempt)["has_source"]:
        if LOCAL:
            upload = WORK_ROOT / "jobs" / sha / f"upload-{attempt}"
            upload.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, upload)
        else:
            invoke("scp", str(source), f"{REMOTE}:{REMOTE_ROOT}/jobs/{sha}/upload-{attempt}")
        worker("commit", sha, suffix, attempt)
    remote = worker("kick", sha, suffix, attempt)
    while remote["state"] == "running":
        time.sleep(5)
        remote = worker("kick", sha, suffix, attempt)
    if remote["state"] == "failed":
        raise ParserError(remote.get("error", "GB10 parsing failed"))
    if remote["state"] != "done":
        raise TransportError(f"Unexpected GB10 state: {remote['state']}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="."+destination.name+"-", dir=destination.parent) as tmp:
        work = Path(tmp)
        if LOCAL:
            shutil.copytree(WORK_ROOT / "jobs" / sha / "result", work / "result")
        else:
            invoke("scp", "-r", f"{REMOTE}:{REMOTE_ROOT}/jobs/{sha}/result", str(work))
        result = work / "result"
        manifest = validate(result, sha)
        try:
            result.rename(destination)
        except FileExistsError:
            return validate(destination, sha)
        return manifest

def files():
    if not INBOX.is_dir():
        return []
    return [path for path in sorted(INBOX.iterdir()) if path.is_file() and not path.is_symlink()
            and not path.name.startswith(".") and path.suffix.lower() in SUFFIXES]

def stamp(path):
    s = path.stat()
    return s.st_size, s.st_mtime_ns

@contextmanager
def driver_lock():
    with (JOBS / ".driver.lock").open("a+b") as file:
        file.seek(0)
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            yield False
        else:
            try:
                yield True
            finally:
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)

def build_index(dest):
    """Render the reading index beside a parsed document; a failure only warns."""
    try:
        import bookindex
        index = bookindex.index(bookindex.document(dest.name), force=True, register=True)
        logging.info("index %s %s", dest.name[:16], index["path"])
    except Exception as exc:
        logging.warning("index skipped %s %s", dest.name[:16], exc)

def build_vectors(dest):
    """Embed the new document so semantic search covers it; a failure only warns."""
    try:
        import sqlite3
        import semantic
        if not semantic.available():
            logging.info("vectors skipped %s ml service not running", dest.name[:16])
            return
        db = sqlite3.connect(knowledge.DB)
        db.row_factory = sqlite3.Row
        try:
            result = semantic.build(db)
        finally:
            db.close()
        logging.info("vectors %s %s", dest.name[:16], result.get("embedded"))
    except Exception as exc:
        logging.warning("vectors skipped %s %s", dest.name[:16], exc)


def build_quality(dest):
    """Ask the local vision model whether the parse matches the page.

    Returns a dict with the gate's verdict, or None when the gate is switched off.
    A document is only `done` once this step has run: that is what makes the gate a
    step of ingestion rather than an optional report.
    """
    mode = str(knowledge.setting("LIBRARY_GATE", "on")).strip().lower()
    if mode in ("off", "0", "no", "false"):
        return {"gate": "off"}
    try:
        import quality
        health = quality.probe()
        if not health.get("ok"):
            logging.warning("quality unchecked %s no vision service at %s",
                            dest.name[:16], health.get("endpoint"))
            return {"gate": "unchecked", "endpoint": health.get("endpoint")}
        sample = int(knowledge.setting("LIBRARY_GATE_SAMPLE", 12))
        payload = quality.check(dest.name, sample=sample, write=True)
        logging.info("quality %s %s checked=%s suspect=%s weak=%s repairs=%s",
                     dest.name[:16], payload["verdict"], payload["checked"],
                     payload.get("suspect_blocks"), payload.get("weak"), payload.get("flagged"))
        return {"gate": "on", "verdict": payload["verdict"], "checked": payload["checked"],
                "suspect": payload.get("suspect_blocks"), "weak": payload.get("weak"),
                "repairs": payload.get("flagged")}
    except Exception as exc:
        logging.warning("quality unchecked %s %s", dest.name[:16], exc)
        return {"gate": "unchecked", "error": f"{type(exc).__name__}: {exc}"}


def gate_state(gate):
    """Turn a gate result into the job state: `fail` goes to review, not to done."""
    if not gate:
        return "done"
    strict = str(knowledge.setting("LIBRARY_GATE_STRICT", "0")).strip().lower() in ("1", "on", "yes", "true")
    if gate.get("verdict") == "fail":
        return "review"
    if gate.get("gate") == "unchecked" and strict:
        return "review"
    return "done"


def process(path):
    signature = stamp(path)
    if not signature[0]:
        return
    sha = digest(path)
    if stamp(path) != signature:
        return
    meta = JOBS / f"{sha}.json"
    marker = JOBS / f"{sha}.retry"
    dest = knowledge.object_path(sha)
    job = read(meta) if meta.exists() else {"sha256":sha, "name":path.name, "attempt":uuid.uuid4().hex}
    if marker.exists():
        job.update(state="waiting", attempt=uuid.uuid4().hex, next_attempt=0)
        write(meta, job)
        marker.unlink()
    if job.get("state") in ("failed", "review") or job.get("next_attempt", 0) > time.time():
        return
    job.update(state="running", name=path.name, next_attempt=0, error=None, updated=time.time())
    write(meta, job)
    try:
        manifest = parse_file(path, dest, sha, job["attempt"])
        if stamp(path) != signature or digest(path) != sha:
            raise TransportError("Inbox file changed during processing")
        original = dest / ("source" + path.suffix.lower())
        if original.exists():
            copies = dest / "submissions"
            copies.mkdir(exist_ok=True)
            original = copies / (uuid.uuid4().hex[:8] + path.suffix.lower())
        path.rename(original)
        try:
            knowledge.register_parse(dest, job["name"], manifest)
        except Exception:
            original.rename(path)
            raise
        build_index(dest)
        build_vectors(dest)
        gate = build_quality(dest)
        state = gate_state(gate)
        job.update(state=state, result=str(dest.relative_to(ROOT)), original=str(original.relative_to(ROOT)),
                   pages=manifest["pages"], seconds=manifest["seconds"], quality=gate)
        logging.info("%s %s %s", state, sha[:16], job["result"])
    except ParserError as exc:
        job.update(state="failed", error=str(exc))
        logging.warning("failed %s %s", sha[:16], exc)
    except (TransportError, OSError, ValueError, KeyError, sqlite3.Error) as exc:
        job.update(state="waiting", error=str(exc), next_attempt=time.time()+60)
        logging.warning("waiting %s %s", sha[:16], exc)
    job["updated"] = time.time()
    write(meta, job)

def run_queue(watch=False, interval=15):
    with driver_lock() as active:
        if not active:
            if not watch:
                print("已有队列进程。使用 status 查看进度。")
            return False
        logging.info("queue started watch=%s", watch)
        prior = {}
        while True:
            (JOBS / "worker-heartbeat.txt").write_text(str(time.time()), encoding="ascii")
            current = {}
            for path in files():
                try:
                    current[path] = stamp(path)
                    if current[path] == prior.get(path):
                        process(path)
                except OSError as exc:
                    logging.warning("inbox %s %s", path.name, exc)
            if not watch and prior:
                return True
            if not watch and not current:
                return True
            prior = current
            time.sleep(interval if watch else 2)

def snapshot(limit=12):
    rows = sorted((read(p) for p in JOBS.glob("*.json")), key=lambda x: x["updated"], reverse=True)
    heartbeat = JOBS / "worker-heartbeat.txt"
    counts = {}
    for row in rows:
        counts[row.get("state", "?")] = counts.get(row.get("state", "?"), 0) + 1
    return {"inbox": [f.name for f in files()], "worker_heartbeat": heartbeat.stat().st_mtime if heartbeat.exists() else None,
            "total":len(rows), "states":counts, "jobs":rows[:limit]}

def retry(prefix):
    if not re.fullmatch("[0-9a-f]{8,64}", prefix):
        raise ValueError("输入 status 显示的至少 8 位任务编号")
    matches = list(JOBS.glob(prefix+"*.json"))
    if len(matches) != 1:
        raise ValueError("任务编号不存在或不唯一")
    job = read(matches[0])
    if job["state"] not in ("failed", "review"):
        raise ValueError("只能对失败或待核任务发出手动重试")
    if not any(digest(path) == job["sha256"] for path in files()):
        raise ValueError("请先将同一原件重新放回投递目录")
    matches[0].with_suffix(".retry").touch()

def show():
    data = snapshot()
    print(f"\nGB10 文献队列 | 投递 {len(data['inbox'])} | 历史 {data['total']}\n")
    for job in data["jobs"]:
        gate = job.get("quality") or {}
        mark = gate.get("verdict") or gate.get("gate") or ""
        print(f"{job['sha256'][:16]}  {job['state']:8}  {job['name']}  {mark}")
        if job.get("result") or job.get("error"):
            print(f"  {job.get('result') or job['error']}")
    if data["inbox"]:
        print("投递目录：" + "、".join(data["inbox"]))

def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("run")
    watch = commands.add_parser("watch")
    watch.add_argument("--interval", type=int, default=15)
    status = commands.add_parser("status")
    status.add_argument("--json", action="store_true")
    again = commands.add_parser("retry")
    again.add_argument("job")
    commands.add_parser("tui")
    args = cli.parse_args(argv)
    if args.command in ("run", "watch"):
        for directory in (INBOX, JOBS, OUTPUT):
            directory.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(JOBS/"worker.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
        logging.basicConfig(handlers=[handler], level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
        try:
            run_queue(args.command=="watch", max(3, getattr(args,"interval",15)))
        except Exception:
            logging.exception("queue interrupted")
            raise
    elif args.command == "status":
        if args.json:
            print(json.dumps(snapshot(), ensure_ascii=False, indent=2))
        else:
            show()
    elif args.command == "retry":
        retry(args.job)
        print("已登记重试")
    else:
        while True:
            show()
            try:
                answer = input("\nEnter 刷新 | r <编号> 重试 | q 退出\n> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if answer == "q":
                break
            if answer.startswith("r "):
                try:
                    retry(answer[2:].strip())
                except ValueError as exc:
                    print(exc)

if __name__ == "__main__":
    main()
