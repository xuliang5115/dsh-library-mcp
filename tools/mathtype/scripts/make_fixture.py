"""Build a small .docx that exercises the converter -- a smoke test per machine.

The fixture is deliberately hostile: every equation number is wrapped in a real
bookmark and a real ``SEQ`` field, exactly like a cross-referenced manuscript, so
the "Range.Text hides field codes" trap is exercised. It also carries prose
between equations, sub-lettering, and constructs that historically break a LaTeX
bridge (``\\begin{cases}``, ``\\qquad``, ``\\sum`` with limits).

Run the converter on it, then ``verify_docx.py --expect 6``. A machine that
passes both is ready for real manuscripts.

Usage
-----
    python make_fixture.py                 # writes mathtype-fixture.docx here
    python make_fixture.py -o test.docx    # choose the path
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Word constants
WD_FIELD_SEQUENCE = 12
WD_FORMAT_DOCX = 16

CASES = [
    # (body, label, seq value, sub-letter)
    # Generic, well-known mathematics only.  Each line exists to stress one
    # construct, not to carry any particular manuscript's content.
    (r"F = ma,", "1", 1, ""),
    (r"\frac{\mathrm{d}}{\mathrm{d}x}\left(\sin x\right) = \cos x,", "2a", 2, "a"),
    (r"\int_{a}^{b} f(x)\,\mathrm{d}x = F(b) - F(a),", "2b", 2, "b"),
    (r"\log\!\left(\frac{a}{b}\right) = \log a - \log b,", "3b", 3, "b"),
    (r"\sum_{k=1}^{n} k^{2} = \frac{n(n+1)(2n+1)}{6} \qquad \pi \approx 3.14", "4", 4, ""),
    (r"f(x)=\begin{cases}x^{2} & x\ge 0 \\ -x & x<0\end{cases},", "5", 5, ""),
]


def build(dest: Path) -> Path:
    import pythoncom
    import win32com.client as W

    # Word resolves relative SaveAs2 paths against *its own* working directory,
    # not the caller's.  Always hand it an absolute path.
    dest = dest.resolve()
    pythoncom.CoInitialize()
    word = document = None
    try:
        word = W.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        document = word.Documents.Add()

        def emit(body: str, label: str, seq_value: int, subletter: str) -> None:
            """Write one placeholder: \\[ body \\tag{ <bm><SEQ>sub }\\]"""
            word.Selection.TypeText("\\[" + body + "\\tag{")
            end = document.Content.End - 1
            document.Bookmarks.Add(f"_Ref_eq{label}", document.Range(end, end))
            field_at = document.Range(document.Content.End - 1, document.Content.End - 1)
            document.Fields.Add(field_at, WD_FIELD_SEQUENCE, f"Equation \\r {seq_value}", False)
            if subletter:
                word.Selection.TypeText(subletter)
            word.Selection.TypeText("}\\]")
            word.Selection.TypeParagraph()

        for body, label, value, sub in CASES:
            emit(body, label, value, sub)

        word.Selection.TypeText("Prose paragraph that must survive conversion.")
        word.Selection.TypeParagraph()

        dest.parent.mkdir(parents=True, exist_ok=True)
        document.SaveAs2(str(dest), FileFormat=WD_FORMAT_DOCX)
        return dest
    finally:
        if document is not None:
            try:
                document.Close(0)
            except Exception:  # noqa: BLE001
                pass
        if word is not None:
            try:
                word.Quit()
            except Exception:  # noqa: BLE001
                pass
        try:
            pythoncom.CoUninitialize()
        except Exception:  # noqa: BLE001
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Create a MathType conversion fixture with real SEQ fields.")
    parser.add_argument("-o", "--output", type=Path, default=Path("mathtype-fixture.docx"),
                        help="output path (default: mathtype-fixture.docx)")
    parser.add_argument("-f", "--force", action="store_true", help="overwrite an existing file")
    args = parser.parse_args(argv)

    if args.output.exists() and not args.force:
        print(f"{args.output} already exists; pass -f to overwrite", file=sys.stderr)
        return 1
    try:
        path = build(args.output)
    except Exception as exc:  # noqa: BLE001
        print(f"Could not build the fixture: {exc}", file=sys.stderr)
        return 2
    print(f"wrote {path} ({len(CASES)} equations, real SEQ fields)")
    print(f"next:  python convert_docx.py {path} -o {path.with_name(path.stem + '-out.docx')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
