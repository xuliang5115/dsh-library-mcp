"""Safety helpers for Word/MathType automation.

The original kit started by killing every WINWORD/MathType process.  A library
tool must not do that: the user may have unsaved documents open.  We distinguish
interactive Office processes from the hidden automation instances that Word COM
creates (``WINWORD.EXE /Automation -Embedding`` and ``MathType.exe -Embedding``):

* interactive Word/MathType running  -> refuse to start a MathType job;
* hidden automation instances left over from an earlier run -> kill only those,
  before and after a job, so they neither block nor accumulate.

Everything here is Windows-only; on other platforms the helpers are no-ops.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys

_OFFICE_FILTER = "Name='WINWORD.EXE' OR Name='MathType.exe'"
_AUTOMATION_RE = re.compile(r"/Automation|-Embedding", re.IGNORECASE)


def _ps() -> str | None:
    return shutil.which("powershell") or shutil.which("pwsh")


def list_office_processes() -> list[dict]:
    """Return Win32_Process rows for Word/MathType (pid, name, command line)."""
    if sys.platform != "win32":
        return []
    ps = _ps()
    if not ps:
        return []
    command = (
        "$ErrorActionPreference='SilentlyContinue'; "
        "Get-CimInstance Win32_Process -Filter \"%s\" | "
        "Select-Object ProcessId,Name,CommandLine | ConvertTo-Json -Compress" % _OFFICE_FILTER
    )
    try:
        proc = subprocess.run([ps, "-NoProfile", "-Command", command],
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=20)
    except (OSError, subprocess.SubprocessError):
        return []
    raw = (proc.stdout or "").strip()
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    if isinstance(data, dict):
        data = [data]
    return [row for row in data if isinstance(row, dict)]


def is_automation(row: dict) -> bool:
    return bool(_AUTOMATION_RE.search(row.get("CommandLine") or ""))


def automation_processes() -> list[dict]:
    return [p for p in list_office_processes() if is_automation(p)]


def interactive_processes() -> list[dict]:
    return [p for p in list_office_processes() if not is_automation(p)]


def cleanup_automation() -> list[int]:
    """Terminate leftover automation-only Word/MathType processes; return PIDs."""
    killed: list[int] = []
    for proc in automation_processes():
        pid = proc.get("ProcessId")
        if not pid:
            continue
        try:
            subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                           capture_output=True, timeout=15)
            killed.append(int(pid))
        except (OSError, subprocess.SubprocessError, ValueError):
            continue
    return killed


def running_office() -> list[str]:
    """Interactive Word/MathType processes that make a MathType job unsafe."""
    return sorted({str(p.get("Name") or "") for p in interactive_processes() if p.get("Name")})


def assert_office_closed() -> None:
    """Clean up automation leftovers and refuse if the user has Office open."""
    if sys.platform != "win32":
        return
    cleanup_automation()
    running = running_office()
    if running:
        raise RuntimeError(
            "Close Microsoft Word and MathType before running a MathType job "
            "(currently running: %s). The converter uses Word COM and could quit "
            "or disturb your open documents." % ", ".join(running)
        )
