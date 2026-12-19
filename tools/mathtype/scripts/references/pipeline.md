# The pipeline

Why each step exists. Every claim marked *measured* was verified experimentally on
MathType 7.8.2 / Word 16 during development; the rest are the design rules that
follow from those measurements.

## The five steps

```text
1. AddOLEObject(ClassType="Equation.DSMT4")
2. OLEFormat.DoVerb(2)
3. repr(obj._oleobj_) → "with obj at 0x..." → IDispatch pointer
4. MTSetEqnFromLangStr(ptr, 1, latex, len(latex))
5. MTCloseOleObject(1, ptr)
```

### 1. Create the OLE object through Word, never by hand

`InlineShapes.AddOLEObject` makes Word write the whole apparatus: the
`word/embeddings/oleObjectN.bin` CFB, the WMF preview under `word/media/`, the
relationship, the content-type default, and the `w:object`/`v:shape`/`o:OLEObject`
triple inside `document.xml`. Hand-building that package produces a file that
opens but whose objects fail on double-click, because the preview and the CFB
metadata must agree.

### 2. `DoVerb(2)` — activate for edit

`DoVerb(2)` (`ovOpen`) hands the object to the MathType OLE server. Until then the
embedded stub has no equation in it and the SDK has nothing to write into. *This
step is not optional and cannot be replaced by writing to the object's properties.*

### 3. The SDK wants a raw `IDispatch` pointer

`MTSetEqnFromLangStr` takes `void *` — the address of the object's `IDispatch`
interface. pywin32 does not expose it: `int(obj._oleobj_)` raises `TypeError`, and
there is no documented property.

What works: `repr(obj._oleobj_)` renders as

```text
<PyIDispatch at 0x000001CC59076D00 with obj at 0x000001CC590AA098>
```

The **second** address is the pointer MathType needs (the first is the Python
wrapper). This is a representation detail, so `mt_sdk.dispatch_pointer` parses it
and raises a clear `MathTypeError` if the shape ever changes.

### 4. Write the TeX

Language id `1` is LaTeX. Id `2` reads back structured MathML, which is useful for
QA: if the MathML still contains a raw backslash, some LaTeX command failed to
translate. Wrap the body as `\[ ... \]` so MathType treats it as a display
equation.

### 5. `MTCloseOleObject(1, ptr)` — commit and release

Skipping this leaves the object open and MathType may keep a hidden window alive.
It is the most common cause of a "Word is busy" hang on the *next* object.

## Two facts about Word that decide the whole design

### `Range.Text` hides field-code characters

A paragraph holding `\[ ... \tag{1} \]` where the `1` is a `SEQ` field reports

```text
Range.Text length : 36 characters
story length      : 58 characters      (Range.End - Range.Start)
```

The 22 hidden characters are the field delimiters and the instruction text. Any
character offset computed from `Range.Text` therefore lands **22 characters early**
for everything after the field — which silently corrupts the number, the closing
delimiter, and any bookmark in between.

**Rule: every position comes from Word's `Find`.** `Find` returns true story
offsets. `convert_docx.py` locates `\[`, `\tag{`, `\]` (or `$`) with `Find` and
slices between those positions.

### Edits shift only the text to their right

Replacing one placeholder changes the length of the paragraph, moving everything
after it. Editing **last paragraph first** means every position recorded earlier
is still valid, so the offsets collected in one pass can be used in one pass.

Inside a paragraph the same logic applies right-to-left: replace the tail `}\]`
with `)` first, then insert `\t(` before the label, then delete the head and insert
the object.

## Numbering is preserved, not regenerated

The `\tag{...}` block is treated as an opaque payload:

- `\[` + body + `\tag{` **+ [bookmark][SEQ field][literal "2a"] +** `}\]`

Only the delimiters around that payload are replaced. The payload keeps its
bookmark (so every `REF _Ref_eq2a` still resolves), its `SEQ` field (so Word's
numbering sequence is unbroken) and its literal sub-letter.

Consequence: **do not** switch on MathType's own equation numbering. Two numbering
systems in one document produce duplicated or diverging numbers on the next field
update.

One normalisation to expect: after a round trip through automation, Word rewrites
a complex field (`fldChar begin/separate/end` + `instrText`) into a simple field
(`w:fldSimple`). Nothing is lost — the instruction text is identical — but a
checker that counts only `fldChar` reports phantom losses. `verify_docx.py` counts
both forms.

## Equation size

*Measured:* `MTXFormSetPrefs(1, prefs)` and `MTGetPrefsFromFile(...)` return `0`
(success) but the created object's geometry never changes — 76.00×33.00 pt before
and after applying a 10.5 pt and even a 7.5 pt preference file. Writing a `.eqp`
file has no effect either; it is never read by the OLE path.

*Measured:* the value that actually controls it is the per-user registry block the
MathType UI writes when the user picks Preferences → Equation Preferences → Save
to File / Use for New Equations:

```text
HKEY_CURRENT_USER\SOFTWARE\Design Science\DSMT7\Sizes\Full
```

Changing `Full` from `12 pt` to `10.5 pt` moved the same equation from
76.00×33.00 pt to 68.00×30.00 pt; `7 pt` gave 46.00×21.00 pt. The change takes
effect for the next object in the same SDK session.

`mt_prefs.equation_size()` is a context manager: it reads the previous value,
writes the requested one, yields, and **restores the original in a `finally`**. A
conversion never leaves the user's MathType defaults altered. `--size` accepts
`10.5` or `"10.5 pt"`; omit it to keep MathType's own setting.

## Layout

Display equations get two tab stops measured from the live page geometry:

```text
centre tab at (PageWidth - LeftMargin - RightMargin) / 2
right  tab at (PageWidth - LeftMargin - RightMargin)
```

The paragraph becomes `<tab> <object> <tab> ( <SEQ field> )`, left-aligned with
zero indents. `--align none` skips this entirely for documents whose layout is
already correct.

## Resumability

Word automation crashes. `RPC server unavailable (0x800706BA)`,
`object disconnected (0x80010108)`, `call rejected (0x80010001)`, and pywin32's
late-binding collapse (`<unknown>.SetRange`) all happen on long runs.

`word_session.WordSession` handles them:

1. **Early binding first.** `gencache.EnsureDispatch("Word.Application")` builds a
   typed wrapper from Word's type library and keeps the vtable stable. The
   `<unknown>.<member>` failures come from late-bound dispatch after thousands of
   calls; early binding avoids them. Late binding remains as a fallback when the
   gen_py cache is not writable.
2. **Restart and resume.** On a transient error the session closes the document,
   kills leftover `WINWORD.EXE`/`MathType.exe`, starts a fresh Word and reopens
   the **working copy**. Conversion is a fixpoint: `collect_placeholders` only
   finds paragraphs still containing `\[` or `$`, so already-converted equations
   are simply skipped. Resuming is safe by construction, not by bookkeeping.
3. **Work on a copy.** The source is opened, saved as `<dest>.partial.docx`, and
   all edits happen there. A crash cannot damage the input, and the destination is
   written only on success.

`--report` writes the JSON report; the same content is rewritten as a checkpoint
after every equation, so a killed run still leaves a record of what completed.

## Performance

About 10–15 seconds per equation on a typical machine — MathType starts a server
process, renders the object, and Word updates the layout for each one. A
54-equation manuscript therefore takes roughly 10–15 minutes. Plan for it; do not
kill the run because it looks stalled. Progress is printed per equation unless
`--quiet` is passed.
