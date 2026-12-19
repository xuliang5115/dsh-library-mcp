# Environment

Everything the pipeline needs, how it is discovered, and how to install the skill
into each harness. No path in this skill is hard-coded, so the same folder works
on another machine.

## What must be present

| Component | Requirement | Why |
|---|---|---|
| OS | Windows 10/11 | The pipeline is COM + OLE. There is no macOS or Linux path. |
| MathType | MathType 7 desktop, **full install** | Only the full product ships `System\<arch>\MT6.dll`, the SDK the pipeline drives. The "fonts only" package is not enough. |
| Microsoft Word | Desktop Word 2016/2019/2021/365 | The document is edited through `Word.Application`. Word Viewer, LibreOffice or WPS cannot do this. |
| Python | 3.9+, matching bitness of `MT6.dll` | A 64-bit Python must load `System\64\MT6.dll`; loading the 32-bit one raises `OSError: [WinError 193]`. |
| `pywin32` | required | COM automation of Word. |
| `lxml` | required | Reads `word/document.xml` for the dry-run scan and the verifier. |
| `pymupdf` | optional | Only for `render_check.py`. |
| `python-docx` | optional | Not used by the pipeline; handy for ad-hoc inspection. |

Install the Python side:

```bash
python -m pip install pywin32 lxml
python -m pip install pymupdf          # optional, for the render check
```

## How discovery works

`scripts/mt_env.py` resolves everything at run time. It never guesses from a
hard-coded install path first.

**MathType directory**, in order of preference:

1. `HKEY_CLASSES_ROOT\Equation.DSMT4\CLSID` → `CLSID\{...}\LocalServer32` gives the
   `MathType.exe` the ProgID actually launches. This is the authoritative answer
   and it works for non-default installs, e.g. `D:\Program Files (x86)\mathtype`.
2. The uninstall entry whose `DisplayName` contains "MathType"
   (`InstallLocation` / `UninstallString`).
3. `HKCU`/`HKLM\SOFTWARE\[WOW6432Node\]Design Science\DSMT*` values
   (`InstallDir`, `InstallPath`, `Path`, `AppPath`).
4. A short list of conventional folders (`C:\Program Files (x86)\MathType`, …).

**SDK DLL**: `System\64\MT6.dll` for 64-bit Python, `System\32\MT6.dll` otherwise.
If only the other architecture exists, the report says so and marks the machine
not ready rather than failing later with `WinError 193`.

**Word version**: read from
`HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\WINWORD.EXE` plus the
file's version resource. **This deliberately does not use COM.** `Dispatch("Word.
Application")` attaches to the Word instance already running and the paired
`Quit()` would close the user's open document — including a conversion in flight.
There is an explicit `probe_com=True` switch for interactive diagnostics only.

**Preferences**: every `*.eqp` under `Preferences\`, with the `Full=` size parsed
out. They are reported for information; they do not control OLE equation size
(see `pipeline.md`).

## Reading the report

```bash
python scripts/mt_env.py
```

```text
Python      : 3.13.7 (64-bit) E:\Python\python.exe
MathType    : D:\Program Files (x86)\mathtype  [registry Equation.DSMT4 -> ...\MathType.exe]
SDK DLL     : D:\Program Files (x86)\mathtype\System\64\MT6.dll  [System\64]
ProgID      : Equation.DSMT4 registered = True
Word        : 16.14334
Preferences : Calibri+Symbol 11, ..., Times+Symbol 12, ...
Deps        : {'pywin32': True, 'lxml': True, 'python-docx': True, 'pymupdf': True}
SDK test    : {'ok': True, 'MTAPIConnect': 0}

READY
```

Exit code `0` means ready. Non-zero prints a `PROBLEMS` block; fix those first.
`--json` emits the same information for scripting.

## Typical install layout

```text
<MathType dir>\
├── MathType.exe                  ← the OLE server for Equation.DSMT4
├── Preferences\*.eqp             ← equation preference files (fonts, sizes)
├── System\
│   ├── 32\MT6.dll                ← 32-bit SDK
│   ├── 64\MT6.dll                ← 64-bit SDK  (this pipeline loads one of these)
│   └── rt\                       ← runtime support
└── Office Support\               ← Word add-in pieces
```

`MT6.dll` exports exactly the entry points this skill uses:
`MTAPIConnect`, `MTAPIDisconnect`, `MTSetEqnFromLangStr`, `MTGetLangStrFromEqn`,
`MTCloseOleObject`, `MTXFormEqn`, `MTGetPrefsFromFile`, `MTXFormSetPrefs`.

## Moving to another machine

1. Copy this whole folder. Nothing outside it is needed.
2. Confirm the four hard requirements at the top of the table.
3. `python scripts/mt_env.py` → must print `READY`.
4. `python scripts/make_fixture.py -o fixture.docx -f`
5. `python scripts/convert_docx.py fixture.docx -o fixture-out.docx --size 10.5`
6. `python scripts/verify_docx.py fixture.docx fixture-out.docx --expect 6`

Steps 4–6 take about two minutes and prove the whole chain (Word OLE → MathType
SDK → package structure). Only then run a real manuscript.

## Installing the skill per harness

The skill is a plain folder with `SKILL.md` at its root. Copy or link it into the
directory each harness scans:

| Harness | User-level root | Project-level root |
|---|---|---|
| Claude Code | `~/.claude/skills/` | `<repo>/.claude/skills/` |
| Codex | `~/.agents/skills/` | `<repo>/.agents/skills/` |
| DeepSeek Harness | `<dshHome>/skills/` (usually `~/.dsh/skills/`) | `<project>/.dsh/skills/` and `<project>/.agents/skills/` |

DSH scans roots in rank order: `<project>/.dsh/skills` (100),
`<project>/.agents/skills` (200), custom dirs (300), `<dshHome>/skills` (400),
`<agentsHome>/skills` (500). The project root is the nearest ancestor containing
`.git`, falling back to the current directory.

On Windows, a directory junction avoids keeping three copies in sync:

```powershell
New-Item -ItemType Junction -Path "$env:USERPROFILE\.agents\skills\mathtype" `
         -Target "E:\path\to\mathtype-skill"
```

Use `Copy-Item -Recurse` instead if the target must survive the source moving.

Frontmatter is limited to what every harness keeps: `name`, `description`,
`allowed-tools`, `tags`, `metadata`. Anything else is dropped by some loaders,
so it is not used here.
