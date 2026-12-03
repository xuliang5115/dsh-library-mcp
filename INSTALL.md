# Install

Written so an agent can follow it without guessing. Every step has a check; if a check fails, stop at the
troubleshooting table instead of inventing a workaround.

![install flow](docs/install-flow.png)

You end up with: a `library root` folder holding your PDFs plus one SQLite index, an MCP server that
answers six tools over stdio, and a client (DeepSeek Harness or any MCP client) that can call it.

## 0 · Requirements

| Need | Why | Check |
|---|---|---|
| Python 3.10+ **or** [uv](https://docs.astral.sh/uv/) | runs the tools; `uv` also fetches the interpreter | `python --version` / `uv --version` |
| A folder for the library | PDFs, parsed text, the index | — |
| *(optional)* a GPU box for parsing | MinerU turns PDFs into page blocks | only if you ingest PDFs |
| *(optional)* 4.4 GB VRAM or CPU | bge-m3 + reranker for semantic search | only for `--mode vector` |
| *(optional)* DeepSeek Harness | one-click bundle, or use any MCP client | — |

Everything else is the standard library. `numpy` is needed for vectors, `pymupdf` for page geometry; both
are declared inline in `knowledge.py` (PEP 723), so `uv run` installs them on demand.

## 1 · Get the code

```bash
ssh -T git@github.com          # expected: Hi <user>! You've successfully authenticated
git clone git@github.com:xuliang5115/dsh-library-mcp.git
cd dsh-library-mcp
```

If the first line answers `Permission denied (publickey)`, the key is not registered for that account —
add the **public** half under GitHub → Settings → SSH keys → **Authentication key** (not Signing key).
An encrypted private key needs an agent to sign; a passphrase-less ed25519 key is simpler for a build box.

Copying a folder works the same. Keep the checkout and the library **separate**: the checkout is code, the
library is data, and only the library needs backing up.

## 2 · Configure once

Create `library.env` beside `tools/` (it is git-ignored):

```ini
LIBRARY_ROOT=/path/to/library
LIBRARY_DB=/path/to/library/catalog/knowledge.sqlite3
LIBRARY_SOURCE=/path/to/pdfs            # scanned for "not yet in the library"
LIBRARY_ML_URLS=http://127.0.0.1:8077   # optional, comma separated
```

Environment variables win over this file; `$LIBRARY_CONFIG` may point at another file. Paths are optional —
the defaults are the repository itself. `tools/library.env.example` lists every key.

```powershell
# Windows equivalent
Copy-Item tools\library.env.example library.env
notepad library.env
```

## 3 · Build the index

```bash
uv run tools/knowledge.py rebuild
uv run tools/knowledge.py doctor
```

Expected from `doctor`: `database_exists: true`, `coverage.documents` equal to the number of documents you
have, `search_mode: bm25` until the model service is up. With plain Python:
`python -X utf8 -B tools/knowledge.py rebuild`.

## 4 · Add documents

```bash
uv run tools/ingest.py ~/papers --dry-run     # what would happen
uv run tools/ingest.py ~/papers               # hash, copy to inbox/, queue
```

`ingest` skips anything already parsed or already registered (by SHA-256). Parsing itself is the optional
pipeline in [docs/pipeline.md](docs/pipeline.md): a worker on a GPU box turns `inbox/*.pdf` into
`store/<ab>/<cd>/<sha256>/` with `markdown.md`, `structured_content.json` and `images/`. Without that
pipeline you can put hand-written `store/<ab>/<cd>/<sha>/structured_content.json` files in place and
`rebuild` will index them.

## 5 · Optional: semantic search

```bash
uv run tools/fetch_models.py     # bge-m3 + bge-reranker-v2-m3 from ModelScope, ~4.4 GB
uv run tools/ml_service.py       # FastAPI on :8077, fp16
uv run tools/knowledge.py embed  # one vector per text block
uv run tools/knowledge.py doctor # search_mode should now say hybrid
```

On a machine without `torch`, run the service on another box and point `LIBRARY_ML_URLS` at it. When it is
unreachable the client silently falls back to BM25 and reports `mode: "bm25"`.

## 6 · Connect a client

**Prerequisite plugins.** Nothing is strictly required. With DeepSeek Harness the MCP client is built in;
the only optional add-on is `dsh-mcp-tools` (a settings-page manager: toggles servers and tools, tests a
connection before saving). Install it from the plugin marketplace in the app, or
`dshm_install id=dsh-mcp-tools`. With any other client there is nothing to install: it speaks plain stdio.

**Any MCP client (stdio).** Six tools, no HTTP server:

```json
{
  "mcpServers": {
    "library": {
      "type": "stdio",
      "command": "uv",
      "args": ["run", "--quiet", "--directory", "/path/to/checkout", "tools/knowledge_mcp.py"],
      "env": { "LIBRARY_ROOT": "/path/to/library" }
    }
  }
}
```

**DeepSeek Harness.** Render this machine's config, then install the bundle:

```powershell
pwsh -File tools/install-library-mcp.ps1
# plugin_manager action=install_bundle target="file:<checkout>/dsh/library-mcp"
```

**DeepSeek Harness with `dsh-mcp-tools`.** Settings → MCP → Add server → transport `stdio`:
command `uv`, arguments `run --quiet --directory <checkout> tools/knowledge_mcp.py`, working directory
empty, or press *Test connection* before saving — it should report six tools.

## 7 · Verify

| Check | Expected |
|---|---|
| `doctor` | `database_exists true`, coverage numbers, mode |
| MCP `list_documents` | every document plus `coverage.pdfs_on_disk` |
| MCP `search "some topic"` | `mode` plus page blocks with `pdf_page` |
| MCP `verify` on a sentence you know | `exact` with the right page |
| MCP `page` on that page | text and LaTeX from the page |

A citation is only trustworthy when `verify` says `exact`. `partial` and `moved` tell you the quote or the
page was wrong; `missing` means the sentence is not in the library.

## 8 · Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `doctor` says `database_exists false` | `LIBRARY_ROOT`/`LIBRARY_DB` wrong | fix `library.env`, rerun `rebuild` |
| `mode: "bm25"` forever | no vectors, or service down | `embed`, or start `ml_service.py` |
| MCP client shows 0 tools | server exited on start | run the command by hand; check stderr |
| First `uv run` takes ~40 s | interpreter and wheels downloading | warm it up once, then connect |
| `verify` returns `partial` | quote differs from stored text | quote the sentence as printed, or use `search` |
| ingest says `already-parsed` but you want it again | SHA-256 match | remove that `store/<…>` folder, then ingest |
| Chinese text looks garbled in `page` | source PDF font encoding | `tools/textrepair.py report/apply` |

## 9 · Uninstall

Remove the client entry, then delete the checkout. The library folder is self-contained: deleting it
removes the index and the parsed text; your original PDFs are untouched.
