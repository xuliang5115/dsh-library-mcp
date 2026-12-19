"""Equation size / font preferences for newly created MathType objects.

The MathType SDK's ``MTXFormSetPrefs`` / ``MTGetPrefsFromFile`` do not change the
size of equations created through OLE automation -- verified experimentally: the
return status is 0 but the object geometry never moves.  What actually controls
it is the per-user registry block that the MathType UI writes when the user picks
Preferences -> Equation Preferences -> Save to File / Use for New Equations:

    HKEY_CURRENT_USER\\SOFTWARE\\Design Science\\DSMT7\\Sizes\\Full

Any value accepted by the MathType dialog works here ("12 pt", "10.5 pt",
"7 pt").  Styles live next door under ``...\\Styles``.  A fresh MathType process
reads the value when it creates an equation, so the change takes effect for the
very next object in the same SDK session (also verified).

The functions below always restore the previous value, so converting a
document never silently rewrites the user's MathType defaults.
"""
from __future__ import annotations

import contextlib

_SIZES_KEY = r"SOFTWARE\Design Science\DSMT7\Sizes"
_DS_VERSIONS = ("DSMT7", "DSMT6")


def _sizes_key(version: str) -> str:
    return rf"SOFTWARE\Design Science\{version}\Sizes"


def detect_sizes_key() -> str | None:
    """Return the Sizes key of the installed MathType, if any."""
    if not _has_registry():
        return None
    import winreg

    for version in _DS_VERSIONS:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _sizes_key(version)):
                return _sizes_key(version)
        except OSError:
            continue
    return None


def _has_registry() -> bool:
    import sys

    return sys.platform == "win32"


def read_size(key: str | None = None) -> str | None:
    """Current ``Full`` size, e.g. ``'12 pt'``."""
    if not _has_registry():
        return None
    import winreg

    key = key or detect_sizes_key()
    if not key:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            return winreg.QueryValueEx(handle, "Full")[0]
    except OSError:
        return None


def write_size(value: str, key: str | None = None) -> bool:
    if not _has_registry():
        return False
    import winreg

    key = key or detect_sizes_key()
    if not key:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as handle:
            winreg.SetValueEx(handle, "Full", 0, winreg.REG_SZ, value)
        return True
    except OSError:
        return False


@contextlib.contextmanager
def equation_size(value: str | None, key: str | None = None):
    """Temporarily set the default equation size, restoring it afterwards.

    ``value=None`` is a no-op, so callers can pass an optional CLI flag straight
    through.  Values without a unit are treated as points ("10.5" -> "10.5 pt").
    """
    if not value:
        yield None
        return
    text = str(value).strip()
    if text.replace(".", "", 1).isdigit():
        text = f"{text} pt"
    key = key or detect_sizes_key()
    if not key:
        yield None
        return
    previous = read_size(key)
    if not write_size(text, key):
        yield None
        return
    try:
        yield text
    finally:
        if previous is not None:
            write_size(previous, key)
