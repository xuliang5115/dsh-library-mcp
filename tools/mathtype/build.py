#!/usr/bin/env python
"""Build a Markdown report into a Word .docx whose equations are real MathType
OLE objects, then optionally export a PDF through Word.

This is the Python counterpart of the original mathtype-kit build.ps1.  It is
deliberately safe for use inside a long-lived MCP server: it refuses to start
while Word or MathType is already running instead of killing those processes.

Pipeline:
  1. check MathType + Word + SDK environment (mt_env.py)
  2. Pandoc: Markdown -> draft .docx; LaTeX placeholders are kept as raw text
  3. convert_docx.py: placeholders -> Equation.DSMT4 OLE objects via MathType SDK
  4. postprocess_eq.py: clear leftover LaTeX, single spacing, equation numbers
  5. add_footer.py: centred PAGE field
  6. verify_docx.py: structural proof (ProgID, CFB, Equation Native, fields, ...)
  7. export_pdf.py: Word -> PDF (optional)

Usage (from the repository root):
  python tools/mathtype/build.py report.md
  python tools/mathtype/build.py report.md --out-dir out --size 10.5
  python tools/mathtype/build.py report.md --no-pdf
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE / "scripts"
TEMPLATE = HERE / "templates" / "reference-cn-custom.docx"
sys.path.insert(0, str(SCRIPTS))

import mt_guard  # noqa: E402

PANDOC_FORMAT = "markdown-smart-raw_tex-tex_math_dollars-tex_math_single_backslash"


def _child_env() -> dict:
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    # Word COM resolves its working files through TEMP; a sandbox/redirected
    # temp directory gives "Word cannot create the working file" errors.
    local = env.get("LOCALAPPDATA")
    if local:
        temp = str(Path(local) / "Temp")
        if Path(temp).is_dir():
            env["TEMP"] = temp
            env["TMP"] = temp
    return env


def _find_pandoc() -> str:
    explicit = os.environ.get("PANDOC")
    if explicit and Path(explicit).is_file():
        return explicit
    found = shutil.which("pandoc")
    if found:
        return found
    for candidate in (Path(r"C:\Program Files\Pandoc\pandoc.exe"),
                      Path(r"C:\Program Files (x86)\Pandoc\pandoc.exe")):
        if candidate.is_file():
            return str(candidate)
    raise RuntimeError("Pandoc 3.x not found. Install it or set PANDOC to pandoc.exe.")


def _run(cmd: list[str], env: dict, step: str) -> int:
    print(f"\n== {step} ==", flush=True)
    print("$ " + subprocess.list2cmdline(cmd), flush=True)
    completed = subprocess.run(cmd, env=env)
    print(f"-- {step}: exit {completed.returncode}", flush=True)
    return completed.returncode


def _env_check(python: str, env: dict) -> dict:
    print("== 1/7 MathType environment check ==", flush=True)
    proc = subprocess.run(
        [python, "-X", "utf8", "-B", str(SCRIPTS / "mt_env.py"), "--json"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
    )
    raw = (proc.stdout or "").strip()
    report = None
    try:
        start = raw.find("{")
        if start >= 0:
            report = json.loads(raw[start:])
    except ValueError:
        report = None
    if proc.returncode != 0 or not report or not report.get("ready"):
        detail = raw or (proc.stderr or "").strip()
        problems = report.get("problems") if isinstance(report, dict) else None
        if problems:
            detail += "\n- " + "\n- ".join(problems)
        raise RuntimeError("Environment is not ready:\n" + (detail or "mt_env.py failed"))
    print("READY: MathType %s | Word %s | SDK %s" % (
        (report.get("mathtype") or {}).get("version", ""),
        (report.get("office") or {}).get("version", ""),
        (report.get("sdk_smoke_test") or {}).get("ok", False)), flush=True)
    return report


def build(md: Path, out_dir: Path | None = None, size: str = "12",
          template: Path | None = None, pdf: bool = True,
          keep_draft: bool = True) -> dict:
    md = md.resolve()
    if not md.is_file():
        raise RuntimeError(f"Markdown not found: {md}")
    if md.suffix.lower() not in (".md", ".markdown"):
        raise RuntimeError("action=build expects a Markdown (.md) file; use action=convert for .docx.")
    out_dir = (out_dir or md.parent).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    template = (template or TEMPLATE).resolve()
    if not template.is_file():
        raise RuntimeError(f"Reference template not found: {template}")
    env = _child_env()
    python = sys.executable

    mt_guard.assert_office_closed()
    env_report = _env_check(python, env)
    pandoc = _find_pandoc()

    stem = md.stem
    draft = out_dir / f"{stem}.draft.docx"
    final = out_dir / f"{stem}.docx"
    pdf_path = out_dir / f"{stem}.pdf"
    convert_report = out_dir / f"{stem}.convert-report.json"
    verify_report = out_dir / f"{stem}.verify-report.json"
    steps: list[dict] = []

    def step(label: str, cmd: list[str]) -> int:
        rc = _run(cmd, env, label)
        steps.append({"step": label, "returncode": rc})
        return rc

    try:
        rc = step("2/7 Pandoc draft", [
            pandoc, str(md), "-o", str(draft), "-f", PANDOC_FORMAT,
            "--reference-doc", str(template),
        ])
        if rc != 0:
            raise RuntimeError("Pandoc failed")

        rc = step("3/7 Insert MathType equations", [
            python, "-X", "utf8", "-B", str(SCRIPTS / "convert_docx.py"),
            str(draft), "-o", str(final), "--size", str(size),
            "--report", str(convert_report), "--quiet",
        ])
        if rc != 0:
            raise RuntimeError("MathType conversion failed (see log above)")
        conv = json.loads(convert_report.read_text(encoding="utf-8"))
        converted = int(conv.get("converted", 0))
        if converted <= 0:
            raise RuntimeError("No equations were converted")

        rc = step("4/7 Clean placeholders, spacing, numbering", [
            python, "-X", "utf8", "-B", str(SCRIPTS / "postprocess_eq.py"),
            str(final), "1",
        ])
        if rc != 0:
            raise RuntimeError("postprocess_eq.py failed")

        rc = step("5/7 Footer page field", [
            python, "-X", "utf8", "-B", str(SCRIPTS / "add_footer.py"), str(final),
        ])
        if rc != 0:
            raise RuntimeError("add_footer.py failed")

        rc = step("6/7 Structural verification", [
            python, "-X", "utf8", "-B", str(SCRIPTS / "verify_docx.py"),
            str(draft), str(final), "--expect", str(converted), "--json", str(verify_report),
        ])
        verify = json.loads(verify_report.read_text(encoding="utf-8")) if verify_report.is_file() else {}
        if rc != 0 or not verify.get("ok"):
            raise RuntimeError("verify_docx.py failed: %s" % json.dumps(verify.get("checks", {}), ensure_ascii=False))

        if pdf:
            rc = step("7/7 Export PDF", [
                python, "-X", "utf8", "-B", str(SCRIPTS / "export_pdf.py"),
                str(final), str(pdf_path),
            ])
            if rc != 0:
                raise RuntimeError("export_pdf.py failed")

        result = {
            "ok": True, "md": str(md), "draft": str(draft), "docx": str(final),
            "pdf": str(pdf_path) if pdf else None, "converted": converted,
            "verified": bool(verify.get("ok")),
            "verify_checks": verify.get("checks", {}),
            "convert_report": str(convert_report),
            "verify_report": str(verify_report),
            "environment": {"mathtype": env_report.get("mathtype"),
                            "word": env_report.get("office")},
            "steps": steps,
        }
        if not keep_draft:
            with contextlib.suppress(OSError):
                draft.unlink()
        return result
    except Exception as exc:
        result = {"ok": False, "md": str(md), "draft": str(draft) if draft.is_file() else None,
                  "docx": str(final) if final.is_file() else None,
                  "pdf": str(pdf_path) if pdf and pdf_path.is_file() else None,
                  "error": str(exc), "steps": steps,
                  "convert_report": str(convert_report) if convert_report.is_file() else None,
                  "verify_report": str(verify_report) if verify_report.is_file() else None}
        raise BuildFailure(result) from exc
    finally:
        # Remove hidden automation instances Word/MathType leave behind.  The
        # interactive ones are never touched; assert_office_closed() above
        # already refused to start if any were open.
        try:
            mt_guard.cleanup_automation()
        except Exception:
            pass


class BuildFailure(RuntimeError):
    def __init__(self, result: dict):
        super().__init__(result.get("error", "build failed"))
        self.result = result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a Markdown report with MathType OLE equations")
    parser.add_argument("markdown", type=Path, help="source .md file")
    parser.add_argument("--out-dir", type=Path, help="output directory (default: next to the .md)")
    parser.add_argument("--size", default="12", help="equation size (default: 12)")
    parser.add_argument("--template", type=Path, default=TEMPLATE, help="reference .docx template")
    parser.add_argument("--no-pdf", action="store_true", help="skip PDF export")
    parser.add_argument("--report", type=Path, help="write a JSON build report here")
    parser.add_argument("--drop-draft", action="store_true", help="delete the draft .docx after success")
    args = parser.parse_args(argv)
    started = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        result = build(args.markdown, out_dir=args.out_dir, size=str(args.size),
                       template=args.template, pdf=not args.no_pdf,
                       keep_draft=not args.drop_draft)
    except BuildFailure as exc:
        result = dict(exc.result, started=started, finished=time.strftime("%Y-%m-%d %H:%M:%S"))
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("\nFAILED: " + str(exc), file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        result = {"ok": False, "error": str(exc), "started": started,
                  "finished": time.strftime("%Y-%m-%d %H:%M:%S")}
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("\nFAILED: " + str(exc), file=sys.stderr)
        return 1
    result["started"], result["finished"] = started, time.strftime("%Y-%m-%d %H:%M:%S")
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\nDONE: " + result["docx"])
    if result.get("pdf"):
        print("      " + result["pdf"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
