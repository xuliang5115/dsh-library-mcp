---
name: mathtype
description: Convert LaTeX equations in a Word .docx into real MathType OLE objects (Equation.DSMT4) through the MathType SDK, preserving numbering, SEQ fields, bookmarks and cross-references. Use for 公式改为MathType、MathType OLE、Equation.DSMT4、LaTeX转MathType、Word公式转MathType、MathType SDK, or when a manuscript must carry genuine double-clickable MathType equations instead of Word OMML equations or images.
---

# MathType OLE equations from LaTeX

Turns LaTeX placeholder paragraphs inside a `.docx` into genuine MathType OLE
objects — `ProgID="Equation.DSMT4"`, a CFB container holding an
`Equation Native` stream — that open in MathType on double-click. The result is
**not** Word's built-in OMML equation and **not** a picture.

The document is edited in place through Word's own automation model. Existing
numbering, `SEQ` fields, bookmarks, `REF` cross-references, figures, tables and
styles are never rebuilt, so nothing downstream breaks.

## When to use this

- A manuscript holds LaTeX between `\[ ... \]` (often as a template placeholder)
  and the journal or supervisor requires real MathType equations.
- Existing equations are Word OMML and must become MathType OLE objects.
- A document must be made MathType-native without losing its cross-references.

Do **not** use it to *author* mathematics or to convert MathType into LaTeX for
reading — this skill's direction is LaTeX → MathType OLE.

## Hard requirements

| Component | Requirement |
|---|---|
| OS | Windows (COM + OLE). No macOS/Linux path exists. |
| MathType | MathType 7 desktop, full install (not just the fonts). The SDK DLL is `System\<arch>\MT6.dll`. |
| Word | Microsoft Word desktop 2016/2019/2021/365. Word must be installed, not just a viewer. |
| Python | 3.10+, **bitness matching `MT6.dll`**. 64-bit Python ↔ `System\64\MT6.dll`. A mismatch raises `WinError 193`. |
| Packages | `pywin32`, `lxml`. Optional: `pymupdf` **and** `Pillow` (render check), `python-docx`. |

Nothing is hard-coded: the install directory, DLL and preference paths are
resolved from the registry at run time. The same folder works on another
machine as long as the four rows above hold.

**First step on any new machine — never skip it:**

```bash
python scripts/mt_env.py
```

It prints the resolved MathType directory, the matching `MT6.dll`, the Word
version, available preference files, Python dependency status (including the
optional `pymupdf` and `Pillow`) and a live `MTAPIConnect` smoke test, then exits
`0` only when the machine is ready. If it reports problems, fix those before
converting; every later failure is cheaper to diagnose here. Add `--json` for
machine-readable output.

If `pywin32` or `lxml` is missing:

```bash
python -m pip install pywin32 lxml
python -m pip install pymupdf Pillow   # only for the render check
```

A new machine is proven with the bundled fixture before touching a real
manuscript — about two minutes:

```bash
python scripts/make_fixture.py -o fixture.docx -f
python scripts/convert_docx.py fixture.docx -o fixture-out.docx --size 10.5
python scripts/verify_docx.py fixture.docx fixture-out.docx --expect 6
```

## Quickstart

```bash
# 1. Environment gate
python scripts/mt_env.py

# 2. What would be converted? (reads the package, no Word, no COM)
python scripts/convert_docx.py manuscript.docx -o manuscript-MathType.docx --dry-run

# 3. Convert. 54 equations take roughly 10-15 minutes.
python scripts/convert_docx.py manuscript.docx -o manuscript-MathType.docx \
        --size 10.5 --report conversion.json

# 4. Prove the result is what was asked for
python scripts/verify_docx.py manuscript.docx manuscript-MathType.docx --expect 54

# 5. Optional: export a PDF and render page/equation contact sheets
python scripts/render_check.py manuscript-MathType.docx --outdir qa
```

`--size` accepts `10.5` or `"10.5 pt"`. Omit it to keep MathType's own setting.
`--align center-right` (default) centres equations with right-aligned numbers;
`--align none` leaves paragraph layout untouched.

`--overrides fixes.json` replaces selected equations by label without touching
the source:

```json
{ "34c": "\\begin{array}{l} ... \\end{array}", "29c": "..." }
```

Paths may be relative: every script resolves them against the caller's working
directory before handing them to Word, which would otherwise resolve them against
its own. The converter refuses to run when `-o` resolves to the input file.

## Recognised placeholders

One placeholder per paragraph:

| Source | Becomes |
|---|---|
| `\[a=b\tag{7}\]` | centred MathType object, number `(7)` right-aligned |
| `\[a=b\tag{2a}\]` | number `(2a)`; sub-lettering is plain text and survives |
| `\[a=b\]` | centred MathType object, no number |
| `$a=b$` | inline MathType object inside the running text |

The number inside `\tag{...}` is **never regenerated**. A `SEQ` field, a
bookmark and a literal `2a` that already live there are kept verbatim, so every
`REF` still resolves to the same anchor.

## The pipeline, and the five facts that make it work

```text
AddOLEObject(ClassType="Equation.DSMT4")
  → OLEFormat.DoVerb(2)                      MathType takes the object over
  → repr(obj._oleobj_) → IDispatch address
  → MTSetEqnFromLangStr(ptr, 1, latex, len)  write the TeX
  → MTCloseOleObject(1, ptr)                 commit
```

1. **`DoVerb(2)` is mandatory.** Without activating the object for edit, the OLE
   stub is uninitialised and the SDK has nothing to write into.
2. **The SDK wants a raw IDispatch pointer, and pywin32 does not expose one.**
   It is recovered from `repr(obj._oleobj_)`, which always renders as
   `<PyIDispatch at 0x... with obj at 0x...>`; the *second* address is the
   pointer. `int()` on a `PyIDispatch` does not work.
3. **`MTAPIConnect(0, 30)` / `MTAPIDisconnect()` bracket the whole run.**
4. **`Range.Text` hides field-code characters.** A paragraph whose `\tag{...}`
   contains a `SEQ` field reports far fewer characters than it occupies, so
   offsets taken from `Range.Text` drift by the field length. All positions must
   come from Word's `Find`, which returns true story offsets.
5. **Edit last paragraph first.** Each replacement shifts only the text to its
   right, so already-recorded earlier offsets stay valid.

Equation size is controlled by
`HKEY_CURRENT_USER\SOFTWARE\Design Science\DSMT7\Sizes\Full`. The SDK calls
`MTXFormSetPrefs` and `MTGetPrefsFromFile` return success but **do not change**
the geometry of OLE-created equations — that was measured, not assumed. The
skill writes the registry value and always restores it.

## Scripts

| File | Role |
|---|---|
| `scripts/mt_env.py` | Discover MathType/Word/Python and smoke-test the SDK. Run first. |
| `scripts/mt_sdk.py` | `MT6.dll` wrapper: connect, `set_latex`, `get_text`, `close`. |
| `scripts/mt_prefs.py` | Equation size via the MathType registry block, restored after use. |
| `scripts/word_session.py` | Word session that survives RPC crashes and late-binding failures. |
| `scripts/convert_docx.py` | The conversion. `--dry-run` to inspect, `--report` for JSON. |
| `scripts/verify_docx.py` | Structural proof: ProgID, CFB, `Equation Native`, rels, ShapeID, bookmarks, fields. |
| `scripts/render_check.py` | Export PDF, render page and per-equation contact sheets. |
| `scripts/make_fixture.py` | Build a 6-equation test docx with real `SEQ` fields — a smoke test for a new machine. |

Each script is standalone and imports only from this folder. `--help` documents
every flag. Exit codes: `0` success, `1` environment/usage problem, `2`
conversion failure.

## Verification is not optional

`verify_docx.py` checks, and fails loudly on:

- every OLE object has `ProgID="Equation.DSMT4"` and nothing else;
- every `word/embeddings/*.bin` is a real CFB whose directory contains
  `Equation Native` — this is what separates a MathType object from an empty stub;
- every object's `r:id` resolves in `document.xml.rels` and its `ShapeID` matches
  a `v:shape`;
- no `\[`, `\tag{` or `\]` survives as literal text;
- figures (by SHA-256), tables, bookmarks and field counts are preserved.

One normalisation matters: Word rewrites a complex field (`fldChar` +
`instrText`) into a simple field (`w:fldSimple`) when a document round-trips
through automation. That loses nothing, but a checker that only counts
`fldChar` reports phantom "fields lost". Both forms are counted.

Then open the result in Word, press `Ctrl+A` `F9` to refresh fields, and confirm
no `Error! Reference source not found.` appears. For a 54-equation manuscript
expect roughly 10-15 minutes of conversion time.

## Rules that prevent silent damage

- **Never `Dispatch("Word.Application")` during a live conversion.** It attaches
  to the running instance, and the paired `Quit()` closes *your* document. Use
  `DispatchEx` and read the Word version from the registry.
- **Never overwrite the source.** The converter writes `<name>-MathType.docx`
  and refuses when `-o` resolves to the input.
- **Never hand-splice the package XML.** Word writes the OLE parts, rels, content
  types and WMF previews consistently; a hand-built package opens but the objects
  fail on double-click.
- **Never trust `MTXFormSetPrefs` for sizing.** Use the registry, and let the
  skill restore the previous value.
- **Do not mix numbering systems.** Keep the manuscript's own `SEQ`/`REF`
  numbering; do not switch on MathType's separate auto-numbering.

## Further reading

- `references/environment.md` — full environment matrix, install layout, how
  discovery works, per-harness skill installation.
- `references/pipeline.md` — why each pipeline step exists, offsets, layout,
  sizing, resumability.
- `references/latex-support.md` — the 36 LaTeX constructs measured to round-trip
  through MathType, and the ones to avoid.
- `references/troubleshooting.md` — error message → cause → fix.
