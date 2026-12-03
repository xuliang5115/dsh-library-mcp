# Instructions for an agent working in this repository

This repo is an MCP server plus the scripts that build and maintain a local PDF library. If a user hands
you this checkout and says "install it", follow this file. It is written to be executed, not summarized.

## What you are installing

A stdio MCP server (`tools/knowledge_mcp.py`) exposing six tools — `list_documents`, `search`, `page`,
`brief`, `verify`, `ingest` — over a SQLite index that you build from the user's PDFs. Nothing leaves the
machine. Model inference is optional.

Full detail: [INSTALL.md](INSTALL.md). Layout and parsing pipeline: [docs/pipeline.md](docs/pipeline.md).
Architecture: [docs/architecture.html](docs/architecture.html) (offline single file; stills in docs/architecture-preview-*.png).

## Do this, in order

1. **Find the two folders.** Ask only if it is genuinely ambiguous: the *checkout* (this directory) and the
   *library root* (where the user's PDFs and the index should live). Never put the library inside the
   checkout if the user keeps the checkout in git.
2. **Pick the interpreter.** `uv --version` → use `uv run`. Else `python --version` ≥ 3.10 → use
   `python -X utf8 -B`. Both are fine; do not install a virtualenv unless the user asks.
3. **Write `library.env`** beside `tools/` (copy `tools/library.env.example`). Set at least
   `LIBRARY_ROOT` and `LIBRARY_DB`. Add `LIBRARY_SOURCE` if the user has a folder of PDFs outside the
   library.
4. **Build the index.** `… tools/knowledge.py rebuild`, then `… tools/knowledge.py doctor`.
   Stop and report if `database_exists` is false — that is a configuration error, not a bug.
5. **Add documents** if the user pointed at PDFs: `… tools/ingest.py <paths> --dry-run`, show the plan,
   then run it without `--dry-run`. Parsing happens in the background; do not wait for books (about 40
   minutes each). Tell the user they can keep working.
6. **Semantic layer, only if asked or if a GPU is available.** `tools/fetch_models.py` (~4.4 GB from
   ModelScope), then `tools/ml_service.py`, then `knowledge.py embed`. Afterwards `doctor` must say
   `search_mode: hybrid`; if it still says `bm25`, say so plainly instead of claiming success.
7. **Wire the client.** DeepSeek Harness: `pwsh -File tools/install-library-mcp.ps1` and install the
   rendered bundle. Any other MCP client: paste the `mcpServers` block from [INSTALL.md](INSTALL.md#6--connect-a-client).
   No prerequisite plugin is required — the MCP client is built into DeepSeek Harness and any other client
   speaks stdio directly. Offer `dsh-mcp-tools` (marketplace, id `dsh-mcp-tools`) only if the user wants a
   settings-page manager with per-tool toggles and a pre-save connection test.
8. **Verify, then report.** Call `list_documents` through the client and require `coverage` in the answer.
   Call `verify` on one sentence you know exists. Report the numbers you actually saw.

## Rules

- **Never commit `library.env`, `store/`, `library/`, `catalog/` or models.** They are data and secrets.
  The repository's `.gitignore` already excludes them.
- **Do not invent page numbers.** Every claim about a document goes through `brief` or `page`, and a quote
  goes through `verify`; only `exact` may be quoted.
- **Report failures as failures.** If the model service is down, `search` degrades to BM25 — say that,
  and say which mode answered. If a step was skipped, list it.
- **Idempotence.** `rebuild`, `embed`, `install-library-mcp` and `ingest` are safe to rerun. Do not delete
  `store/` to "start clean"; ask first.
- **Machines differ.** Paths are per-machine by design (`LIBRARY_ROOT`, `LIBRARY_DB`, `LIBRARY_SOURCE`,
  `LIBRARY_ML_URLS`, `LIBRARY_MODELS_DIR`). Do not hardcode the maintainer's paths from the examples.

## Where the pieces are

| Path | Role |
|---|---|
| `tools/knowledge.py` | index, search, `brief`, `verify`, `doctor`, `rebuild`, `embed` |
| `tools/knowledge_mcp.py` | stdio MCP server, six tools |
| `tools/semantic.py` | vectors in SQLite, fusion, optional rerank |
| `tools/ml_service.py` | FastAPI: bge-m3 embeddings + cross-encoder rerank |
| `tools/ingest.py` | queue PDFs, deduplicate by SHA-256 |
| `tools/gb10_queue.py`, `tools/gb10_worker.py` | optional parsing pipeline over SSH |
| `tools/bookindex.py` | per-book `INDEX.md`, page-offset detection |
| `tools/textrepair.py` | reviewable fixes for font-encoding damage |
| `tools/install-library-mcp.ps1` / `.sh` | render this machine's MCP config from the template |
