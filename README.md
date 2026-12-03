# dsh-library-mcp

An MCP server that makes an agent read a PDF library instead of guessing from abstracts.

Point it at a folder of papers, books and your own notes. It indexes them page by page, then gives the
agent six tools: find where a topic is discussed, pull an evidence pack, read the exact page, and
**verify that a quote really sits on the page it claims**. Every answer carries `document p<page>`, so a
number or a formula can be walked back to the original.

Data stays on your machine: one SQLite file, no server, no upload. The semantic layer is optional — when
it is absent the server falls back to keyword search (BM25) and says so.

**Installing it?** [INSTALL.md](INSTALL.md) is the step-by-step (written to be executed by a person or an
agent), and [AGENTS.md](AGENTS.md) is the same procedure addressed to a coding agent.

![architecture](docs/architecture.png)

## Say it in plain language

| You say | The tool that answers it | What actually runs |
|---|---|---|
| "what do I have on parabolic equations?" | `search` | BM25 over page blocks + bge-m3 vectors, fused by reciprocal rank, optional cross-encoder rerank |
| "which papers discuss range-dependent noise?" | `search` (no `document`) | same, across every document; each hit carries `document p<page>` |
| "give me the evidence for the starting-field problem" | `brief` | picks the 3 best sections and returns their text, equations and figure captions within a character budget |
| "what does page 500 actually say?" | `page` | reads that PDF page as ordered blocks: prose, LaTeX, captions with image paths |
| "is this sentence really on page 150?" | `verify` | longest-common-substring match against the stored blocks; answers `exact` / `partial` / `moved` / `missing` |
| "add these PDFs to my library" | `ingest` | hashes each file, skips what is already there, copies the rest into `inbox/` for the parser |
| "how much of my folder is indexed?" | `list_documents` | `coverage`: pages in the library versus PDFs still sitting in the source folder |
| "rebuild the index" / "is this machine set up?" | `doctor`, `rebuild` (CLI) | re-scans `store/` and `library/`, prints root, database, coverage, search mode, vector count |
| "make the boxes in this book readable" | `bookindex.py index` (CLI) | derives the printed-vs-PDF page offset from the table of contents and writes `INDEX.md` |
| "the scanned text has `Œ0; s` instead of `[0, s]`" | `textrepair.py report/apply` (CLI) | records each fix in `text-repairs.json`, applied at read time and reversible |

## Tools


## Why

Ask an agent "what does this paper say about the starting field" and it will quote the abstract. Ask for
a number and it will invent one that sounds right. The failure is not knowledge, it is *evidence*: there
is no cheap way to check a sentence against page 500.

This server makes checking cheap. `verify` returns `exact`, `partial`, `moved` (with the right page) or
`missing`, computed from the stored text, not from the model's memory.

## Tools

| Tool | Arguments | What it returns |
|---|---|---|
| `list_documents` | — | every document with pages, reading index, and coverage (pages in the library vs PDFs still unparsed) |
| `search` | `query`, `document?`, `limit?`, `mode?`, `rerank?` | page blocks: `document, pdf_page, block, kind, section, excerpt, asset` + scores |
| `page` | `document`, `pdf_page`, `from_block?`, `count?` | one page as ordered blocks: text, equation LaTeX, captions with image paths |
| `brief` | `document`, `topic`, `budget?` | the 3 most relevant sections with body text, equations and figure captions |
| `verify` | `document`, `pdf_page`, `quote` | `exact` / `partial` / `moved` / `missing`, score, and the matching text |
| `ingest` | `paths`, `dry_run?`, `limit?` | queues PDFs for parsing, skipping anything already in the library (by SHA-256) |

`document` is the first 8+ characters of the SHA-256 of the source PDF, e.g. `aae501c2`.
`mode` is `hybrid` (default), `bm25` or `vector`; `rerank` is a top-N for the cross-encoder (0 disables).

## Quick start

```bash
uv run tools/knowledge.py rebuild          # scan store/ and build catalog/knowledge.sqlite3
uv run tools/knowledge.py doctor           # root, database, coverage, search mode, vector count
uv run tools/knowledge.py list             # what is inside
```

`knowledge.py` carries its dependencies inline (PEP 723), so `uv run` needs no virtualenv. With a plain
Python 3.10+ the only hard requirement is the standard library; `numpy` is needed for vectors and
`pymupdf` for reading page geometry.

Put PDFs in `inbox/` (or call `ingest`), and the parsing pipeline fills `store/<sha2>/<sha2>/<sha>/`.

## MCP client setup

### Any client that speaks stdio

```json
{
  "mcpServers": {
    "library": {
      "type": "stdio",
      "command": "uv",
      "args": ["run", "--quiet", "--directory", "/path/to/library", "tools/knowledge_mcp.py"],
      "env": { "LIBRARY_ROOT": "/path/to/library" }
    }
  }
}
```

Without `uv`, use an interpreter directly:
`command: "python"`, `args: ["-X", "utf8", "-B", "/path/to/library/tools/knowledge_mcp.py"]`.
The first `uv run` downloads the interpreter and wheels once (about 40 s); afterwards startup is under a
second, so warm it up once before pointing a client with a short timeout at it.

### DeepSeek Harness

The repository ships a bundle in `dsh/library-mcp`:

```powershell
pwsh -File tools/install-library-mcp.ps1          # renders dsh/library-mcp/cordis.patch.yml for this machine
# then: plugin_manager action=install_bundle target="file:<repo>/dsh/library-mcp"
```

`cordis.patch.template.yml` holds placeholders only; the script fills in the interpreter, the entry point,
the root and the database. On Linux use `tools/install-library-mcp.sh`.

If you run the `dsh-mcp-tools` manager instead, add a `stdio` server with command `uv`, arguments
`run --quiet --directory <repo> tools/knowledge_mcp.py`, and press **Test connection** — it should report
six tools before you save.

## Optional: semantic search

`tools/ml_service.py` is a small FastAPI service (port 8077) that serves `BAAI/bge-m3` embeddings
(1024-d, CLS pooling) and `BAAI/bge-reranker-v2-m3` reranking. With it running, `search` fuses BM25 and
vector hits by reciprocal rank and can rerank the top N; without it everything still works, on BM25.

```bash
uv run tools/fetch_models.py       # downloads both models from ModelScope (~4.4 GB)
uv run tools/ml_service.py         # needs torch; ~4.4 GB VRAM in fp16
uv run tools/knowledge.py embed    # builds vectors for every text block
```

`LIBRARY_ML_URLS` may list several service addresses (comma separated); the client probes them once,
caches the choice for 30 seconds, and bypasses any system HTTP proxy.

## Optional: parsing pipeline

MinerU-based, GPU box over SSH: PDFs land in `inbox/`, a queue hashes them, ships them to the GPU host,
and stores the parsed markdown + per-block JSON under `store/`. See [docs/pipeline.md](docs/pipeline.md).
`tools/bookindex.py` builds a per-book `INDEX.md` (chapters, printed-vs-PDF page offset, figure index) and
`tools/textrepair.py` fixes font-encoding damage in parsed text through a reviewable side-car file.

## Configuration

Everything is optional. Values come from environment variables first, then `<repo>/library.env`
(`KEY=value` lines), then defaults. See [tools/library.env.example](tools/library.env.example).

| Key | Meaning |
|---|---|
| `LIBRARY_ROOT` | library root (defaults to the repository itself) |
| `LIBRARY_DB` | index database (defaults to `<root>/catalog/knowledge.sqlite3`) |
| `LIBRARY_SOURCE` | folder scanned for "PDFs not yet in the library" |
| `LIBRARY_ML_URLS` | model service addresses, comma separated |
| `LIBRARY_MODELS_DIR` | local model directory |
| `LIBRARY_GB10_SSH`, `LIBRARY_SSH_KEY`, `LIBRARY_SSH_KNOWN_HOSTS`, `LIBRARY_REMOTE_ROOT` | parsing pipeline transport |

## License

MIT. See [LICENSE](LICENSE).
