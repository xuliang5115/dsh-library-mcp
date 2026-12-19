# 在这个仓库里干活的 Agent 说明

这个仓库是一个 MCP 服务，加上建立和维护本地 PDF 库的脚本。用户把这个 checkout 交给你说「装一下」时，照这份文件做。它是给执行的，不是给摘抄的。

## 装的是什么

一个 stdio MCP 服务 `tools/knowledge_mcp.py`，六个文献工具——`list_documents`、`search`、`page`、`brief`、`verify`、`ingest`——查的是用用户 PDF 建起来的 SQLite 索引；另有第七个工具 `mathtype`（Windows）：用本机 MathType 7 + Word 把 LaTeX 占位符写成真正的 MathType OLE 公式，或把 Markdown 报告构建成带 MathType 公式的 docx + PDF。数据不出本机，模型推理可选。

细节见 [INSTALL.md](INSTALL.md)，目录布局与解析流水线见 [docs/pipeline.md](docs/pipeline.md)，架构见 [docs/architecture.html](docs/architecture.html)。

## 按顺序做

1. **先定两个目录**：checkout 是当前目录，库目录放用户 PDF 和索引。只有实在分不清时才问用户。checkout 进 git 时，库不能放进去。
2. **选解释器**：`uv --version` 有就用 `uv run`；否则 `python --version` ≥ 3.10 就用 `python -X utf8 -B`。别擅自建虚拟环境。
3. **写 `library.env`**：放在 `tools/` 旁，从 `tools/library.env.example` 拷贝。至少设 `LIBRARY_ROOT` 与 `LIBRARY_DB`；用户库外还有 PDF 目录时加 `LIBRARY_SOURCE`。
4. **建索引**：`… tools/knowledge.py rebuild`，再 `… tools/knowledge.py doctor`。`database_exists` 为 false 就停下报告，那是配置错，不是 bug。
5. **加文献**：用户指了 PDF 才做。先 `… tools/ingest.py <paths> --dry-run`，把计划给用户看，确认后去掉 `--dry-run` 再跑。解析在后台，书一本约 40 分钟，不要等，告诉用户可以继续干别的。
6. **语义层只按需做**：用户要求或机器有 GPU 时，才跑 `tools/fetch_models.py`、`tools/ml_service.py`、`knowledge.py embed`。之后 `doctor` 必须是 `search_mode: hybrid`；还是 `bm25` 就直说，不要报成功。
7. **接客户端**：DeepSeek Harness 0.3+ 用官方 **Connectors** 添加自定义 MCP（`@deepseek-ai/dsh-mcp-manager/server` 行；插件 → Connectors → 添加 MCP 服务器），不需要第三方 MCP 管理器或自建 bundle；Connectors 页默认是实验插件，没有该页时先在插件页启用 `@deepseek-ai/dsh-client-ui-connectors`。旧版 0.2.x 才用 `tools/install-library-mcp.ps1` 生成静态 mcp-client bundle。其他 MCP 客户端直接抄 [INSTALL.md](INSTALL.md) 里的 `mcpServers` 块。Harness 自带客户端，其他客户端直接说 stdio。
8. **验收再汇报**：通过客户端调 `list_documents`，必须能看到 `coverage`；再对一句你确定存在的原话调 `verify`。汇报你实际看到的数字。
9. **MathType 公式（用户要求时）**：先调 `mathtype` 工具 `action="env"`（或 `tools/mathtype/scripts/mt_env.py`），`READY` 再动手；要求 Word/MathType 已关闭。`action="build"` 从 Markdown 生成 MathType `.docx` + PDF，`action="convert"` 转换已有 `.docx` 的占位符，长任务用 `action="status"` 轮询。完整前置条件、占位符写法与示例见 [tools/mathtype/README.md](tools/mathtype/README.md)。

## 规则

- **不要提交 `library.env`、`store/`、`library/`、`catalog/` 和模型文件。** 它们是数据和密钥，`.gitignore` 已经排除。
- **不要编页码。** 关于文档的任何说法都要经过 `brief` 或 `page`，引文要过 `verify`，只有 `exact` 能引。
- **失败就说失败。** 模型服务没起时 `search` 会退回 BM25，要说明这一点和实际返回的 `mode`；跳过了哪步也要列出来。
- **可重复执行。** `rebuild`、`embed`、`install-library-mcp`、`ingest` 都能重跑。不要为了「干净」删 `store/`，先问用户。
- **路径按机器不同。** `LIBRARY_ROOT`、`LIBRARY_DB`、`LIBRARY_SOURCE`、`LIBRARY_ML_URLS`、`LIBRARY_MODELS_DIR` 都是本机值，不要照抄示例里的维护者路径。

## 文件职责

| 路径 | 作用 |
|---|---|
| `tools/knowledge.py` | 索引、检索、`brief`、`verify`、`doctor`、`rebuild`、`embed` |
| `tools/knowledge_mcp.py` + `tools/mathtype_tool.py` | stdio MCP 服务：六个文献工具 + `mathtype` 工具 |
| `tools/semantic.py` | SQLite 里的向量、融合、可选重排 |
| `tools/ml_service.py` | FastAPI：bge-m3 编码 + 交叉编码器重排 |
| `tools/ingest.py` | PDF 入队，按 SHA-256 去重 |
| `tools/gb10_queue.py`、`tools/gb10_worker.py` | 走 SSH 的可选解析流水线 |
| `tools/bookindex.py` | 每本文献的 `INDEX.md` 与页码偏移 |
| `tools/textrepair.py` | 字体编码损伤的可复核修补 |
| `tools/install-library-mcp.ps1` / `.sh` | 用模板渲染本机的 MCP 配置 |
| `tools/mathtype/` | MathType 公式套件：脚本、模板、示例与 `build.py`；完整说明见其 `README.md` |

[![](https://img.shields.io/badge/powered_by-dsh-4D6BFE?style=flat-square&logo=deepseek&logoColor=white)](https://github.com/deepseek-ai/deepseek-harness)

## After parsing, check the text

The queue runs `tools/quality.py` once the index is rebuilt: suspect blocks are cropped and re-read by the
local vision model, the transcription is compared with the stored text, proposed repairs go to a text model
for a ruling, and the verdict lands in `quality.json` plus the job record.

- `ok` — nothing to do.
- `warn` — read the flagged blocks before trusting them; the repairs are already in the side-car.
- `fail` — the job stays in state `review`, not `done`; do not cite the document until someone looks.

The reviewer is advisory: it writes `review-report.json` and never removes a repair. Measured on this
library it drops about half of a small document's repairs and roughly half of those drops are wrong (a
dotless i inside a name, a control character that stood for an end-of-proof box), so a deletion would
destroy real work. `uv run tools/quality.py triage` gathers every suspicion into
`staging/gate-triage.json` for a person to sample; act on it by hand, then rerun the gate.

A job in `review` is skipped by the scanner (so it does not re-parse every cycle) and is not counted as
ingested. `uv run tools/gb10_queue.py retry <sha>` moves it back, `uv run tools/quality.py check <doc>`
shows why it stopped, and `uv run tools/quality.py gold <doc>` replays the confirmed repairs as a
regression. `LIBRARY_GATE=off` skips the gate; `LIBRARY_GATE_STRICT=1` also parks jobs the gate could not
check (no vision service).
