"""Export a converted .docx to PDF and build visual QA sheets.

Two kinds of sheet are produced, because they answer different questions:

* ``contact-N.png`` -- page thumbnails, 12 per sheet. Answers "is the pagination
  sane, did anything explode across a page break".
* ``equations-N.png`` -- one cropped strip per equation, at manuscript scale.
  Answers "is this equation actually rendered, or is it an empty box / tofu".

Both need PyMuPDF (``pymupdf``).  PDF export needs Word; if Word is unavailable
the script still renders an existing PDF passed with ``--pdf``.

Usage
-----
    python render_check.py OUT.docx --outdir qa
    python render_check.py OUT.docx --outdir qa --pdf existing.pdf
    python render_check.py OUT.docx --outdir qa --zoom 2 --per-sheet 9
"""
from __future__ import annotations

import argparse
import contextlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# Word's wdExportFormatPDF / wdExportOptimizeForPrint
_WD_EXPORT_PDF = 17
_WD_EXPORT_OPTIMIZE_PRINT = 0


def export_pdf(docx: Path, pdf: Path) -> Path:
    """Export through Word (the only exporter that matches Word's own layout)."""
    import pythoncom
    import win32com.client as W

    # Word resolves relative paths against its own working directory.
    docx = docx.resolve()
    pdf = pdf.resolve()
    pdf.parent.mkdir(parents=True, exist_ok=True)
    pythoncom.CoInitialize()
    word = document = None
    try:
        word = W.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        document = word.Documents.Open(str(docx), ConfirmConversions=False,
                                       ReadOnly=False, AddToRecentFiles=False)
        # Refresh fields first, or stale REF caches print as raw numbers.
        with contextlib.suppress(Exception):
            document.Fields.Update()
        document.Repaginate()
        document.ExportAsFixedFormat(str(pdf), _WD_EXPORT_PDF,
                                     OptimizeFor=_WD_EXPORT_OPTIMIZE_PRINT)
        return pdf
    finally:
        if document is not None:
            with contextlib.suppress(Exception):
                document.Close(0)
        if word is not None:
            with contextlib.suppress(Exception):
                word.Quit()
        with contextlib.suppress(Exception):
            pythoncom.CoUninitialize()


def page_sheets(pdf_path: Path, outdir: Path, zoom: float, per_sheet: int) -> list[Path]:
    import pymupdf as fitz
    from PIL import Image, ImageDraw

    document = fitz.open(pdf_path)
    pages = []
    for index, page in enumerate(document):
        pixmap = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom))
        target = outdir / f"page-{index + 1:03d}.png"
        pixmap.save(target)
        pages.append(target)

    sheets = []
    columns = 3
    cell_w, cell_h = 300, 445
    rows = max(1, (per_sheet + columns - 1) // columns)
    for start in range(0, len(pages), per_sheet):
        chunk = pages[start:start + per_sheet]
        sheet = Image.new("RGB", (columns * cell_w, rows * cell_h), "#dddddd")
        draw = ImageDraw.Draw(sheet)
        for offset, image_path in enumerate(chunk):
            image = Image.open(image_path)
            image.thumbnail((cell_w - 20, cell_h - 32))
            x = (offset % columns) * cell_w + (cell_w - image.width) // 2
            y = (offset // columns) * cell_h + 22
            sheet.paste(image, (x, y))
            draw.text((x, y - 16), f"Page {start + offset + 1}", fill="black")
        target = outdir / f"contact-{start // per_sheet + 1}.png"
        sheet.save(target)
        sheets.append(target)
    document.close()
    return sheets


def equation_strips(pdf_path: Path, outdir: Path, zoom: float,
                    per_sheet: int) -> list[Path]:
    """Crop each right-aligned equation number and the line it sits on."""
    import pymupdf as fitz
    from PIL import Image, ImageDraw

    document = fitz.open(pdf_path)
    strips = []
    import re

    pattern = re.compile(r"^\((\d+[a-z]?)\)$")
    for page_index, page in enumerate(document):
        width = page.rect.width
        for word in page.get_text("words"):
            text = word[4]
            if not pattern.match(text):
                continue
            # Only numbers parked in the right margin are equation numbers.
            if word[0] < width * 0.72:
                continue
            top, bottom = word[1], word[3]
            clip = fitz.Rect(40, max(0, top - 18), width - 30, min(page.rect.height, bottom + 18))
            pixmap = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip)
            image = Image.frombytes("RGB", [pixmap.width, pixmap.height], pixmap.samples)
            strips.append((text.strip("()"), page_index + 1, image))
    document.close()

    sheets = []
    for start in range(0, len(strips), per_sheet):
        chunk = strips[start:start + per_sheet]
        height = sum(image.height + 30 for _, _, image in chunk) + 10
        sheet = Image.new("RGB", (860, max(height, 60)), "white")
        draw = ImageDraw.Draw(sheet)
        y = 4
        for label, page_no, image in chunk:
            draw.text((8, y + 4), f"Eq. {label}  (p{page_no})", fill="black")
            sheet.paste(image, (14, y + 20))
            y += image.height + 30
        target = outdir / f"equations-{start // per_sheet + 1}.png"
        sheet.save(target)
        sheets.append(target)
    return sheets


def overflow_report(pdf_path: Path, margin: float = 45.0) -> list[dict]:
    """Words that sit in the page margins -- the usual sign of a wide equation."""
    import pymupdf as fitz

    document = fitz.open(pdf_path)
    findings = []
    for index, page in enumerate(document):
        for word in page.get_text("words"):
            if word[0] < margin or word[2] > page.rect.width - margin:
                # Line numbers live outside the text block by design.
                if word[4].isdigit() and word[2] < margin + 10:
                    continue
                findings.append({"page": index + 1, "text": word[4],
                                 "bbox": [round(v, 1) for v in word[:4]]})
    document.close()
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Render a MathType-converted .docx for visual inspection.")
    parser.add_argument("docx", type=Path, help="converted .docx")
    parser.add_argument("--outdir", type=Path, default=Path("qa"), help="output folder")
    parser.add_argument("--pdf", type=Path, help="reuse an existing PDF instead of exporting")
    parser.add_argument("--zoom", type=float, default=1.5, help="render scale (default 1.5)")
    parser.add_argument("--per-sheet", type=int, default=12, help="items per contact sheet")
    parser.add_argument("--no-equations", action="store_true",
                        help="skip the per-equation strips")
    args = parser.parse_args(argv)

    # Check both optional dependencies up front. Failing halfway through the PDF
    # export would leave the user with a PDF and an unexplained traceback.
    missing: list[str] = []
    try:
        import pymupdf  # noqa: F401
    except ImportError:
        try:
            import fitz  # noqa: F401
        except ImportError:
            missing.append("pymupdf")
    try:
        import PIL  # noqa: F401
    except ImportError:
        missing.append("Pillow")
    if missing:
        print(f"render_check.py needs: {', '.join(missing)}", file=sys.stderr)
        print(f"install with: python -m pip install {' '.join(missing)}", file=sys.stderr)
        return 1

    outdir: Path = args.outdir.resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    docx: Path = args.docx.resolve()

    if args.pdf is not None:
        pdf = args.pdf.resolve()
    else:
        pdf = docx.with_suffix(".pdf")
        print(f"exporting {pdf} ...", flush=True)
        export_pdf(docx, pdf)

    print(f"rendering pages from {pdf} ...", flush=True)
    for sheet in page_sheets(pdf, outdir, args.zoom, args.per_sheet):
        print("  ", sheet)
    if not args.no_equations:
        for sheet in equation_strips(pdf, outdir, args.zoom, args.per_sheet):
            print("  ", sheet)
    findings = overflow_report(pdf)
    print(f"\nmargin overflow candidates: {len(findings)}")
    for item in findings[:10]:
        print(f"  page {item['page']}: {item['text']!r} at {item['bbox']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
