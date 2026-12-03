<!-- Improved compatibility of back to top link -->
<a id="readme-top"></a>

[![Python][python-shield]][python-url]
[![SQLite FTS5][sqlite-shield]][sqlite-url]
[![MCP stdio][mcp-shield]][mcp-url]
[![MIT License][license-shield]][license-url]

<br />
<div align="center">
  <h3 align="center">dsh-library-mcp</h3>

  <p align="center">
    An MCP server that makes an agent read the page instead of the abstract.
    <br />
    <a href="INSTALL.md"><strong>Install guide »</strong></a>
    <br />
    <br />
    <a href="INSTALL.md">Install</a>
    &middot;
    <a href="AGENTS.md">Agent instructions</a>
    &middot;
    <a href="docs/pipeline.md">Parsing pipeline</a>
    &middot;
    <a href="https://github.com/xuliang5115/dsh-library-mcp/issues">Report Bug</a>
  </p>
</div>

<!-- TABLE OF CONTENTS -->
<details>
  <summary>Table of Contents</summary>
  <ol>
    <li>
      <a href="#about-the-project">About The Project</a>
      <ul>
        <li><a href="#why-another-retrieval-tool">Why another retrieval tool</a></li>
        <li><a href="#built-with">Built With</a></li>
      </ul>
    </li>
    <li>
      <a href="#getting-started">Getting Started</a>
      <ul>
        <li><a href="#prerequisites">Prerequisites</a></li>
        <li><a href="#installation">Installation</a></li>
      </ul>
    </li>
    <li>
      <a href="#usage">Usage</a>
      <ul>
        <li><a href="#say-it-in-plain-language">Say it in plain language</a></li>
        <li><a href="#tools">Tools</a></li>
        <li><a href="#connect-a-client">Connect a client</a></li>
      </ul>
    </li>
    <li>
      <a href="#configuration">Configuration</a>
    </li>
    <li><a href="#roadmap">Roadmap</a></li>
    <li><a href="#contributing">Contributing</a></li>
    <li><a href="#license">License</a></li>
    <li><a href="#contact">Contact</a></li>
    <li><a href="#acknowledgments">Acknowledgments</a></li>
  </ol>
</details>

<!-- ABOUT THE PROJECT -->
## About The Project

![dsh-library-mcp architecture](docs/architecture.png)

Point it at a folder of papers, books and your own notes. It indexes them page by page and gives the agent
six tools: find where a topic is discussed, pull an evidence pack, read the exact page, and **verify that a
quote really sits on the page it claims**. Every answer carries `document p<page>`, so a number or a formula
can be walked back to the original.

Data stays on your machine: one SQLite file, no server, no upload. The semantic layer is optional — when it
is absent the server falls back to keyword search (BM25) and says so.

### Why another retrieval tool

Ask an agent "what does this paper say about the starting field" and it will quote the abstract. Ask for a
number and it will invent one that sounds right. The failure is not knowledge, it is *evidence*: there is no
cheap way to check a sentence against page 500.

This server makes checking cheap. `verify` returns `exact`, `partial`, `moved` (with the right page) or
`missing`, computed from the stored text, not from the model's memory.

### Built With

* [![Python][python-shield]][python-url]
* [![SQLite][sqlite-shield]][sqlite-url] — one file, FTS5 for keyword recall, a vector table beside it
* [bge-m3 and bge-reranker-v2-m3](https://huggingface.co/BAAI/bge-m3) — optional embeddings and reranking
* [Model Context Protocol](https://modelcontextprotocol.io) — stdio, six tools, no HTTP server
* [DeepSeek Harness](https://github.com/xuliang5115/dsh-library-mcp) — optional bundle for one-click wiring

<p align="right">(<a href="#readme-top">back to top</a>)</p>

<!-- GETTING STARTED -->
## Getting Started

The install guide is [INSTALL.md](INSTALL.md), a checkable procedure written for a person or an agent. The
same procedure addressed to a coding agent is [AGENTS.md](AGENTS.md). What follows is the short version.

### Prerequisites

* Python 3.10+ **or** [uv](https://docs.astral.sh/uv/) (it can fetch the interpreter for you)
  ```sh
  uv --version || python --version
  ```
* A folder to hold the library; your PDFs stay yours
* Optional: a GPU box for parsing, ~4.4 GB VRAM for the semantic layer, DeepSeek Harness for the bundle

### Installation

1. Clone over SSH
   ```sh
   git clone git@github.com:xuliang5115/dsh-library-mcp.git
   cd dsh-library-mcp
   ```
2. Write `library.env` beside `tools/` (git-ignored), or copy the example
   ```sh
   cp tools/library.env.example library.env
   ```
   ```ini
   LIBRARY_ROOT=/path/to/library
   LIBRARY_DB=/path/to/library/catalog/knowledge.sqlite3
   LIBRARY_SOURCE=/path/to/pdfs
   LIBRARY_ML_URLS=http://127.0.0.1:8077
   ```
3. Build the index and check the machine
   ```sh
   uv run tools/knowledge.py rebuild
   uv run tools/knowledge.py doctor
   ```
4. Add documents (skips anything already parsed or registered, by SHA-256)
   ```sh
   uv run tools/ingest.py ~/papers --dry-run
   uv run tools/ingest.py ~/papers
   ```
5. Optional semantic layer
   ```sh
   uv run tools/fetch_models.py
   uv run tools/ml_service.py
   uv run tools/knowledge.py embed
   ```
6. Wire a client — see [Connect a client](#connect-a-client)

<p align="right">(<a href="#readme-top">back to top</a>)</p>

<!-- USAGE -->
## Usage

### Say it in plain language

| You say | The tool that answers it | What actually runs |
|---|---|---|
| "what do I have on parabolic equations?" | `search` | BM25 over page blocks + bge-m3 vectors, fused by reciprocal rank, optional cross-encoder rerank |
| "which papers discuss range-dependent noise?" | `search` (no `document`) | same, across every document; each hit carries `document p<page>` |
| "give me the evidence for the starting-field problem" | `brief` | picks the 3 best sections and returns their text, equations and figure captions within a budget |
| "what does page 500 actually say?" | `page` | reads that PDF page as ordered blocks: prose, LaTeX, captions with image paths |
| "is this sentence really on page 150?" | `verify` | longest-common-substring match against the stored blocks; `exact` / `partial` / `moved` / `missing` |
| "add these PDFs to my library" | `ingest` | hashes each file, skips what is already there, copies the rest into `inbox/` for the parser |
| "how much of my folder is indexed?" | `list_documents` | `coverage`: pages in the library versus PDFs still sitting in the source folder |
| "rebuild the index" / "is this machine set up?" | `doctor`, `rebuild` (CLI) | re-scans `store/` and `library/`, prints root, database, coverage, search mode, vector count |
| "make the chapters of this book navigable" | `bookindex.py index` (CLI) | derives the printed-vs-PDF page offset from the table of contents and writes `INDEX.md` |
| "the text says `Œ0; s` instead of `[0, s]`" | `textrepair.py report/apply` (CLI) | records each fix in `text-repairs.json`, applied at read time and reversible |

### Tools

| Tool | Arguments | What it returns |
|---|---|---|
| `list_documents` | — | every document with pages, reading index, and coverage |
| `search` | `query`, `document?`, `limit?`, `mode?`, `rerank?` | page blocks: `document, pdf_page, block, kind, section, excerpt, asset` + scores |
| `page` | `document`, `pdf_page`, `from_block?`, `count?` | one page as ordered blocks: text, equation LaTeX, captions with image paths |
| `brief` | `document`, `topic`, `budget?` | the 3 most relevant sections with body text, equations and figure captions |
| `verify` | `document`, `pdf_page`, `quote` | `exact` / `partial` / `moved` / `missing`, score, and the matching text |
| `ingest` | `paths`, `dry_run?`, `limit?` | queues PDFs for parsing, skipping anything already in the library |

`document` is the first 8+ characters of the SHA-256 of the source PDF, e.g. `aae501c2`.
`mode` is `hybrid` (default), `bm25` or `vector`; `rerank` is a top-N for the cross-encoder (0 disables).

### Connect a client

No prerequisite plugin is required: DeepSeek Harness has the MCP client built in, and any other client
speaks stdio. `dsh-mcp-tools` is optional — it adds a settings page with per-tool toggles and a
connection test before saving.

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

<p align="right">(<a href="#readme-top">back to top</a>)</p>

<!-- CONFIGURATION -->
## Configuration

Everything is optional. Values come from environment variables first, then `<checkout>/library.env`, then
`<root>/library.env`, then defaults. See [tools/library.env.example](tools/library.env.example).

| Key | Meaning |
|---|---|
| `LIBRARY_ROOT` | library root (defaults to the checkout) |
| `LIBRARY_DB` | index database (defaults to `<root>/catalog/knowledge.sqlite3`) |
| `LIBRARY_SOURCE` | folder scanned for "PDFs not yet in the library" |
| `LIBRARY_ML_URLS` | model service addresses, comma separated |
| `LIBRARY_MODELS_DIR` | local model directory |
| `LIBRARY_GB10_SSH`, `LIBRARY_SSH_KEY`, `LIBRARY_SSH_KNOWN_HOSTS`, `LIBRARY_REMOTE_ROOT` | parsing pipeline transport |

Parsing is a separate, optional pipeline: [docs/pipeline.md](docs/pipeline.md).
`tools/bookindex.py` builds a per-book `INDEX.md`; `tools/textrepair.py` fixes font-encoding damage through a
reviewable side-car file.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

<!-- ROADMAP -->
## Roadmap

- [x] Six MCP tools over one SQLite index
- [x] Hybrid retrieval: BM25 + vectors + reciprocal rank fusion + cross-encoder rerank
- [x] `verify` with `exact` / `partial` / `moved` / `missing`
- [x] Portability: template + installer, five environment variables, `doctor` self-check
- [x] Per-book `INDEX.md` with printed-vs-PDF page offset
- [x] Reviewable text repairs for font-encoding damage
- [ ] Chunk-level provenance in `search` results (section + page range)
- [ ] `genre` / `collection` filters for large libraries
- [ ] ANN index behind a flag for libraries above ~200k vectors

See the [open issues](https://github.com/xuliang5115/dsh-library-mcp/issues) for the full list.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

<!-- CONTRIBUTING -->
## Contributing

Contributions are welcome. Corrections to parsing quality, retrieval ranking and the install path are the
most useful.

1. Fork the Project
2. Create your Feature Branch (`git checkout -b feature/AmazingFeature`)
3. Commit your Changes (`git commit -m 'Add some AmazingFeature'`)
4. Push to the Branch (`git push origin feature/AmazingFeature`)
5. Open a Pull Request

Please do not commit `library.env`, `store/`, `library/` or `catalog/` — they are data.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

<!-- LICENSE -->
## License

Distributed under the MIT License. See [LICENSE](LICENSE) for more information.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

<!-- CONTACT -->
## Contact

Xu Liang — xuliang5115@users.noreply.github.com

Project Link: [https://github.com/xuliang5115/dsh-library-mcp](https://github.com/xuliang5115/dsh-library-mcp)

<p align="right">(<a href="#readme-top">back to top</a>)</p>

<!-- ACKNOWLEDGMENTS -->
## Acknowledgments

* [MinerU](https://github.com/opendatalab/MinerU) — page blocks with LaTeX-preserving formulas
* [BAAI bge-m3](https://huggingface.co/BAAI/bge-m3) and [bge-reranker-v2-m3](https://huggingface.co/BAAI/bge-reranker-v2-m3)
* [uv](https://docs.astral.sh/uv/) — inline script dependencies, no virtualenv
* [Best-README-Template](https://github.com/othneildrew/Best-README-Template) — this document's structure
* [draw.io](https://www.drawio.com/) — the diagrams in `docs/`

<p align="right">(<a href="#readme-top">back to top</a>)</p>

<!-- MARKDOWN LINKS & IMAGES -->
[python-shield]: https://img.shields.io/badge/python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white
[python-url]: https://www.python.org/
[sqlite-shield]: https://img.shields.io/badge/SQLite-FTS5%20%2B%20vectors-003B57?style=for-the-badge&logo=sqlite&logoColor=white
[sqlite-url]: https://www.sqlite.org/
[mcp-shield]: https://img.shields.io/badge/MCP-stdio-1D4ED8?style=for-the-badge
[mcp-url]: https://modelcontextprotocol.io
[license-shield]: https://img.shields.io/badge/license-MIT-green?style=for-the-badge
[license-url]: https://github.com/xuliang5115/dsh-library-mcp/blob/main/LICENSE
