"""Render a page, or one block of a page, to PNG.

The gate and the MCP client both need pixels: a block's ``bbox`` is stored as
normalised coordinates, so a crop is one clip rectangle away from the page.

    python tools/crop.py <document> <pdf_page> [--block N] [--dpi 200] [--out file.png]
"""
from __future__ import annotations

import argparse
import io
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import fitz  # noqa: E402

import bookindex  # noqa: E402
import knowledge  # noqa: E402


def source_pdf(document: dict) -> Path:
    """The PDF behind a document: `source.pdf` in store, `paper.pdf` in library, or the only PDF found."""
    folder = Path(document["folder_path"])
    for name in ("source.pdf", "paper.pdf"):
        candidate = folder / name
        if candidate.is_file():
            return candidate
    found = sorted(folder.glob("*.pdf"))
    if found:
        return found[0]
    raise FileNotFoundError(f"no PDF under {folder}")


def block_rects(prefix: str, page_number: int) -> list[dict]:
    """Blocks of one page with their normalised bbox, straight from the index."""
    with sqlite3.connect(knowledge.DB) as db:
        db.row_factory = sqlite3.Row
        doc_id = knowledge.resolve_id(db, prefix)
        rows = db.execute(
            "SELECT block, kind, bbox, substr(body, 1, 60) AS body FROM passages "
            "WHERE id = ? AND pdf_page = ? ORDER BY block",
            (doc_id, page_number),
        ).fetchall()
    blocks = []
    for row in rows:
        bbox = json.loads(row["bbox"]) if row["bbox"] else None
        blocks.append({"block": row["block"], "kind": row["kind"], "bbox": bbox, "body": row["body"]})
    return blocks


def render(prefix: str, page_number: int, block: int | None = None, dpi: int = 200,
           pad: float = 6.0, max_side: int = 1400) -> tuple[bytes, dict]:
    """PNG bytes for a page or a single block, plus the rectangle that was used.

    ``pad`` is in points and keeps ascenders and subscripts from being clipped.
    ``max_side`` caps the longest side in pixels: a tall block rasterised at a
    fixed dpi grows past what the vision encoder wants, and the extra pixels cost
    seconds per call without adding legibility.
    """
    document = bookindex.document(prefix)
    pdf = source_pdf(document)
    with fitz.open(pdf) as handle:
        page = handle[page_number - 1]
        rect = fitz.Rect(page.rect)
        info = {"document": document["id"][:16], "pdf_page": page_number, "dpi": dpi,
                "kind": None, "block": None}
        if block is not None:
            found = {b["block"]: b for b in block_rects(prefix, page_number)}
            target = found.get(block)
            if target is None:
                raise KeyError(f"no block {block} on page {page_number}")
            if not target["bbox"]:
                raise ValueError(f"block {block} on page {page_number} has no bbox")
            x0, y0, x1, y1 = target["bbox"]
            width, height = page.rect.width, page.rect.height
            if x1 <= x0 or y1 <= y0:
                raise ValueError(f"block {block} on page {page_number} has an inverted bbox")
            if max(x1, y1) <= 2.0:
                # MinerU stores normalised boxes for parsed store documents.
                rect = fitz.Rect(x0 * width - pad, y0 * height - pad,
                                 x1 * width + pad, y1 * height + pad)
            else:
                # Hand-registered papers kept absolute points.
                rect = fitz.Rect(x0 - pad, y0 - pad, x1 + pad, y1 + pad)
            rect = rect & page.rect
            if rect.is_empty or rect.width < 4 or rect.height < 4:
                raise ValueError(f"block {block} on page {page_number} is too small to crop")
            info.update(kind=target["kind"], block=block)
        zoom = dpi / 72.0
        longest = max(rect.width, rect.height) * zoom
        if longest > max_side:
            zoom = max_side / max(rect.width, rect.height)
            dpi = max(96, int(round(zoom * 72)))
        pixmap = page.get_pixmap(clip=rect, matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY)
        info["dpi"] = dpi
        info["rect"] = [round(v, 1) for v in (rect.x0, rect.y0, rect.x1, rect.y1)]
        info["size"] = [pixmap.width, pixmap.height]
        return pixmap.tobytes("png"), info


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render a page or a block to PNG.")
    parser.add_argument("document")
    parser.add_argument("pdf_page", type=int)
    parser.add_argument("--block", type=int, default=None)
    parser.add_argument("--dpi", type=int, default=200)
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)

    data, info = render(args.document, args.pdf_page, args.block, args.dpi)
    if args.out:
        target = Path(args.out)
    else:
        target = Path(tempfile.gettempdir()) / f"crop-{info['document']}-p{args.pdf_page}"
        target = target.with_name(target.name + (f"-b{args.block}" if args.block is not None else "") + ".png")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    print(json.dumps({**info, "path": str(target), "bytes": len(data)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
