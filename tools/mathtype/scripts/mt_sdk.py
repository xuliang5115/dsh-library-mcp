"""MathType SDK -- thin, dependency-light wrapper over MT6.dll.

The MathType SDK is a flat C API.  Only four entry points matter for building
real ``Equation.DSMT4`` OLE objects:

    MTAPIConnect(0, timeout)          open a connection to the MathType server
    MTSetEqnFromLangStr(ptr, 1, s, n) write LaTeX into a live OLE object
    MTGetLangStrFromEqn(ptr, lang, ..) read the equation back (1 = LaTeX, 2 = MathML)
    MTCloseOleObject(1, ptr)          commit the edit and release the object

``ptr`` is the raw IDispatch pointer of a MathType OLE object that Word has
already activated with ``OLEFormat.DoVerb(2)``.  There is no documented pywin32
property that hands out that pointer, so it is recovered from
``repr(obj._oleobj_)``, which always renders as
``<PyIDispatch at 0x... with obj at 0x...>`` -- the second address is the one
MathType wants.
"""
from __future__ import annotations

import ctypes as C
import re
from pathlib import Path

# Language identifiers accepted by MTSetEqnFromLangStr / MTGetLangStrFromEqn.
LANG_TEX = 1
LANG_MATHML = 2

_STATUS_OK = 0


class _RECT(C.Structure):
    _fields_ = [(name, C.c_int32) for name in ("left", "top", "right", "bottom")]


class _DIMS(C.Structure):
    _fields_ = [("baseline", C.c_int16), ("bounds", _RECT)]


class MathTypeError(RuntimeError):
    """Raised when the MathType SDK reports a failure status."""


def dispatch_pointer(ole_object) -> int:
    """Return the IDispatch address MathType's SDK needs.

    ``ole_object`` is a live pywin32 COM object (e.g. ``shape.OLEFormat.Object``)
    whose server is MathType.  pywin32 prints the retained IDispatch address in
    its repr; there is no public accessor, and ``int()`` on a PyIDispatch does
    not work.
    """
    match = re.search(r"with obj at (0x[0-9A-Fa-f]+)", repr(ole_object._oleobj_))
    if not match:
        raise MathTypeError(
            "Could not recover the IDispatch pointer from "
            f"{ole_object._oleobj_!r}. Is the OLE object really MathType?"
        )
    return int(match.group(1), 16)


class MathTypeSDK:
    """Context manager around MT6.dll."""

    def __init__(self, dll_path: str | Path, timeout: int = 30):
        self.dll_path = str(dll_path)
        self.timeout = timeout
        self._sdk = None
        self._connected = False

    # -- lifecycle ---------------------------------------------------------
    def __enter__(self) -> "MathTypeSDK":
        self.connect()
        return self

    def __exit__(self, *exc_info) -> None:
        self.disconnect()

    def connect(self) -> None:
        if self._connected:
            return
        try:
            sdk = C.WinDLL(self.dll_path)
        except OSError as exc:
            raise MathTypeError(
                f"Cannot load {self.dll_path}: {exc}. "
                "A 32/64-bit mismatch raises WinError 193 -- use a Python whose "
                "bitness matches the DLL."
            ) from exc
        sdk.MTAPIConnect.argtypes = [C.c_int16, C.c_int16]
        sdk.MTAPIConnect.restype = C.c_int16
        sdk.MTSetEqnFromLangStr.argtypes = [C.c_void_p, C.c_int16, C.c_void_p, C.c_int32]
        sdk.MTSetEqnFromLangStr.restype = C.c_int16
        sdk.MTGetLangStrFromEqn.argtypes = [C.c_void_p, C.c_int16, C.c_void_p, C.POINTER(C.c_int32)]
        sdk.MTGetLangStrFromEqn.restype = C.c_int16
        sdk.MTCloseOleObject.argtypes = [C.c_int32, C.c_void_p]
        sdk.MTCloseOleObject.restype = C.c_int16
        sdk.MTGetPrefsFromFile.argtypes = [C.c_char_p, C.c_char_p, C.c_int16]
        sdk.MTGetPrefsFromFile.restype = C.c_int16
        sdk.MTXFormSetPrefs.argtypes = [C.c_int16, C.c_char_p]
        sdk.MTXFormSetPrefs.restype = C.c_int16
        sdk.MTXFormEqn.argtypes = [
            C.c_int16, C.c_int16, C.c_char_p, C.c_int32, C.c_int16,
            C.c_int16, C.c_char_p, C.c_int32, C.c_char_p, C.POINTER(_DIMS),
        ]
        sdk.MTXFormEqn.restype = C.c_int16
        status = sdk.MTAPIConnect(0, self.timeout)
        if status != _STATUS_OK:
            raise MathTypeError(
                f"MTAPIConnect returned {status}. MathType refused the SDK "
                "connection; make sure MathType starts normally by hand."
            )
        self._sdk = sdk
        self._connected = True

    def disconnect(self) -> None:
        if self._connected and self._sdk is not None:
            try:
                self._sdk.MTAPIDisconnect()
            except Exception:  # noqa: BLE001 - teardown must not mask errors
                pass
        self._connected = False
        self._sdk = None

    @property
    def sdk(self):
        if self._sdk is None:
            raise MathTypeError("SDK not connected; use MathTypeSDK as a context manager.")
        return self._sdk

    # -- equations ---------------------------------------------------------
    def set_latex(self, ptr: int, latex: str) -> None:
        """Replace the contents of an activated MathType object with LaTeX."""
        buffer = C.create_unicode_buffer(latex)
        status = self.sdk.MTSetEqnFromLangStr(ptr, LANG_TEX, buffer, len(latex))
        if status != _STATUS_OK:
            raise MathTypeError(f"MTSetEqnFromLangStr returned {status}")

    def get_text(self, ptr: int, lang: int = LANG_TEX, capacity: int = 1 << 20) -> str:
        """Read an equation back as LaTeX (1) or MathML (2)."""
        buffer = C.create_string_buffer(capacity)
        size = C.c_int32(capacity)
        status = self.sdk.MTGetLangStrFromEqn(ptr, lang, buffer, C.byref(size))
        if status != _STATUS_OK:
            raise MathTypeError(f"MTGetLangStrFromEqn(lang={lang}) returned {status}")
        return buffer.value.decode("utf8", "replace")

    def close(self, ptr: int, update: bool = True) -> None:
        """Commit and release an edited object.

        Skipping this leaves the OLE object open and MathType may keep a hidden
        window alive; it is the most common cause of "Word is busy" hangs.
        """
        status = self.sdk.MTCloseOleObject(1 if update else 0, ptr)
        if status != _STATUS_OK:
            raise MathTypeError(f"MTCloseOleObject returned {status}")

    def get_version(self) -> str:
        """Ask MathType for its version through the COM server, not the DLL."""
        try:
            import win32com.client as W

            app = W.Dispatch("MathType.Application")
            try:
                return str(app.Version)
            finally:
                try:
                    app.Quit()
                except Exception:  # noqa: BLE001
                    pass
        except Exception as exc:  # noqa: BLE001
            return f"unknown ({exc})"
