# Troubleshooting

Error → cause → fix. Each entry was observed during development; none is
speculative.

## Environment

### `OSError: [WinError 193] %1 is not a valid Win32 application`

**Cause** — bitness mismatch: 32-bit Python loading `System\64\MT6.dll`, or the
reverse.

**Fix** — use a Python whose bitness matches the DLL:

```bash
python -c "import struct; print(struct.calcsize('P') * 8)"   # 64 or 32
```

`mt_env.py` already reports the mismatch; it prefers the DLL matching Python and
warns when only the other exists.

### `MTAPIConnect returned -9` / connection refused

**Cause** — MathType cannot start. Usually a licence dialog, a first-run wizard, or
a crashed previous instance.

**Fix** — launch `MathType.exe` by hand once, dismiss any dialog, close it, then
rerun. If `MathType.exe` is running in a broken state:

```powershell
Get-Process MathType, WINWORD -ErrorAction SilentlyContinue | Stop-Process -Force
```

### `Equation.DSMT4 is not registered`

**Cause** — MathType was installed without registering its OLE server, or a
portable/copied install was used.

**Fix** — run the MathType installer and choose Repair. Verify:

```powershell
(Get-ItemProperty 'Registry::HKEY_CLASSES_ROOT\Equation.DSMT4\CLSID').'(default)'
```

A CLSID (e.g. `{0002CE03-...}`) means it is registered.

### `No module named win32com` / `No module named lxml`

```bash
python -m pip install pywin32 lxml
```

If `pywin32` installs but `import win32com` still fails, run
`python -m pywin32_postinstall -install` once (elevated).

## During conversion

### `pywintypes.com_error: (-2147023174, 'RPC server unavailable')`

**Cause** — Word exited mid-run: crash, a modal dialog, or an Office update
swapping binaries.

**Fix** — nothing, if it happened once: `WordSession` restarts Word and resumes
from the working copy automatically. If it repeats, the run is hitting a specific
equation; convert with `--overrides` to bypass it, or split the document. Check
`report["word_restarts"]` to see how often it happened.

### `pywintypes.com_error: <unknown>.SetRange` / `<unknown>.ClearFormatting`

**Cause** — pywin32 bound a stale vtable after thousands of late-bound calls.

**Fix** — `WordSession` prefers `gencache.EnsureDispatch` (early binding), which
prevents it; if it still occurs, it is treated as transient and retried. If the
generated cache is corrupt, delete it:

```powershell
Remove-Item "$env:LOCALAPPDATA\Temp\gen_py" -Recurse -Force
```

### `pywintypes.com_error: (-2147417848, 'object disconnected from its clients')`

**Cause** — the `Word.Application` proxy outlived the Word instance, or something
called `Quit()` on the shared instance.

**Fix** — never call `Dispatch("Word.Application")` during a conversion; it
attaches to the running instance and the paired `Quit()` closes your document.
`mt_env.office_info()` reads the Word version from the registry for this reason.
`WordSession` uses `DispatchEx` and restarts on this error.

### `Word created 'Equation.3' instead of Equation.DSMT4`

**Cause** — the `Equation.DSMT4` ProgID is missing or hijacked; Word fell back to
an older equation server.

**Fix** — repair the MathType install. Check which ProgIDs exist:

```powershell
Get-ChildItem Registry::HKEY_CLASSES_ROOT | Where-Object PSChildName -like 'Equation*' |
    Select-Object -Expand PSChildName
```

### Conversion is slow / looks stalled

**Cause** — it is not stalled. MathType starts a server process and Word relayouts
for every object: 10–15 s per equation, so 54 equations ≈ 10–15 minutes.

**Fix** — wait. Progress prints one line per equation unless `--quiet` is set.
`--report` plus the checkpoint file show what completed if you must interrupt.

### `No LaTeX placeholders found`

**Cause** — the document has no `\[ ... \]` or `$ ... $` paragraphs, or the
delimiters are Word field-escaped.

**Fix** — `--dry-run` prints what the scanner sees. If it reports 0 while you can
see LaTeX in Word, the delimiters are probably split across runs; select the
paragraph in Word and confirm the literal characters are `\[` (backslash +
bracket), not a Word equation field.

### `Not found: <path>` from Word despite the file existing

**Cause** — Word resolves relative paths against its own working directory
(`C:\Windows\system32` when started by a service), not the caller's.

**Fix** — already handled: every script calls `Path.resolve()` before handing a
path to COM. If you write your own driver, do the same.

## After conversion

### Equations appear as empty boxes or red X

**Cause** — the object was created but `MTSetEqnFromLangStr` never ran, or
`MTCloseOleObject` was skipped, leaving an uninitialised stub.

**Fix** — run `verify_docx.py`. If `all_embeds_have_equation_native` fails, the
objects are stubs: check that `DoVerb(2)` precedes the SDK call and that
`MTCloseOleObject(1, ptr)` runs in a `finally`.

### `Error! Reference source not found.` after `Ctrl+A` `F9`

**Cause** — a `REF` points at a bookmark that no longer exists, or the bookmark
was inside the replaced text.

**Fix** — `verify_docx.py` checks `bookmarks_preserved` and reports `fields_lost`.
The converter keeps bookmarks by construction (it only replaces the delimiters
and the LaTeX body); a failure here means a custom `--overrides` body contained
the bookmark. Restore the source and convert again.

### Numbers show as `(1}` or `(2a}`

**Cause** — the `}` closing `\tag{` was treated as part of the number instead of
as tag syntax. Fixed in the current converter: the tail span starts at the label
end, so `}` is deleted together with `\]`.

**Fix** — update to the current `convert_docx.py`; no configuration needed.

### Numbers are `(1)` but cross-references show the wrong equation

**Cause** — two numbering systems: the document's own `SEQ`/`REF` plus MathType's
auto-numbering.

**Fix** — use only the manuscript's `SEQ`/`REF` numbering. Do not enable
MathType's "insert equation number" feature on these objects.

### Fonts look different from the body text

**Cause** — MathType's own style defaults, not Word's.

**Fix** — pass `--size` to match the body font size. For font family, change
MathType's equation preferences in its UI (they are per-user and apply to newly
created objects); the skill deliberately does not rewrite the user's font
defaults beyond the size it restores afterwards.

### `PyMuPDF is required`

```bash
python -m pip install pymupdf
```

Or pass an existing PDF to `render_check.py --pdf`.

## When all else fails

Collect these three things before investigating further:

```bash
python scripts/mt_env.py --json > env.json
python scripts/convert_docx.py src.docx -o out.docx --dry-run > dryrun.txt
python scripts/verify_docx.py src.docx out.docx --json verify.json
```

They separate *environment* problems from *placeholder* problems from *package*
problems, which is where every failure so far has lived.
