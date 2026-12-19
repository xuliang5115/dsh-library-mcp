"""Verify a converted docx: real MathType OLE, preserved structure, sane numbers."""
from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

sys.stdout.reconfigure(encoding="utf8")

NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "o": "urn:schemas-microsoft-com:office:office",
    "v": "urn:schemas-microsoft-com:vml",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}
OLE_NS = "{urn:schemas-microsoft-com:office:office}OLEObject"
V_NS = "{urn:schemas-microsoft-com:vml}"


def cfb_streams(data: bytes) -> list[str] | None:
    """List the CFB directory entries -- proves an OLE object is a real compound file."""
    if data[:8] != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return None
    sect_shift = struct.unpack_from("<H", data, 30)[0]
    num_fat = struct.unpack_from("<I", data, 44)[0]
    dir_start = struct.unpack_from("<I", data, 48)[0]
    difat = [struct.unpack_from("<I", data, 76 + 4 * i)[0] for i in range(109)]
    fat_sectors = [s for s in difat if s < 0xFFFFFFFA][:num_fat]
    size = 1 << sect_shift

    def sector(n):
        off = (n + 1) * size
        return data[off:off + size]

    fat = []
    for s in fat_sectors:
        fat.extend(struct.unpack_from("<%dI" % (size // 4), sector(s), 0))

    def chain(start):
        out, cur, guard = [], start, 0
        while cur < 0xFFFFFFFA and guard < 100000:
            out.append(cur)
            cur = fat[cur]
            guard += 1
        return out

    dirdata = b"".join(sector(s) for s in chain(dir_start))
    names = []
    for i in range(0, len(dirdata), 128):
        entry = dirdata[i:i + 128]
        if len(entry) < 128:
            break
        nlen = struct.unpack_from("<H", entry, 64)[0]
        if entry[66] and 2 <= nlen <= 64:
            names.append(entry[:nlen - 2].decode("utf-16-le", "replace"))
    return names


def paragraph_text(p) -> str:
    return "".join(p.xpath(".//w:t/text()", namespaces=NS))


def fields(tree) -> list[str]:
    """Field instruction text, in document order.

    Word stores fields two ways: complex fields (``fldChar`` begin/separate/end
    wrapping ``instrText``) and simple fields (``fldSimple/@w:instr``).  A field
    that survives a round trip through Word's automation model is frequently
    rewritten from the complex form into the simple form, which loses nothing --
    so both must be counted, or the check reports phantom losses.
    """
    out, stack = [], []
    for node in tree.iter():
        tag = node.tag
        if tag == f"{{{NS['w']}}}fldSimple":
            instruction = node.get(f"{{{NS['w']}}}instr", "")
            if instruction.strip():
                out.append(" ".join(instruction.split()))
        elif tag == f"{{{NS['w']}}}fldChar":
            kind = node.get(f"{{{NS['w']}}}fldCharType")
            if kind == "begin":
                stack.append([])
            elif kind == "separate" and stack:
                out.append(" ".join("".join(stack[-1]).split()))
                stack[-1] = None
            elif kind == "end" and stack:
                stack.pop()
        elif tag == f"{{{NS['w']}}}instrText" and stack and stack[-1] is not None:
            stack[-1].append(node.text or "")
    return out


def media_hashes(parts: dict) -> Counter:
    import hashlib

    return Counter(hashlib.sha256(v).hexdigest()
                   for n, v in parts.items() if n.startswith("word/media/"))


def verify(src: Path, dest: Path, expect: int | None = None) -> dict:
    with ZipFile(src) as z:
        a = {n: z.read(n) for n in z.namelist()}
    with ZipFile(dest) as z:
        b = {n: z.read(n) for n in z.namelist()}

    from lxml import etree as E

    da = E.fromstring(a["word/document.xml"])
    db = E.fromstring(b["word/document.xml"])

    ole = db.findall(".//" + OLE_NS)
    progids = Counter(o.get("ProgID") for o in ole)

    # Every embedded part must be a real CFB with an Equation Native stream.
    embeds = sorted(n for n in b if n.startswith("word/embeddings/"))
    embed_checks = []
    for name in embeds:
        streams = cfb_streams(b[name])
        embed_checks.append({
            "part": name,
            "bytes": len(b[name]),
            "cfb": streams is not None,
            "equation_native": bool(streams and "Equation Native" in streams),
            "streams": streams,
        })

    # Relationships of the OLE objects must resolve.
    rels = E.fromstring(b["word/_rels/document.xml.rels"])
    rel_ids = {r.get("Id") for r in rels}
    unresolved = [o.get(f"{{{NS['r']}}}id") for o in ole
                  if o.get(f"{{{NS['r']}}}id") not in rel_ids]

    # ShapeID of every OLE must match a v:shape id in the same run.
    shape_ids = {s.get("id") for s in db.iter(f"{V_NS}shape")}
    bad_shape = [o.get("ShapeID") for o in ole if o.get("ShapeID") not in shape_ids]

    # Leftover LaTeX delimiters anywhere outside the objects.
    leftover = []
    for p in db.findall(".//w:p", NS):
        text = paragraph_text(p)
        if re.search(r"\\\[|\\tag\{|\\\]", text):
            leftover.append(text[:120])

    # Numbering: the paragraph text of each equation paragraph should be "(N)".
    eq_paragraphs = []
    for p in db.findall(".//w:p", NS):
        if p.find(".//" + OLE_NS) is None:
            continue
        eq_paragraphs.append(paragraph_text(p).replace("\t", "").strip())

    bookmarks_a = set(da.xpath(".//w:bookmarkStart/@w:name", namespaces=NS))
    bookmarks_b = set(db.xpath(".//w:bookmarkStart/@w:name", namespaces=NS))
    fields_a = Counter(fields(da))
    fields_b = Counter(fields(db))

    tables_a = [[paragraph_text(p) for p in t.findall(".//w:p", NS)]
                for t in da.findall(".//w:tbl", NS)]
    tables_b = [[paragraph_text(p) for p in t.findall(".//w:p", NS)]
                for t in db.findall(".//w:tbl", NS)]

    report = {
        "ole_objects": len(ole),
        "progids": dict(progids),
        "all_equation_dsmt4": set(progids) == {"Equation.DSMT4"},
        "embedded_parts": len(embeds),
        "all_embeds_are_cfb": all(e["cfb"] for e in embed_checks),
        "all_embeds_have_equation_native": all(e["equation_native"] for e in embed_checks),
        "unresolved_relationships": unresolved,
        "shapeid_mismatches": bad_shape,
        "leftover_latex_paragraphs": leftover,
        "equation_numbers": eq_paragraphs,
        "figures_preserved": not (media_hashes(a) - media_hashes(b)),
        "tables_preserved": tables_a == tables_b,
        "bookmarks_preserved": bookmarks_a <= bookmarks_b,
        "bookmarks_added": sorted(bookmarks_b - bookmarks_a)[:10],
        "fields_lost": dict((fields_a - fields_b)),
        "fields_added": dict((fields_b - fields_a)),
        "pages_hint": len(db.findall(".//w:p", NS)),
    }
    checks = {
        "progid": report["all_equation_dsmt4"],
        "cfb": report["all_embeds_are_cfb"],
        "equation_native": report["all_embeds_have_equation_native"],
        "rels": not unresolved,
        "shapeid": not bad_shape,
        "leftover": not leftover,
        "figures": report["figures_preserved"],
        "tables": report["tables_preserved"],
        "bookmarks": report["bookmarks_preserved"],
    }
    if expect is not None:
        checks["count"] = report["ole_objects"] == expect
    report["checks"] = checks
    report["ok"] = all(checks.values())
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify a MathType-converted .docx")
    ap.add_argument("src", type=Path, help="original .docx")
    ap.add_argument("dest", type=Path, help="converted .docx")
    ap.add_argument("--expect", type=int, help="expected number of equations")
    ap.add_argument("--json", type=Path, help="write the full report here")
    args = ap.parse_args()

    report = verify(args.src, args.dest, args.expect)
    if args.json:
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    for key, value in report["checks"].items():
        print(f"  {'PASS' if value else 'FAIL'}  {key}")
    print(f"\nequations: {report['ole_objects']}  progids: {report['progids']}")
    print(f"embeds: {report['embedded_parts']}  numbers: {report['equation_numbers'][:6]} ...")
    if report["fields_lost"]:
        print("fields lost:", report["fields_lost"])
    if not report["ok"]:
        for key in ("unresolved_relationships", "shapeid_mismatches",
                    "leftover_latex_paragraphs"):
            if report[key]:
                print(f"{key}: {report[key][:5]}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
