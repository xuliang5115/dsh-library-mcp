"""Robust Word automation helpers.

Two failure modes bite every COM-driven Word pipeline, and both are handled
here rather than in the conversion logic:

1. **RPC server unavailable (0x800706BA).**  Word exits -- a crash, a modal
   dialog nobody dismissed, an Office update swapping the DLLs -- and every
   later call on the stale proxy fails.  ``WordSession`` notices, restarts Word
   and retries the callable.
2. **Late-bound dispatch caching.**  ``Paragraphs.Item(n).Range`` re-resolves the
   vtable on every access; after a few thousand calls pywin32 can bind a stale
   descriptor and raise ``<unknown>.ClearFormatting`` / ``<unknown>.SetRange``.
   Early binding through ``gencache`` avoids it, and re-obtaining the object
   from the document (never from a saved reference) makes the failure
   recoverable instead of fatal.
"""
from __future__ import annotations

import contextlib
import sys
import time

RPC_ERRORS = (
    -2147023174,  # 0x800706BA RPC server unavailable (Word died)
    -2147023170,  # 0x800706BE RPC call failed
    -2147417848,  # 0x80010108 object disconnected from its clients
    -2147418111,  # 0x80010001 call rejected by callee (Word busy)
)


def _hresult(exc: BaseException) -> int | None:
    code = getattr(exc, "hresult", None)
    if code is None:
        args = getattr(exc, "args", ())
        code = args[0] if args and isinstance(args[0], int) else None
    return code


def is_rpc_error(exc: BaseException) -> bool:
    return _hresult(exc) in RPC_ERRORS


def is_transient(exc: BaseException) -> bool:
    """True for failures a restart can plausibly cure.

    Covers the RPC family plus the pywin32 late-binding collapse
    (``<unknown>.<member>``), which is a stale vtable rather than a real API
    error and disappears when Word and the proxy are rebuilt.
    """
    if is_rpc_error(exc):
        return True
    message = str(exc)
    return "<unknown>." in message or "Call was rejected" in message


def kill_word() -> int:
    """Terminate every WINWORD.EXE / MathType.exe left behind.

    Returns the number of processes stopped.  Only used after an RPC failure:
    a crashed Word keeps the document locked, and the retry cannot open it
    otherwise.
    """
    if sys.platform != "win32":
        return 0
    import subprocess

    stopped = 0
    for image in ("WINWORD.EXE", "MathType.exe"):
        result = subprocess.run(["taskkill", "/F", "/IM", image],
                                capture_output=True, text=True)
        if result.returncode == 0:
            stopped += 1
    time.sleep(1.0)
    return stopped


class WordSession:
    """A Word.Application that restarts itself after an RPC failure."""

    def __init__(self, visible: bool = False, kill_stale_on_failure: bool = True,
                 early_bind: bool = True):
        self.visible = visible
        self.kill_stale_on_failure = kill_stale_on_failure
        self.early_bind = early_bind
        self.app = None
        self.document = None
        self.restarts = 0
        self.binding = "none"

    def __enter__(self) -> "WordSession":
        self.start()
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        import pythoncom
        import win32com.client as W

        pythoncom.CoInitialize()
        self.app = self._dispatch(W)
        self.app.Visible = self.visible
        self.app.DisplayAlerts = 0
        # Stop Word from showing "recover your documents" after a crash.
        with contextlib.suppress(Exception):
            self.app.AutomationSecurity = 3

    def _dispatch(self, W):
        """Prefer early binding: the generated wrapper keeps the vtable stable.

        ``EnsureDispatch`` needs a writable cache directory and a Word type
        library; when either is unavailable it falls back to late binding,
        which still works for short runs.
        """
        if self.early_bind:
            try:
                app = W.gencache.EnsureDispatch("Word.Application")
                self.binding = "early"
                return app
            except Exception:  # noqa: BLE001 - fall back, never fail here
                pass
        self.binding = "late"
        return W.DispatchEx("Word.Application")

    def close(self) -> None:
        if self.document is not None:
            with contextlib.suppress(Exception):
                self.document.Close(0)
            self.document = None
        if self.app is not None:
            with contextlib.suppress(Exception):
                self.app.Quit()
            self.app = None
        with contextlib.suppress(Exception):
            import pythoncom

            pythoncom.CoUninitialize()

    def open(self, path, read_only: bool = False):
        self.document = self.app.Documents.Open(
            str(path), ConfirmConversions=False, ReadOnly=read_only,
            AddToRecentFiles=False)
        return self.document

    # -- resilience --------------------------------------------------------
    def restart(self):
        """Drop the dead session and bring up a fresh Word (no document open)."""
        with contextlib.suppress(Exception):
            if self.document is not None:
                self.document.Close(0)
        with contextlib.suppress(Exception):
            if self.app is not None:
                self.app.Quit()
        self.document = None
        self.app = None
        if self.kill_stale_on_failure:
            kill_word()
        with contextlib.suppress(Exception):
            import pythoncom

            pythoncom.CoUninitialize()
        self.restarts += 1
        self.start()

    def retry(self, action, attempts: int = 3, backoff: float = 3.0):
        """Run ``action()``; on an RPC error, restart Word and try again.

        ``action`` must be idempotent or must re-read its inputs from the live
        document -- it runs more than once.
        """
        last = None
        for attempt in range(attempts):
            try:
                return action()
            except Exception as exc:  # noqa: BLE001
                last = exc
                if not is_rpc_error(exc) or attempt == attempts - 1:
                    raise
                time.sleep(backoff * (attempt + 1))
        raise last  # pragma: no cover - loop either returns or raises
