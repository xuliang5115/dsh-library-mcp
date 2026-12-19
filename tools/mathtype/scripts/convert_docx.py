"""Convert LaTeX placeholder paragraphs in a .docx into real MathType OLE objects.

Generic form of a pipeline verified on a 54-equation manuscript.  It preserves
every existing Word construct -- bookmarks, SEQ fields, sub-lettering, figure and
table parts, styles -- and swaps only the LaTeX placeholder for a genuine
``Equation.DSMT4`` OLE object, in place, through Word's own automation model.
Nothing is re-zipped by hand and no XML is spliced, so the package structure
stays whatever Word itself wrote.

Recognised placeholder shapes (one paragraph each)::

    \\[a=b\\tag{7}\\]          display equation; the number comes from \\tag{...}
    \\[a=b\\tag{2a}\\]         sub-lettering works because the tag is literal text
    \\[a=b\\]                  display equation without a number
    $a=b$                      inline equation

The number inside ``\\tag{...}`` is never regenerated.  Whatever already lives
there -- a SEQ field, a bookmark, the literal "2a" -- is preserved verbatim, so
cross-references keep pointing at the same anchors.

Two details make or break this pipeline
---------------------------------------
1. ``Range.Text`` hides field-code characters.  A paragraph whose ``\\tag{...}``
   contains a SEQ field reports far fewer characters than it occupies in the
   story, so character offsets taken from ``Range.Text`` are wrong by the length
   of the field.  Every position here therefore comes from Word's own ``Find``,
   which returns true story offsets.
2. Paragraphs are edited last to first, so an edit never invalidates the
   positions already collected for earlier paragraphs.

Usage
-----
    python convert_docx.py SRC.docx -o OUT.docx
    python convert_docx.py SRC.docx -o OUT.docx --size 10.5
    python convert_docx.py SRC.docx -o OUT.docx --dry-run
    python convert_docx.py SRC.docx -o OUT.docx --overrides fixes.json

Exit codes: 0 success, 1 environment/usage problem, 2 conversion failure.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
import time
from pathlib import Path

# This skill is installed as a package (e.g. under node_modules), so the scripts
# directory is not ours to write to. Stop Python caching bytecode for the sibling
# modules imported below, which would otherwise create scripts/__pycache__ next to
# installed files. Must be set before the first sibling import.
sys.dont_write_bytecode = True

sys.path.insert(0, str(Path(__file__).resolve().parent))

import mt_env  # noqa: E402
import mt_prefs  # noqa: E402
import mt_sdk  # noqa: E402
import word_session  # noqa: E402

# \[ BODY \tag{LABEL} \]
DISPLAY_TAGGED = re.compile(r"^\s*\\\[(.*?)\\tag\{(.*?)\}\\\]\s*$", re.S)
# \[ BODY \]
DISPLAY_PLAIN = re.compile(r"^\s*\\\[(.*?)\\\]\s*$", re.S)
# $ BODY $
INLINE = re.compile(r"^\s*\$(.+?)\$\s*$")

# Word encodes a manual line break inside Range.Text as U+000B.  It occupies one
# story position, exactly like the <w:br/> it came from, so only the LaTeX copy
# drops it.
_SOFT_BREAKS = str.maketrans({"\x0b": "", "\x0c": ""})

# wdFindStop, wdAlignTabCenter, wdAlignTabRight
_WD_FIND_STOP = 0
_TAB_CENTER = 1
_TAB_RIGHT = 2


def clean_latex(body: str) -> str:
    """Repair artefacts Word introduced when the placeholder was authored.

    Word drops the space after ``\\qquad`` when it wraps a line, turning
    ``\\qquad z`` into ``\\qquadz`` -- an undefined command.  Repairing command
    boundaries is safe; mathematical content is never altered.
    """
    body = body.translate(_SOFT_BREAKS)
    body = re.sub(r"\\(qquad|quad|enspace|thinspace)(?=[A-Za-z])", r"\\\1 ", body)
    body = body.replace("\\[6pt]", r"\\")
    body = re.sub(r"[ \t]+", " ", body)
    return body.strip()


def classify(paragraph_text: str) -> dict | None:
    """Decide whether a paragraph is a LaTeX placeholder, and of which kind."""
    stripped = paragraph_text.replace("\r", "").replace("\n", "")
    match = DISPLAY_TAGGED.match(stripped)
    if match:
        return {"kind": "display", "numbered": True,
                "raw_body": match.group(1), "label": match.group(2).strip()}
    match = DISPLAY_PLAIN.match(stripped)
    if match:
        return {"kind": "display", "numbered": False,
                "raw_body": match.group(1), "label": None}
    match = INLINE.match(stripped)
    if match:
        return {"kind": "inline", "numbered": False,
                "raw_body": match.group(1), "label": None}
    return None


def find_range(paragraph, needle: str, start_after: int | None = None):
    """Locate ``needle`` inside a paragraph using Word's own Find.

    Returns ``(start, end)`` in true story offsets, or ``None``.  ``Range.Text``
    cannot be used for this: it omits field-code characters, so offsets derived
    from it drift by the length of any field inside the paragraph.

    The ``Find`` object is reached through a *fresh* duplicate every time --
    holding on to a ``Range`` across edits is what makes pywin32 bind a stale
    descriptor and fail with ``<unknown>.ClearFormatting``.
    """
    base = paragraph.Range
    target = base.Duplicate
    if start_after is not None:
        target.SetRange(start_after, base.End)
    finder = target.Find
    finder.ClearFormatting()
    finder.Text = needle
    finder.Forward = True
    finder.Wrap = _WD_FIND_STOP
    finder.MatchWildcards = False
    finder.MatchCase = True
    if not finder.Execute():
        return None
    return target.Start, target.End


def collect_placeholders(document) -> list[dict]:
    """First pass over the live document: record positions, touch nothing."""
    found = []
    for index in range(1, document.Paragraphs.Count + 1):
        paragraph = document.Paragraphs.Item(index)
        raw = paragraph.Range.Text.replace("\r", "")
        if "\\[" not in raw and "$" not in raw:
            continue
        info = classify(raw)
        if info is None:
            continue
        info["paragraph_index"] = index
        info["raw"] = raw
        if info["kind"] == "display":
            opening = find_range(paragraph, "\\[")
            if opening is None:
                continue
            if info["numbered"]:
                tag = find_range(paragraph, "\\tag{", opening[1])
                close = find_range(paragraph, "\\]", opening[1])
                if tag is None or close is None:
                    continue
                label_start = tag[1]
                label_end = close[0]
                # The "}" that closes \tag{ belongs to the tag syntax, not to the
                # number.  Trim it from the label span *and* hand it to the tail,
                # otherwise the brace survives as a stray "}" next to the ")".
                label_text = document.Range(label_start, label_end).Text
                if label_text.endswith("}"):
                    label_end -= 1
                info["spans"] = {
                    "head": (opening[0], tag[1]),
                    "label": (label_start, label_end),
                    "tail": (label_end, close[1]),
                }
            else:
                close = find_range(paragraph, "\\]", opening[1])
                if close is None:
                    continue
                info["spans"] = {"head": (opening[0], opening[1]), "label": None,
                                 "tail": close}
        else:
            dollar_open = find_range(paragraph, "$")
            dollar_close = find_range(paragraph, "$", dollar_open[1]) if dollar_open else None
            if dollar_open is None or dollar_close is None:
                continue
            info["spans"] = {"head": dollar_open, "label": None, "tail": dollar_close}
        found.append(info)
    return found


def _insert_equation(document, sdk, position: int, latex: str, record: dict) -> None:
    """Insert one MathType object at ``position`` and fill it with LaTeX."""
    anchor = document.Range(position, position)
    shape = anchor.InlineShapes.AddOLEObject(ClassType="Equation.DSMT4")
    prog_id = shape.OLEFormat.ProgID
    if prog_id != "Equation.DSMT4":
        raise mt_sdk.MathTypeError(
            f"Word created {prog_id!r} instead of Equation.DSMT4. "
            "The MathType OLE registration or the Word add-in is broken."
        )
    # DoVerb(2) = open for edit: MathType takes over the object and exposes it to
    # the SDK.  Without this the object stays an uninitialised stub.
    shape.OLEFormat.DoVerb(2)
    obj = shape.OLEFormat.Object
    pointer = mt_sdk.dispatch_pointer(obj)
    try:
        sdk.set_latex(pointer, "\\[" + latex + "\\]")
        try:
            record["roundtrip"] = sdk.get_text(pointer)[:400]
        except mt_sdk.MathTypeError:
            record["roundtrip"] = None
    finally:
        sdk.close(pointer)
    record["width_pt"] = round(shape.Width, 2)
    record["height_pt"] = round(shape.Height, 2)


def _layout_paragraph(document, paragraph, align: str) -> None:
    """Centre the equation and right-align its number, using tab stops."""
    if align == "none":
        return
    setup = document.PageSetup
    text_width = setup.PageWidth - setup.LeftMargin - setup.RightMargin
    try:
        stops = paragraph.Format.TabStops
        stops.ClearAll()
        stops.Add(text_width / 2, _TAB_CENTER)
        stops.Add(text_width, _TAB_RIGHT)
        paragraph.Format.LeftIndent = 0
        paragraph.Format.RightIndent = 0
        paragraph.Format.FirstLineIndent = 0
        paragraph.Format.Alignment = 0
    except Exception:  # noqa: BLE001 - layout is cosmetic, never fatal
        pass


def _splice(document, sdk, info: dict, body: str, align: str, record: dict) -> None:
    """Replace one placeholder with the equation, preserving its number block.

    Inside the paragraph, edits run right to left so each step leaves the
    still-pending, earlier positions untouched.
    """
    spans = info["spans"]
    head_start, head_end = spans["head"]
    tail_start, tail_end = spans["tail"]
    label_span = spans["label"]

    if label_span is not None:
        # 1. Replace everything from the label's closing brace through the "}\]"
        #    with ")".  The SEQ field and bookmark that carry the number sit
        #    between the label and here, so they survive untouched.
        document.Range(tail_start, tail_end).Delete()
        document.Range(tail_start, tail_start).InsertBefore(")")

        # 2. Open the number: a right-aligned tab plus "(".
        label_start = label_span[0]
        document.Range(label_start, label_start).InsertBefore("\t(")

    # 3. Drop the delimiters and the LaTeX body, then drop the object in place.
    document.Range(head_start, head_end).Delete()
    _insert_equation(document, sdk, head_start, body, record)
    if info["kind"] == "display":
        # Centre tab in front of the object; the number's tab was added in step 2.
        document.Range(head_start, head_start).InsertBefore("\t")
        paragraph = document.Range(head_start, head_start).Paragraphs.Item(1)
        _layout_paragraph(document, paragraph, align)


def convert(src: Path, dest: Path, size: str | None = None, dry_run: bool = False,
            overrides: dict | None = None, align: str = "center-right",
            verbose: bool = True, checkpoint: Path | None = None) -> dict:
    """Run the conversion and return a JSON-serialisable report."""
    overrides = overrides or {}
    # Word resolves relative paths against its own working directory, not the
    # caller's, so every path handed to COM must be absolute.
    src = src.resolve()
    dest = dest.resolve()
    env = mt_env.report()
    if not env["ready"]:
        raise SystemExit("Environment is not ready:\n  - " + "\n  - ".join(env["problems"]))

    preview = scan(src)
    if not preview:
        raise SystemExit(f"No LaTeX placeholders found in {src}")
    if dry_run:
        return {"src": str(src), "dest": None, "dry_run": True,
                "environment": {"python": env["python"], "mathtype": env["mathtype"]},
                "placeholders": preview}

    report = {
        "src": str(src),
        "dest": str(dest),
        "mathtype_dir": env["mathtype"]["dir"],
        "sdk_dll": env["mathtype"]["sdk_dll"],
        "requested_size": size,
        "align": align,
        "started": time.strftime("%Y-%m-%d %H:%M:%S"),
        "equations": [],
        "skipped": [],
    }

    with word_session.WordSession(visible=False) as session:
        # Work on a copy: a crash mid-run can then never damage the source, and a
        # resume always reopens a document that already holds finished objects.
        dest.parent.mkdir(parents=True, exist_ok=True)
        working = dest.with_name(dest.stem + ".partial.docx")
        document = session.open(src)
        placeholders = collect_placeholders(document)
        if not placeholders:
            raise SystemExit("No convertible placeholders found in the live document.")
        document.SaveAs2(str(working), FileFormat=16)

        total = len(placeholders)
        attempt = 0
        while True:
            attempt += 1
            try:
                _remaining(document, overrides, align, report, total, size, verbose,
                           env["mathtype"]["sdk_dll"])
                document.SaveAs2(str(dest), FileFormat=16)
                report["saved"] = True
                break
            except Exception as exc:  # noqa: BLE001
                if not word_session.is_transient(exc) or attempt >= 4:
                    raise
                if verbose:
                    print(f"\n  Word failed ({exc}); restarting and resuming "
                          f"{len(report['equations'])}/{total} done", flush=True)
                with contextlib.suppress(Exception):
                    document.Close(0)
                session.restart()
                document = session.open(working)
            finally:
                if checkpoint is not None:
                    checkpoint.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                          encoding="utf8")

    report["equations"].reverse()
    report["converted"] = len(report["equations"])
    report["word_restarts"] = session.restarts
    report["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with contextlib.suppress(OSError):
        working.unlink()
    return report

def _remaining(document, overrides, align, report, total, size, verbose, dll_path):
    """Convert every not-yet-converted placeholder in ``document``."""
    pending = collect_placeholders(document)
    if not pending:
        return
    sdk = mt_sdk.MathTypeSDK(dll_path)
    sdk.connect()
    try:
        with mt_prefs.equation_size(size):
            # Last paragraph first: an edit only shifts text to its right.
            for info in reversed(pending):
                label = info["label"]
                body = clean_latex(info["raw_body"])
                if label is not None and label in overrides:
                    body = clean_latex(overrides[label])
                if not body:
                    report["skipped"].append({"label": label, "reason": "empty body"})
                    continue
                record = {"label": label, "kind": info["kind"], "latex": body}
                _splice(document, sdk, info, body, align, record)
                report["equations"].append(record)
                if verbose:
                    print(f"  [{len(report['equations']):3d}/{total}] para "
                          f"{info['paragraph_index']:5d} label={str(label):8s} "
                          f"{record.get('width_pt', 0):6.2f}x"
                          f"{record.get('height_pt', 0):5.2f}pt  {body[:46]}", flush=True)
    finally:
        sdk.disconnect()


def scan(path: Path) -> list[dict]:
    """Read placeholders straight from the package (no Word, no COM)."""
    from zipfile import ZipFile

    from lxml import etree as E

    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with ZipFile(path) as archive:
        root = E.fromstring(archive.read("word/document.xml"))
    found = []
    for index, paragraph in enumerate(root.findall(".//w:p", ns), 1):
        text = "".join(paragraph.xpath(".//w:t/text()", namespaces=ns))
        if "\\[" not in text and "$" not in text:
            continue
        info = classify(text)
        if info:
            info["paragraph_index"] = index
            info["latex"] = clean_latex(info["raw_body"])
            found.append(info)
    return found


def load_overrides(path: Path | None) -> dict:
    if path is None:
        return {}
    data = json.loads(path.read_text(encoding="utf8"))
    if not isinstance(data, dict):
        raise SystemExit("--overrides must be a JSON object mapping label -> LaTeX")
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Replace LaTeX placeholder paragraphs with real MathType OLE equations.")
    parser.add_argument("src", type=Path, help="source .docx")
    parser.add_argument("-o", "--output", type=Path,
                        help="output .docx (default: <src>-MathType.docx)")
    parser.add_argument("--size", help='equation size, e.g. 10.5 or "10.5 pt" '
                                       "(default: keep MathType's own setting)")
    parser.add_argument("--overrides", type=Path,
                        help='JSON object {"label": "latex"} replacing selected equations')
    parser.add_argument("--align", choices=["center-right", "none"], default="center-right",
                        help="centre equations with right-aligned numbers (default), "
                             "or leave layout alone")
    parser.add_argument("--dry-run", action="store_true", help="list placeholders and exit")
    parser.add_argument("--list", action="store_true", dest="list_only",
                        help="alias of --dry-run")
    parser.add_argument("--report", type=Path, help="write a JSON report here")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    src: Path = args.src
    if not src.exists():
        print(f"Not found: {src}", file=sys.stderr)
        return 1
    dest = args.output or src.with_name(src.stem + "-MathType.docx")
    if dest.resolve() == src.resolve():
        print("Refusing to overwrite the source; pass a different -o.", file=sys.stderr)
        return 1

    try:
        report = convert(src, dest, size=args.size,
                         dry_run=args.dry_run or args.list_only,
                         overrides=load_overrides(args.overrides),
                         align=args.align, verbose=not args.quiet)
    except SystemExit as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - one clear failure line for the agent
        print(f"Conversion failed: {exc}", file=sys.stderr)
        return 2

    if args.report:
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")

    if report.get("dry_run"):
        print(f"{len(report['placeholders'])} placeholder(s) in {src}")
        for item in report["placeholders"]:
            print(f"  para {item['paragraph_index']:5d}  {item['kind']:7s} "
                  f"label={str(item.get('label')):8s} {item['latex'][:60]}")
        return 0

    print(f"\nConverted {report['converted']} equation(s) -> {dest}")
    return 0 if report["converted"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
