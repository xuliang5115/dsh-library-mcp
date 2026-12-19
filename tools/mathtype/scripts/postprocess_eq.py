# -*- coding: utf-8 -*-
"""Post-process a MathType-converted docx:

* strip the LaTeX placeholder text that pandoc left next to each equation
* number the display equations (1), (2), ... after a right tab
* give the equation paragraph single line spacing (fixed body spacing would
  clip a fraction)

Usage: python postprocess_eq.py <docx> [start_number]
"""
import re
import sys

from docx import Document
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

OLE = "{urn:schemas-microsoft-com:office:office}OLEObject"


def strip_placeholder_runs(par):
    """Drop every run after the embedded equation, keep the equation itself."""
    runs = list(par._p.findall(qn("w:r")))
    seen_ole = False
    keep = []
    for r in runs:
        has_ole = r.find(qn("w:object")) is not None or r.find(OLE) is not None or \
            r.find(".//" + qn("w:object")) is not None
        if has_ole:
            seen_ole = True
            keep.append(r)
            continue
        if seen_ole:
            continue  # leftover LaTeX text after the object
        keep.append(r)
    for r in runs:
        if r not in keep:
            par._p.remove(r)
    return seen_ole


def single_spacing(par):
    ppr = par._p.get_or_add_pPr()
    for old in ppr.findall(qn("w:spacing")):
        ppr.remove(old)
    sp = OxmlElement("w:spacing")
    sp.set(qn("w:before"), "0")
    sp.set(qn("w:after"), "0")
    sp.set(qn("w:line"), "240")
    sp.set(qn("w:lineRule"), "auto")
    ppr.append(sp)


def add_number(par, n):
    tab = OxmlElement("w:r")
    tab.append(OxmlElement("w:tab"))
    par._p.append(tab)
    numrun = OxmlElement("w:r")
    etree_rpr = OxmlElement("w:rPr")
    numrun.append(etree_rpr)
    t = OxmlElement("w:t")
    t.text = "(%d)" % n
    numrun.append(t)
    par._p.append(numrun)


def main(path, start=1):
    doc = Document(path)
    n = start
    for par in doc.paragraphs:
        if par._p.find(".//" + qn("w:object")) is None and \
           par._p.find(".//" + OLE) is None:
            continue
        if strip_placeholder_runs(par):
            single_spacing(par)
            add_number(par, n)
            n += 1
    doc.save(path)
    print("cleaned paragraphs:", n - start)


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 1)
