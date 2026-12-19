"""MCP-side adapter for the MathType kit under ``tools/mathtype``.

The public MCP tool is ``mathtype`` (see ``knowledge_mcp.py``).  A conversion or
report build runs as a background job because Word + MathType automation can
take minutes; callers poll ``action='status'``.  Jobs and their logs live under
``<library root>/catalog/mathtype-jobs/<job_id>/`` so they survive an MCP server
restart and are easy to inspect.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
MATH_DIR = TOOLS_DIR / "mathtype"
SCRIPTS = MATH_DIR / "scripts"
BUILD_SCRIPT = MATH_DIR / "build.py"
MT_ENV = SCRIPTS / "mt_env.py"
CONVERT = SCRIPTS / "convert_docx.py"
VERIFY = SCRIPTS / "verify_docx.py"

sys.path.insert(0, str(SCRIPTS))
import mt_guard  # noqa: E402

_LOCK = threading.Lock()
_JOBS: dict[str, dict] = {}
_ACTIVE: str | None = None


# --------------------------------------------------------------------------- paths

def jobs_dir() -> Path:
    explicit = os.environ.get("LIBRARY_MATHTYPE_JOBS")
    if explicit:
        return Path(explicit)
    try:
        import knowledge
        root = Path(knowledge.ROOT)
    except Exception:
        root = Path(os.environ.get("LIBRARY_ROOT") or TOOLS_DIR.parent)
    return root / "catalog" / "mathtype-jobs"


def _child_env() -> dict:
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    local = env.get("LOCALAPPDATA")
    if local:
        candidate = Path(local) / "Temp"
        if candidate.is_dir():
            env["TEMP"] = str(candidate)
            env["TMP"] = str(candidate)
    return env


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _tail(path: Path, limit: int = 2400) -> str:
    try:
        data = path.read_bytes()
        return data[-limit:].decode("utf-8", errors="replace")
    except OSError:
        return ""


def _pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    try:
        proc = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                              capture_output=True, text=True, encoding="mbcs", errors="replace",
                              timeout=10)
    except (OSError, subprocess.SubprocessError):
        return True  # cannot tell; assume alive to avoid false failure
    return str(pid) in (proc.stdout or "")


# --------------------------------------------------------------------------- state

def _job_dir(job_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", job_id):
        raise ValueError("Invalid job_id")
    return jobs_dir() / job_id


def _read_job(job_id: str) -> dict | None:
    with _LOCK:
        rec = _JOBS.get(job_id)
        if rec is not None:
            return dict(rec)
    path = _job_dir(job_id) / "job.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _save_job(rec: dict) -> None:
    folder = _job_dir(rec["job_id"])
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / "job.json.tmp"
    tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(folder / "job.json")


def _update(job_id: str, **fields) -> dict:
    with _LOCK:
        rec = _JOBS[job_id]
        rec.update(fields)
        _save_job(rec)
        return dict(rec)


def _snapshot(rec: dict) -> dict:
    keys = ("job_id", "action", "state", "created", "started", "finished", "src", "dest",
            "out_dir", "returncode", "error", "log_path", "result")
    out = {k: rec.get(k) for k in keys if rec.get(k) is not None}
    if rec.get("state") == "failed" and rec.get("log_path"):
        tail = _tail(Path(rec["log_path"]))
        if tail:
            out["log_tail"] = tail
    return out


def _append_log(path: Path, text: str) -> None:
    with path.open("a", encoding="utf-8", errors="replace") as fh:
        fh.write(text)


# --------------------------------------------------------------------------- jobs

def _run_worker(job_id: str) -> None:
    global _ACTIVE
    rec = _JOBS[job_id]
    log = Path(rec["log_path"])
    env = _child_env()
    try:
        _update(job_id, state="running", started=_now())
        _append_log(log, "$ " + subprocess.list2cmdline(rec["argv"]) + "\n")
        with log.open("a", encoding="utf-8", errors="replace") as fh:
            proc = subprocess.Popen(rec["argv"], stdout=fh, stderr=subprocess.STDOUT,
                                    env=env, cwd=str(TOOLS_DIR))
            _update(job_id, pid=proc.pid)
            rc = proc.wait()
        _append_log(log, "\n-- exit %s --\n" % rc)
        rec = _JOBS[job_id]
        rec["returncode"] = rc

        if rec["action"] == "convert":
            result, ok, error = _convert_outcome(rec, rc, log, env)
        else:
            result, ok, error = _build_outcome(rec, rc)
        rec["result"] = result
        # Clear hidden automation instances BEFORE publishing a terminal state,
        # so a poller that sees "done" also sees clean process state.
        try:
            mt_guard.cleanup_automation()
        except Exception:
            pass
        rec["state"] = "done" if ok else "failed"
        if error:
            rec["error"] = error
        rec["finished"] = _now()
    except Exception as exc:  # noqa: BLE001
        with _LOCK:
            rec = _JOBS[job_id]
            rec["state"] = "failed"
            rec["error"] = "%s: %s" % (type(exc).__name__, exc)
            rec["finished"] = _now()
            _save_job(rec)
    else:
        with _LOCK:
            _save_job(rec)
    finally:
        # Word COM leaves hidden automation instances behind; clear only those
        # (never an interactive Word/MathType the user may have opened).
        try:
            mt_guard.cleanup_automation()
        except Exception:
            pass
        with _LOCK:
            if _ACTIVE == job_id:
                _ACTIVE = None


def _convert_outcome(rec: dict, rc: int, log: Path, env: dict) -> tuple[dict, bool, str]:
    report_path = Path(rec["job_dir"]) / "convert-report.json"
    verify_path = Path(rec["job_dir"]) / "verify-report.json"
    result: dict = {"src": rec["src"], "dest": rec["dest"], "report_path": str(report_path)}
    if rc != 0:
        return result, False, "convert_docx.py exited %s" % rc
    try:
        conv = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return result, False, "conversion report missing or invalid: %s" % exc
    converted = int(conv.get("converted", 0))
    result.update({"converted": converted, "skipped": conv.get("skipped", []),
                   "word_restarts": conv.get("word_restarts", 0),
                   "requested_size": conv.get("requested_size")})
    # Structural verification: the converted objects must be real Equation.DSMT4 CFB
    # containers, and fields/bookmarks/tables must survive.
    verify_argv = [sys.executable, "-X", "utf8", "-B", str(VERIFY), rec["src"], rec["dest"],
                   "--expect", str(converted), "--json", str(verify_path)]
    with log.open("a", encoding="utf-8", errors="replace") as fh:
        fh.write("\n$ " + subprocess.list2cmdline(verify_argv) + "\n")
        vrc = subprocess.run(verify_argv, stdout=fh, stderr=subprocess.STDOUT, env=env).returncode
    result["verify_report_path"] = str(verify_path)
    try:
        verify = json.loads(verify_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return result, False, "verification report missing or invalid: %s" % exc
    result["verify"] = {"ok": bool(verify.get("ok")), "checks": verify.get("checks", {}),
                        "ole_objects": verify.get("ole_objects"),
                        "progids": verify.get("progids")}
    if vrc != 0 or not verify.get("ok"):
        return result, False, "verify_docx.py failed (see verify_log / log_tail)"
    return result, True, ""


def _build_outcome(rec: dict, rc: int) -> tuple[dict, bool, str]:
    report_path = Path(rec["job_dir"]) / "build-report.json"
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"report_path": str(report_path)}, False, "build report missing or invalid: %s" % exc
    result = {k: report.get(k) for k in ("ok", "md", "draft", "docx", "pdf", "converted",
                                         "verified", "verify_checks", "error", "steps")}
    result["report_path"] = str(report_path)
    if rc != 0 or not report.get("ok"):
        return result, False, report.get("error") or "build.py exited %s" % rc
    return result, True, ""


def _wait(job_id: str, seconds: int) -> dict:
    deadline = time.monotonic() + max(0, seconds)
    while True:
        rec = _read_job(job_id)
        if rec is None:
            return {"ok": False, "error": "Unknown MathType job: %s" % job_id}
        if rec.get("state") not in ("queued", "running"):
            return _snapshot(rec)
        if time.monotonic() >= deadline:
            out = _snapshot(rec)
            out["message"] = ("Job is still running. Poll with action='status', job_id='%s'."
                              % job_id)
            return out
        time.sleep(0.5)


def _start(args: dict, wait_seconds: int) -> dict:
    global _ACTIVE
    action = args.get("action")
    with _LOCK:
        active = _JOBS.get(_ACTIVE) if _ACTIVE else None
        if active is not None and active.get("state") in ("queued", "running"):
            raise ValueError("Another MathType job is already running: %s. Poll action='status' first."
                             % active["job_id"])

    try:
        mt_guard.assert_office_closed()
    except RuntimeError as exc:
        raise ValueError(str(exc)) from None

    job_id = "mt-%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), uuid.uuid4().hex[:6])
    folder = _job_dir(job_id)
    folder.mkdir(parents=True, exist_ok=True)
    log = folder / "run.log"
    env = _child_env()
    python = sys.executable

    if action == "convert":
        src_raw = args.get("docx")
        if not src_raw:
            raise ValueError("action='convert' needs 'docx' (absolute path to a .docx)")
        src = Path(src_raw).expanduser().resolve()
        if src.suffix.lower() != ".docx" or not src.is_file():
            raise ValueError("docx not found or not a .docx file: %s" % src)
        out_raw = args.get("output")
        dest = Path(out_raw).expanduser().resolve() if out_raw else src.with_name(src.stem + "-MathType.docx")
        if dest.resolve() == src:
            raise ValueError("output must differ from docx; the source is never overwritten")
        dest.parent.mkdir(parents=True, exist_ok=True)
        argv = [python, "-X", "utf8", "-B", str(CONVERT), str(src), "-o", str(dest),
                "--report", str(folder / "convert-report.json"), "--quiet"]
        if args.get("size") not in (None, ""):
            argv += ["--size", str(args["size"])]
        if args.get("align"):
            argv += ["--align", str(args["align"])]
        record = {"job_id": job_id, "action": "convert", "state": "queued", "created": _now(),
                  "src": str(src), "dest": str(dest), "job_dir": str(folder),
                  "log_path": str(log), "argv": argv, "pid": None, "returncode": None,
                  "error": None, "result": None}

    elif action == "build":
        md_raw = args.get("markdown")
        if not md_raw:
            raise ValueError("action='build' needs 'markdown' (absolute path to a .md file)")
        md = Path(md_raw).expanduser().resolve()
        if md.suffix.lower() not in (".md", ".markdown") or not md.is_file():
            raise ValueError("markdown not found or not a .md file: %s" % md)
        out_raw = args.get("out_dir")
        out_dir = Path(out_raw).expanduser().resolve() if out_raw else md.parent
        out_dir.mkdir(parents=True, exist_ok=True)
        size = str(args.get("size") or "12")
        argv = [python, "-X", "utf8", "-B", str(BUILD_SCRIPT), str(md),
                "--out-dir", str(out_dir), "--size", size,
                "--report", str(folder / "build-report.json")]
        if args.get("pdf") is False:
            argv.append("--no-pdf")
        record = {"job_id": job_id, "action": "build", "state": "queued", "created": _now(),
                  "src": str(md), "dest": str(out_dir / (md.stem + ".docx")),
                  "out_dir": str(out_dir), "job_dir": str(folder),
                  "log_path": str(log), "argv": argv, "pid": None, "returncode": None,
                  "error": None, "result": None}
    else:
        raise ValueError("Unknown action: %s" % action)

    with _LOCK:
        _JOBS[job_id] = record
        _ACTIVE = job_id
        _save_job(record)
    thread = threading.Thread(target=_run_worker, args=(job_id,), name=job_id, daemon=True)
    thread.start()
    return _wait(job_id, wait_seconds)


# --------------------------------------------------------------------------- public actions

def _env_action() -> dict:
    try:
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-B", str(MT_ENV), "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120, env=_child_env(),
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "ready": False, "error": "mt_env.py timed out"}
    raw = (proc.stdout or "").strip()
    try:
        start = raw.find("{")
        report = json.loads(raw[start:]) if start >= 0 else None
    except ValueError:
        report = None
    if not isinstance(report, dict):
        return {"ok": False, "ready": False, "error": (raw or (proc.stderr or "").strip())[-2000:]}
    return {
        "ok": bool(report.get("ready")),
        "ready": bool(report.get("ready")),
        "problems": report.get("problems", []),
        "python": report.get("python"),
        "mathtype": report.get("mathtype"),
        "office": report.get("office"),
        "sdk_smoke_test": report.get("sdk_smoke_test"),
        "python_deps": report.get("python_deps"),
    }


def _dry_run(args: dict) -> dict:
    src_raw = args.get("docx")
    if not src_raw:
        raise ValueError("action='convert' with dry_run needs 'docx'")
    src = Path(src_raw).expanduser().resolve()
    if src.suffix.lower() != ".docx" or not src.is_file():
        raise ValueError("docx not found or not a .docx file: %s" % src)
    folder = jobs_dir()
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / ("dry-%s.json" % uuid.uuid4().hex[:8])
    argv = [sys.executable, "-X", "utf8", "-B", str(CONVERT), str(src), "--dry-run",
            "--report", str(tmp), "--quiet"]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=180, env=_child_env(), cwd=str(TOOLS_DIR))
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "dry_run timed out"}
    try:
        report = json.loads(tmp.read_text(encoding="utf-8")) if tmp.is_file() else None
    except (OSError, ValueError):
        report = None
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    if proc.returncode != 0 or not report:
        detail = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[-2000:]
        return {"ok": False, "error": detail or "convert_docx.py --dry-run failed"}
    placeholders = report.get("placeholders", [])
    return {"ok": True, "dry_run": True, "docx": str(src), "count": len(placeholders),
            "placeholders": placeholders,
            "note": "No Word/MathType COM was used for the scan. Re-run with dry_run=false to convert."}


def _status_action(args: dict) -> dict:
    job_id = args.get("job_id")
    wait_seconds = int(args.get("wait_seconds") or 0)
    if job_id:
        rec = _read_job(str(job_id))
        if rec is None:
            return {"ok": False, "error": "Unknown MathType job: %s" % job_id}
        if rec.get("state") in ("queued", "running") and _JOBS.get(str(job_id)) is None:
            # Written by an earlier MCP server process; check whether its child is alive.
            if rec.get("pid") and not _pid_alive(int(rec["pid"])):
                rec["state"] = "failed"
                rec["error"] = "worker pid %s is no longer running (server may have restarted; see log)" % rec["pid"]
                rec["finished"] = _now()
                path = _job_dir(str(job_id)) / "job.json"
                path.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
                return _snapshot(rec)
        if wait_seconds and rec.get("state") in ("queued", "running"):
            return _wait(str(job_id), wait_seconds)
        return _snapshot(rec)
    # List recent jobs from memory plus disk.
    recs: dict[str, dict] = {}
    try:
        for path in jobs_dir().glob("*/job.json"):
            try:
                r = json.loads(path.read_text(encoding="utf-8"))
                recs[r["job_id"]] = r
            except (OSError, ValueError, KeyError):
                continue
    except OSError:
        pass
    for jid, r in _JOBS.items():
        recs[jid] = dict(r)
    ordered = sorted(recs.values(), key=lambda r: r.get("created", ""), reverse=True)[:10]
    jobs = []
    for r in ordered:
        res = r.get("result") or {}
        item = {k: r.get(k) for k in ("job_id", "action", "state", "created", "finished",
                                      "src", "dest", "out_dir", "error") if r.get(k) is not None}
        if res:
            item["converted"] = res.get("converted")
            item["verified"] = res.get("verified", (res.get("verify") or {}).get("ok"))
            if r.get("action") == "convert":
                item["docx"] = res.get("dest")
            else:
                item["docx"] = res.get("docx")
                item["pdf"] = res.get("pdf")
        jobs.append(item)
    return {"ok": True, "jobs": jobs}


def call(args: dict) -> dict:
    """Entry point used by knowledge_mcp.call for the `mathtype` tool."""
    action = args.get("action") or "env"
    if action == "env":
        return _env_action()
    if action == "status":
        return _status_action(args)
    if action == "convert":
        if args.get("dry_run") or args.get("dryRun"):
            return _dry_run(args)
        wait = int(args.get("wait_seconds") if args.get("wait_seconds") is not None else 20)
        wait = max(0, min(45, wait))
        return _start(args, wait)
    if action == "build":
        wait = int(args.get("wait_seconds") if args.get("wait_seconds") is not None else 20)
        wait = max(0, min(45, wait))
        return _start(args, wait)
    raise ValueError("Unknown action: %s (use env, convert, build, or status)" % action)
