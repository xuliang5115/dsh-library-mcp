"""MathType environment discovery -- works on any Windows machine.

Everything the conversion pipeline needs is detected here, so no script in this
skill hard-codes an install path, a DLL path or a preference file.

    python mt_env.py            # human-readable report
    python mt_env.py --json     # machine-readable report

Exit code 0 = ready to convert, 1 = something is missing (details in the report).
"""
from __future__ import annotations

import argparse
import ctypes as C
import json
import os
import platform
import struct
import sys
from pathlib import Path

IS_WIN = sys.platform == "win32"
BITS = struct.calcsize("P") * 8

# Registry roots that hold Design Science / MathType install metadata.
_UNINSTALL_ROOTS = [
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
    r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
]
_DS_ROOTS = [
    r"SOFTWARE\Design Science",
    r"SOFTWARE\WOW6432Node\Design Science",
]
_FALLBACK_DIRS = [
    r"C:\Program Files (x86)\MathType",
    r"C:\Program Files\MathType",
    r"D:\Program Files (x86)\MathType",
    r"D:\Program Files\MathType",
    r"E:\Program Files (x86)\MathType",
    r"E:\Program Files\MathType",
]


def _reg_read(root: str, sub: str):
    if not IS_WIN:
        return None
    try:
        import winreg
    except ImportError:
        return None
    for hive in (winreg.HKEY_CLASSES_ROOT, winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            # Do NOT return from inside a `with` block: that closes the handle
            # before the caller can enumerate it.
            return winreg.OpenKey(hive, sub)
        except OSError:
            continue
    return None


def _reg_values(sub: str) -> dict:
    key = _reg_read("", sub)
    if key is None:
        return {}
    import winreg

    out = {}
    with key:
        i = 0
        while True:
            try:
                name, value, _ = winreg.EnumValue(key, i)
            except OSError:
                break
            out[name] = value
            i += 1
    return out


def _reg_subkeys(sub: str) -> list[str]:
    key = _reg_read("", sub)
    if key is None:
        return []
    import winreg

    out = []
    with key:
        i = 0
        while True:
            try:
                out.append(winreg.EnumKey(key, i))
            except OSError:
                break
            i += 1
    return out


def find_mathtype_dir() -> tuple[Path | None, str]:
    """Locate the MathType install directory and say how it was found."""
    # 1. The OLE server for Equation.DSMT4 is MathType.exe -- most reliable.
    clsid = (_reg_values(r"Equation.DSMT4\CLSID") or {}).get("", "")
    if clsid:
        for view in (r"CLSID\{c}\LocalServer32", r"CLSID\{c}\InprocServer32"):
            exe = (_reg_values(view.format(c=clsid)) or {}).get("", "")
            if exe:
                path = Path(exe.strip('"').split(",")[0])
                if path.exists():
                    return path.parent, f"registry Equation.DSMT4 -> {path}"
    # 2. Uninstall entries written by the MathType installer.
    for root in _UNINSTALL_ROOTS:
        for name in _reg_subkeys(root):
            vals = _reg_values(root + "\\" + name)
            if "mathtype" not in str(vals.get("DisplayName", "")).lower():
                continue
            for candidate in (vals.get("InstallLocation", ""), vals.get("UninstallString", "")):
                if not candidate:
                    continue
                path = Path(str(candidate).strip('"').split('"')[0])
                base = path.parent if path.suffix else path
                if (base / "MathType.exe").exists():
                    return base, f"registry uninstall entry {vals.get('DisplayName')}"
    # 3. Design Science keys often carry the install folder.
    for root in _DS_ROOTS:
        for name in _reg_subkeys(root):
            vals = _reg_values(root + "\\" + name)
            for key in ("InstallDir", "InstallPath", "Path", "AppPath"):
                raw = vals.get(key)
                if raw and Path(str(raw)).is_dir() and (Path(str(raw)) / "MathType.exe").exists():
                    return Path(str(raw)), f"registry {root}\\{name}\\{key}"
    # 4. Last resort: the usual install folders.
    for raw in _FALLBACK_DIRS:
        if (Path(raw) / "MathType.exe").exists():
            return Path(raw), "known install folder"
    return None, "not found"


def find_sdk_dll(mt_dir: Path | None) -> tuple[Path | None, str]:
    """Pick the MT6.dll whose bitness matches the running Python.

    MathType ships System\\64 and System\\32.  A 64-bit Python (the usual case
    with 64-bit Office) must load the 64-bit DLL; loading the wrong one raises
    OSError WinError 193.
    """
    if mt_dir is None:
        return None, "MathType not found"
    order = ["64", "32"] if BITS == 64 else ["32", "64"]
    for arch in order:
        dll = mt_dir / "System" / arch / "MT6.dll"
        if dll.exists():
            note = "" if arch == str(BITS) else f" (warning: {arch}-bit DLL, Python is {BITS}-bit)"
            return dll, f"System\\{arch}" + note
    return None, "MT6.dll missing under System\\64 and System\\32"


def find_preferences(mt_dir: Path | None) -> list[dict]:
    """MathType .eqp files carry fonts and sizes; report what is available."""
    if mt_dir is None:
        return []
    prefs = mt_dir / "Preferences"
    if not prefs.is_dir():
        return []
    out = []
    for eqp in sorted(prefs.glob("*.eqp")):
        size = None
        try:
            for line in eqp.read_text(encoding="latin-1").splitlines():
                if line.startswith("Full="):
                    size = line.split("=", 1)[1].strip()
                    break
        except OSError:
            pass
        out.append({"path": str(eqp), "name": eqp.stem, "full_size": size})
    return out


def office_info(probe_com: bool = False) -> dict:
    """Word version + the OMML<->MathML transforms Office ships (optional use).

    The version is read from the registry by default.  Probing through COM is
    opt-in (``probe_com=True``) because ``Dispatch`` attaches to whatever Word
    instance is already running and ``Quit()`` would then close the user's --
    or this pipeline's -- open document.
    """
    info = {"winword": None, "version": None, "xsl_dir": None, "mml2omml": None}
    # App Paths is the cheapest reliable source for both path and version.
    exe = (_reg_values(r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\WINWORD.EXE")
           or {}).get("", "")
    if exe:
        path = Path(exe.strip('"'))
        info["winword"] = str(path)
        version = _file_version(path)
        if version:
            info["version"] = version
    if info["version"] is None and probe_com:
        try:
            import win32com.client as W

            app = W.DispatchEx("Word.Application")
            try:
                info["version"] = app.Version
            finally:
                app.Quit()
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            info["error"] = str(exc)
    for root in (r"C:\Program Files\Microsoft Office\Root\Office16",
                 r"C:\Program Files (x86)\Microsoft Office\Root\Office16"):
        xsl = Path(root) / "MML2OMML.XSL"
        if xsl.exists():
            info["xsl_dir"] = root
            info["mml2omml"] = str(xsl)
            break
    return info


def _file_version(path: Path) -> str | None:
    """Major version of an executable, without launching it."""
    try:
        import win32api

        major, minor = win32api.GetFileVersionInfo(str(path), "\\")["FileVersionMS"], \
            win32api.GetFileVersionInfo(str(path), "\\")["FileVersionLS"]
        return f"{major >> 16}.{minor >> 16}"
    except Exception:  # noqa: BLE001
        return None


def python_deps() -> dict:
    out = {}
    for mod, label in (("win32com.client", "pywin32"), ("pythoncom", "pywin32"),
                       ("lxml", "lxml"), ("docx", "python-docx"), ("PIL", "Pillow")):
        try:
            __import__(mod)
            out[label] = True
        except Exception:  # noqa: BLE001
            out.setdefault(label, False)
    try:
        import pymupdf  # noqa: F401

        out["pymupdf"] = True
    except Exception:  # noqa: BLE001
        try:
            import fitz  # noqa: F401

            out["pymupdf"] = True
        except Exception:  # noqa: BLE001
            out["pymupdf"] = False
    return out


def sdk_smoke_test(dll: Path | None) -> dict:
    """Load MT6.dll and open/close the MathType API connection."""
    if dll is None:
        return {"ok": False, "reason": "no DLL"}
    try:
        sdk = C.WinDLL(str(dll))
    except OSError as exc:
        return {"ok": False, "reason": f"WinDLL failed: {exc}"}
    try:
        sdk.MTAPIConnect.argtypes = [C.c_int16, C.c_int16]
        sdk.MTAPIConnect.restype = C.c_int16
        status = sdk.MTAPIConnect(0, 30)
        if status == 0:
            sdk.MTAPIDisconnect()
        return {"ok": status == 0, "MTAPIConnect": status}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": str(exc)}


def report() -> dict:
    mt_dir, how = find_mathtype_dir()
    dll, dll_note = find_sdk_dll(mt_dir)
    deps = python_deps()
    data = {
        "platform": platform.platform(),
        "python": {"version": platform.python_version(), "bits": BITS, "exe": sys.executable},
        "mathtype": {
            "dir": str(mt_dir) if mt_dir else None,
            "found_via": how,
            "exe": str(mt_dir / "MathType.exe") if mt_dir and (mt_dir / "MathType.exe").exists() else None,
            "sdk_dll": str(dll) if dll else None,
            "sdk_note": dll_note,
            "progid_registered": bool(_reg_values(r"Equation.DSMT4\CLSID")),
        },
        "preferences": find_preferences(mt_dir),
        "python_deps": deps,
        "office": office_info(),
    }
    data["sdk_smoke_test"] = sdk_smoke_test(dll)
    problems = []
    if mt_dir is None:
        problems.append("MathType is not installed (or its registry entries were removed).")
    if dll is None:
        problems.append("MT6.dll not found -- is this a full MathType (not just the fonts)?")
    if dll is not None and dll_note.startswith(" (warning"):
        problems.append(
            f"Python is {BITS}-bit but only the {dll.parent.name}-bit MT6.dll exists; "
            "use a Python whose bitness matches the DLL."
        )
    if not data["mathtype"]["progid_registered"]:
        problems.append("Equation.DSMT4 is not registered; run the MathType installer/repair.")
    for dep in ("pywin32", "lxml"):
        if not deps.get(dep):
            problems.append(f"Python package missing: {dep}")
    if not data["office"].get("version"):
        problems.append("Microsoft Word is not reachable (no WINWORD.EXE registration).")
    if not data["sdk_smoke_test"].get("ok"):
        problems.append(f"MT6.dll API smoke test failed: {data['sdk_smoke_test']}")
    data["problems"] = problems
    data["ready"] = not problems
    return data


def main() -> int:
    ap = argparse.ArgumentParser(description="Report the MathType conversion environment.")
    ap.add_argument("--json", action="store_true", help="emit JSON instead of prose")
    args = ap.parse_args()
    data = report()
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        mt = data["mathtype"]
        print(f"Python      : {data['python']['version']} ({data['python']['bits']}-bit) {data['python']['exe']}")
        print(f"MathType    : {mt['dir'] or '<not found>'}  [{mt['found_via']}]")
        print(f"SDK DLL     : {mt['sdk_dll'] or '<not found>'}  [{mt['sdk_note']}]")
        print(f"ProgID      : Equation.DSMT4 registered = {mt['progid_registered']}")
        print(f"Word        : {data['office'].get('version') or '<not reachable>'}")
        print(f"Preferences : {', '.join(p['name'] for p in data['preferences']) or '<none>'}")
        print(f"Deps        : {data['python_deps']}")
        print(f"SDK test    : {data['sdk_smoke_test']}")
        if data["problems"]:
            print("\nPROBLEMS")
            for item in data["problems"]:
                print("  -", item)
        else:
            print("\nREADY")
    return 0 if data["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
