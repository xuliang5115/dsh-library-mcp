<a id="readme-top"></a>

[![Python 3.10+][python-shield]][python-url]
[![SQLite FTS5][sqlite-shield]][sqlite-url]
[![MCP stdio][mcp-shield]][mcp-url]
[![MIT 许可证][license-shield]][license-url]

<div align="center">
  <h1>dsh-library-mcp</h1>
  <p>让 Agent 检索本地 PDF，读到原页，核对引文。</p>
  <p>
    <a href="INSTALL.md"><strong>安装指南</strong></a> ·
    <a href="docs/new-machine-setup.md">换新设备</a> ·
    <a href="AGENTS.md">Agent 安装说明</a> ·
    <a href="docs/pipeline.md">解析流水线</a>
  </p>
</div>

<details>
  <summary>目录</summary>
  <ol>
    <li><a href="#关于项目">关于项目</a></li>
    <li><a href="#快速开始">快速开始</a>
      <ul>
        <li><a href="#准备文献库">准备文献库</a></li>
        <li><a href="#建立索引">建立索引</a></li>
        <li><a href="#接入客户端">接入客户端</a></li>
      </ul>
    </li>
    <li><a href="#用法">用法</a>
      <ul>
        <li><a href="#工具一览">工具一览</a></li>
        <li><a href="#核验引文">核验引文</a></li>
      </ul>
    </li>
    <li><a href="#配置">配置</a></li>
    <li><a href="#路线图">路线图</a></li>
    <li><a href="#参与贡献">参与贡献</a></li>
    <li><a href="#许可证">许可证</a></li>
    <li><a href="#联系方式">联系方式</a></li>
    <li><a href="#致谢">致谢</a></li>
  </ol>
</details>

## 关于项目

问「哪篇论文讲过这个方法」，一段命中摘要就能指路。要引公式或数值，还得知道它在哪一页、上下文怎么说。这个项目把 PDF 拆成按页的正文、公式和题注块，让 MCP 客户端用文档 ID、PDF 页码和块号找回出处。

交互版能悬停、能一步步走完 search → verify；[源码](docs/architecture.html)。GitHub Pages 目前未启用，克隆或下载后直接双击本地 `docs/architecture.html` 即可（单文件、无外部依赖）。仓库已设为公开，HTTPS / SSH 均可克隆：

```powershell
git clone https://github.com/xuliang5115/dsh-library-mcp.git
# 或：gh repo clone xuliang5115/dsh-library-mcp
start docs/architecture.html        # macOS 用 open，Linux 用 xdg-open
```

<p align="center">
  <img src="docs/architecture-flow.svg" alt="请求从 MCP 客户端流向 MCP 服务、检索层和页块索引；下方是解析流水线，inbox 经 GPU worker 变成 store 里的页块与 INDEX.md" width="100%">
</p>

<sub>实线是调用路径，虚线是数据与文件；小圆点是沿导线走的请求。系统开了「减少动态效果」时不动。</sub>

<details>
<summary>交互页截图（深色 / 浅色）</summary>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/architecture-preview-dark.png">
    <img src="docs/architecture-preview-light.png" alt="交互式架构图预览：请求路径、四步走读、解析流水线与引文核验" width="100%">
  </picture>
</p>

打开交互页后，导线随请求流动，四个步骤可以逐个点开。

</details>

| 组件 | 职责 |
| --- | --- |
| MCP 服务 | `tools/knowledge_mcp.py` 用 stdio 提供文献与 MathType 共七个工具：查库、投递新 PDF，以及把 LaTeX 占位符转成真正的 MathType OLE 公式 / 把 Markdown 报告构建成 MathType `.docx` + PDF。另有一个可选服务 `tools/t2w_mcp.py`：把 t2w 的公式 CLI 包装成 MCP 工具；它在 DSH 里作为第二个自定义 MCP 服务器添加。 |
| 页块索引 | `tools/knowledge.py` 查 SQLite：`passages` 表用 FTS5 做 BM25，`vectors` 表存页块向量。 |
| 语义服务 | `tools/ml_service.py` 监听 `8077`，提供 bge-m3 向量与重排；客户端融合 BM25 与向量排名，可用 bge-reranker-v2-m3 重排。服务或向量不可用时 `mode` 回落 `bm25`。 |
| PDF 解析 | 队列把 `inbox/` 里的 PDF 交给 GPU 上的 MinerU，校验产物后归档到 `store/<ab>/<cd>/<sha256>/`；`bookindex.py` 另生成 `INDEX.md`。 |

<p align="right"><a href="#readme-top">回到顶部</a></p>

## 快速开始

### 准备文献库

准备 [uv][uv-url] 或 Python 3.10+，以及一个仓库之外的库目录。仓库为公开的，HTTPS 或 SSH 均可克隆：

```sh
git clone https://github.com/xuliang5115/dsh-library-mcp.git
cd dsh-library-mcp
```

在仓库根目录建 UTF-8 的 `library.env`，路径换成本机绝对路径：

```ini
LIBRARY_ROOT=/path/to/library
LIBRARY_SOURCE=/path/to/pdfs
```

### 建立索引

已有登记库：库根下应有 `catalog/library.sqlite` 及其 `papers` 表。`rebuild` 读登记记录和 `store/` 里的解析清单，生成检索索引。

```sh
uv run --with pymupdf tools/knowledge.py rebuild
uv run tools/knowledge.py doctor
```

用现成环境时换成 `python -X utf8 -B tools/knowledge.py rebuild`。`doctor` 的 `database` 应指向目标索引，`coverage` 给出文档数与总页数。已有可用的 `catalog/knowledge.sqlite3` 时可直接跑 `doctor`。

只有原始 PDF：配好 MinerU 工作进程后先预览，再投递，队列会在后台解析并写入索引。Windows 队列脚本要 Python 3.11+，产物布局见[解析流水线][pipeline]。

```sh
uv run tools/ingest.py /path/to/pdfs --dry-run
uv run tools/ingest.py /path/to/pdfs
uv run --python 3.11 tools/gb10_queue.py run
```

### 接入客户端

在支持 stdio 的 MCP 客户端里加这段，替换代码目录和库根目录：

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

用 Python 时把 `command` 设为解释器路径，`args` 设为 `["-X", "utf8", "-B", "/path/to/checkout/tools/knowledge_mcp.py"]`。DeepSeek Harness 0.3+ 用官方 **Connectors** 接入：**插件 → Connectors → 添加 MCP 服务器**，传输选 `stdio`，填解释器、参数、环境变量和工作目录（详见[安装指南][install]；也可以直接写 profile 的 `cordis.patch.yml` 行）。接上后调 `list_documents`，看 `documents` 和 `coverage` 是否是你预期的库。旧版 0.2.x 才需要 `tools/install-library-mcp.ps1` 生成的静态 mcp-client bundle。**服务器名固定填 `library`**；字段填写、重启、7 个工具、旧 bundle 勿混用等坑见[Connectors 注意事项](docs/new-machine-setup.md#connector-notes)。

### 顺手把公式也接上

`tools/t2w_mcp.py` 是第二个 MCP 服务，把 [t2w][] 的公式 CLI 包装成四个工具：`t2w_tools`（契约）、`t2w_generate`、`t2w_check`、`t2w_describe`。查完文献可以直接生成带可双击编辑公式的 Word 文档，不用切工具。它只做转述，编码仍由 `t2w` 负责，所以 MCP 调用与命令行输出逐字节相同。

```json
{
  "mcpServers": {
    "t2w": {
      "type": "stdio",
      "command": "/path/to/python",
      "args": ["-X", "utf8", "-B", "/path/to/checkout/tools/t2w_mcp.py"],
      "env": {
        "T2W_ROOT": "/path/to/t2w",
        "T2W_EXE": "/path/to/t2w/dist/cli/t2w.exe",
        "T2W_PYTHON": "/path/to/python"
      }
    }
  }
}
```

`T2W_ROOT` 指向 t2w 的检出目录即可；`T2W_EXE` 可以留空，此时服务退回 `python -m t2w`（需要 `python-docx`、`lxml`、`Pillow`、`olefile`）。在 DeepSeek Harness 里把 `t2w` 作为第二个自定义 MCP 服务器添加，与 `library` 一样填 stdio 命令和 `T2W_*` 环境变量。


<p align="right"><a href="#readme-top">回到顶部</a></p>

## 用法

### 工具一览

| MCP 工具 | 必填参数 | 用途与返回 |
| --- | --- | --- |
| `list_documents` | 无 | 文档 ID、标题、页数、阅读索引路径，以及全库统计 `coverage`。 |
| `search` | `query` | 全库或指定文档内检索。命中带文档 ID、PDF 页码、块号和摘录，`mode` 标明本次用的检索方式。 |
| `brief` | `document`、`topic` | 在字符预算 `budget` 内取最多三个相关小节，返回页码、正文、公式和图表题注。 |
| `page` | `document`、`pdf_page` | 按原顺序读一页的内容块；`from_block` 和 `count` 可续读。 |
| `verify` | `document`、`pdf_page`、`quote` | 引文与页文比对，返回判定 `verdict` 和匹配分数。 |
| `ingest` | `paths` | 接受 PDF 或目录的绝对路径，按 SHA-256 跳过已解析、已登记的文件；`dry_run` 只预览。 |
| `mathtype` | `action` | Windows 专用：MathType 环境自检、把 `.docx` 里的 LaTeX 占位符转成真正的 MathType OLE（`Equation.DSMT4`），或把 Markdown 报告构建成带 MathType 公式的 `.docx` + PDF。耗时任务后台运行，用 `action="status"` 轮询。 |

`document` 用源 PDF 的 SHA-256 前缀，工具输出统一为 8 位（输入接受至少 8 位的前缀）。`pdf_page` 从 1 开始，按 PDF 页面顺序。`search` 支持 `hybrid`、`bm25`、`vector`，`rerank: 0` 关闭重排。检索会忽略 `the`、`and`、`how` 等英文虚词；超过 24 个实词的长问句取前 24 个，不会因此报错。

### 核验引文

想知道「作者怎么定义起始场」，先用 `search` 定位文档，把命中的 `document` 交给 `brief`，沿 `pages_read` 用 `page` 读上下文，最后把那句原文连同文档 ID 与页码交给 `verify`。只有 `exact` 能直接引。

| `verdict` | 含义与下一步 |
| --- | --- |
| `exact` | 该页匹配分数 ≥ 0.95，可对照原文引用，保留 PDF 页码。 |
| `partial` | 该页只匹配到部分引文，回页核对后重新提交原句。 |
| `moved` | 同文档其他页命中，用 `found` 给的页码重新核验。 |
| `missing` | 该页没有足够匹配的文本，重搜关键词或确认文档 ID。 |

### 生成 MathType 公式与报告

`tools/knowledge_mcp.py` 里的 `mathtype` 工具（`tools/mathtype_tool.py`）把此前的 MathType 公式流水线收进了同一个 MCP 服务，不需要另起 MCP 服务器或再装 `dsh-mathtype` 技能。它支持四个动作：

| `action` | 用途 |
| --- | --- |
| `env` | 检查 MathType 7、Word、SDK、Python 依赖是否就绪 |
| `convert` | 把已有 `.docx` 中的 `\[...\]` / `$...$` 占位符换成真正的 MathType OLE 对象（`dry_run: true` 只预览） |
| `build` | Markdown（`\\[ ... \\]` 公式）→ 带 MathType 公式的 `.docx`，并可导出 PDF |
| `status` | 查询后台任务；不传 `job_id` 列出最近 10 个任务 |

```json
{"action": "env"}
{"action": "convert", "docx": "D:\\reports\\manuscript.docx", "size": "10.5"}
{"action": "build", "markdown": "D:\\reports\\report.md", "out_dir": "D:\\reports", "size": "12"}
{"action": "status", "job_id": "mt-20261219-200408-567b65", "wait_seconds": 30}
```

`convert` / `build` 是长任务：工具先等待 `wait_seconds`（默认 20，最多 45 秒），没完成就返回 `job_id`；用 `status` 继续等。完整参数、占位符写法、前置条件（MathType 7 桌面版 + Word 桌面版 + `tools/mathtype/requirements.txt`；`build` 还需 Pandoc 3.x）与安全说明见 [tools/mathtype/README.md](tools/mathtype/README.md)。任务日志在 `<库根>/catalog/mathtype-jobs/<job_id>/`。实际转换前请保存并关闭 Word/MathType；本实现不会主动杀掉正在编辑的 Word 进程。

<p align="right"><a href="#readme-top">回到顶部</a></p>

## 配置

路径按机器不同，样例见 [tools/library.env.example][env-example]。常用项写在仓库根目录的 `library.env`，也可由启动进程传入。

| 设置 | 用途 |
| --- | --- |
| `LIBRARY_ROOT` | 库根目录，未配置时用仓库根目录。 |
| `LIBRARY_DB` | 默认是库内 `catalog/knowledge.sqlite3`；换位置时 CLI 和 MCP 服务都要设。 |
| `LIBRARY_SOURCE` | `coverage.pdfs_on_disk` 扫描的源目录，按文件名去重计数。 |
| `LIBRARY_ML_URLS` | 逗号分隔的模型服务地址，例如 `http://127.0.0.1:8077`。 |
| `LIBRARY_MODELS_DIR` | 本地模型目录，`fetch_models.py` 与 `ml_service.py` 用同一个值。 |
| `LIBRARY_EMBED_MODEL`、`LIBRARY_RERANK_MODEL` | 模型服务进程用的模型路径或 ID。 |
| `LIBRARY_GB10_SSH`、`LIBRARY_REMOTE_ROOT` | GPU 解析主机的 SSH 目标与远端工作目录。 |
| `LIBRARY_SSH_KEY`、`LIBRARY_SSH_KNOWN_HOSTS` | 解析队列的 SSH 身份密钥与 known_hosts 路径。 |
| `LIBRARY_PYTHON` | DeepSeek Harness 安装脚本写进 bundle 的解释器路径。 |
| `LIBRARY_MINERU_PYTHON` | 解析端 venv 的解释器，默认 `~/mineru-venv/bin/python`。 |
| `LIBRARY_ML_PORT` | 模型服务端口，默认 8077。 |
| `LIBRARY_WORK_ROOT` | 单机解析时 worker 的工作目录，默认 `catalog/gb10-queue/worker`。 |
| `LIBRARY_VLM_URLS` | 视觉模型端点，逗号分隔，默认从 `LIBRARY_ML_URLS` 的主机名取 8888 端口。 |
| `LIBRARY_VLM_MODEL` | 视觉模型名，默认取 `/v1/models` 的第一个。 |
| `LIBRARY_GATE` | 设为 `off` 关闭入库门禁，默认开启。 |
| `LIBRARY_GATE_SAMPLE` | 门禁对干净块的抽样数，默认 12。 |

### 分工与配置要求

解析是慢活，跟检索分开跑。三个角色可以在同一台机器上，也可以拆开。

| 角色 | 要求 | 本机例子 |
| --- | --- | --- |
| 投递端 | Python 3.10+、`ssh` 与 `scp`、库根目录可写。只负责盯 `inbox/`、算 SHA-256、上传和校验，解析期间不占 CPU。 | Windows 笔记本，登录任务常驻 |
| 解析端 | Linux 或 macOS（worker 用 `fcntl` 串行化任务），MinerU 的 venv 与模型，用 `LIBRARY_MINERU_PYTHON` 指过去；首次解析要下载模型，预留几 GB。 | GB10（DGX Spark）：约 120 GB 统一内存、aarch64、Ubuntu 24.04；813 页的书 basic 档约 39 分钟 |
| 模型服务 | 可选。有 CUDA 的 GPU，bge-m3 与重排模型 fp16 合计约 5 GB 显存（torch 2.6 以上）；纯 CPU 能跑但慢。 | 同一台 GB10，监听 8077 |

只有一台机器时，把解析端装在同一台 Linux 上（或 WSL），设 `LIBRARY_GB10_SSH=local`，队列直接调本地 worker，不经过 SSH。Windows 原生不能当解析端：worker 依赖 `fcntl`。

### 入库质量门禁

解析只保证「文件完整、解析器没报错」，不保证文字对不对。所以入库流程在索引之后加了一道门禁：
把可疑块裁成图，交给本地视觉模型逐行照抄，再与库里的文字比对。

- **查什么**：带控制字符或字体私有码位的块全查，其余块按 `LIBRARY_GATE_SAMPLE`（默认 12）等距抽样；
  可疑块优先意味着成本跟「问题数」走，不跟「页数」走。
- **怎么判**：相似度中位数低于 0.70 记 `fail`，有可修候选或低于 0.90 记 `warn`，否则 `ok`；
  但 `fail` 至少要查过 6 块（`MIN_SAMPLE`），两页不一致不足以定案。结果写在该书目录的 `quality.json`，
  作业记录里带 `quality` 字段。
- **修什么**：只在差异片段是「可疑字符且替换长度不超过 4」时提候选，且不许增删标记（`<sup>`、`^`），
  写进 `quality-plan.json`，由 `tools/textrepair.py` 落成可回滚的 `text-repairs.json`。
- **谁来裁决**：每条候选都交文本模型复核——便宜的先判（`deepseek-flash`），它想丢的再审一遍
  （`deepseek-v4-pro`）。这两个模型看不了图，只能读文本，所以分工是：本地视觉模型负责「看」，
  DeepSeek 负责「判」。**思考模式必须开着**：关掉后连 v4-pro 都会误丢 21% 的人工确认修复。
- **复核只出报告，不删修复**：文本模型把「可疑条目」写进 `review-report.json`，侧车一个字不动。
  实测它会把小文档近一半的修复判为可疑，而其中约一半是误杀（人名里的无点 ı、代表证毕的方框），
  自动删除等于丢真修复。要看清单跑 `uv run tools/quality.py triage`，攒出 `staging/gate-triage.json` 供人抽查。
- **判完去哪**：`fail` 的作业不再记 `done`，而是停在 `review` 等人工重试；视觉服务不可达时只是跳过，
  `LIBRARY_GATE_STRICT=1` 才会一起拦下。`LIBRARY_GATE=off` 关掉整道门禁。

在这套库上的实测：52 个带可疑文本的文档、848 条候选，裁决后保留 792 条；被丢弃的 56 条里有一部分是我
生成器的 bug（把 `<sup>` 切进了替换文本），标记守卫就是为此加的。`aae501c2` 的 257 条人工确认修复，
门禁与裁决器一条都没有推翻。

```powershell
uv run tools/quality.py probe                          # 服务活着吗、模型名是什么
uv run tools/quality.py check 6ab9a16b --limit 20      # 只看前 20 块，不写盘
uv run tools/quality.py iterate 6ab9a16b --rounds 2    # 查 → 修 → 再查，相邻坏字形要靠第二轮
uv run tools/quality.py review 6ab9a16b --write        # 让文本模型裁决侧车，写回前自动备份
uv run tools/quality.py apply aae501c2 --dry-run       # 把候选转成侧车，先看要改哪些
uv run tools/quality.py gold aae501c2                  # 用已确认的修复做回归
uv run tools/quality.py sweep --rounds 2               # 全库扫一遍，结果写 staging/gate-sweep.json
uv run tools/gate_fill.py --sample 6                    # 给门禁上线前入库的老文档补判，并回写作业状态
```

`gate_fill.py` 是补历史用的：它给没有 `quality.json` 的文档补一次判定（默认抽 6 块干净块，够 `MIN_SAMPLE`
成立），`fail` 的作业同步改成 `review`。新入库的文档不需要它——门禁本来就在 `process()` 里。

### 开启语义检索

要开语义检索：在模型主机上用 `tools/fetch_models.py` 下权重，在装了 PyTorch、Transformers、FastAPI、Uvicorn 的环境里跑 `tools/ml_service.py` 并保持在线，然后在库主机上建向量。

```sh
uv run --with numpy tools/knowledge.py embed
uv run --with numpy tools/knowledge.py doctor
```

`doctor` 的 `search_mode` 应为 `hybrid`，`vectors` 是已写入的向量数。查询时以 `search` 返回的 `mode` 为准。

<p align="right"><a href="#readme-top">回到顶部</a></p>

## 路线图

- [x] 页块检索、单页阅读、引文核验
- [x] 可选的向量检索与候选重排
- [x] 每本文献的阅读索引与可复核的文本修正
- [ ] 检索结果补充出处小节的页码范围
- [ ] 按 `genre` 或 `collection` 筛选
- [ ] 大规模向量库的近似最近邻索引

<p align="right"><a href="#readme-top">回到顶部</a></p>

## 参与贡献

有权限的协作者在 [Issues][issues] 提问题，或从工作分支发 Pull Request。报解析或检索问题时附复现步骤、实际输出和预期结果。提交前排除 `library.env`、PDF、`store/`、`library/`、`catalog/` 和模型文件。

<p align="right"><a href="#readme-top">回到顶部</a></p>

## 许可证

[MIT 许可证][license-url]。

<p align="right"><a href="#readme-top">回到顶部</a></p>

## 联系方式

维护者：Yoshino，[电子邮件][email]；问题与讨论走[仓库 issue][repo]。

<p align="right"><a href="#readme-top">回到顶部</a></p>

## 致谢

PDF 解析用 [MinerU][mineru]，向量与重排用 BAAI 的 [bge-m3][embed-model]、[bge-reranker-v2-m3][rerank-model]，项目页沿用 [Best-README-Template][template]。

<p align="right"><a href="#readme-top">回到顶部</a></p>

[python-shield]: https://img.shields.io/badge/python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white
[python-url]: https://www.python.org/
[sqlite-shield]: https://img.shields.io/badge/SQLite-FTS5-003B57?style=for-the-badge&logo=sqlite&logoColor=white
[sqlite-url]: https://www.sqlite.org/fts5.html
[mcp-shield]: https://img.shields.io/badge/MCP-stdio-1D4ED8?style=for-the-badge
[mcp-url]: https://modelcontextprotocol.io
[license-shield]: https://img.shields.io/badge/license-MIT-green?style=for-the-badge
[license-url]: LICENSE
[t2w]: https://github.com/xuliang5115/t2w
[install]: INSTALL.md
[pipeline]: docs/pipeline.md
[env-example]: tools/library.env.example
[uv-url]: https://docs.astral.sh/uv/
[issues]: https://github.com/xuliang5115/dsh-library-mcp/issues
[repo]: https://github.com/xuliang5115/dsh-library-mcp
[email]: mailto:xuliang5115@users.noreply.github.com
[mineru]: https://github.com/opendatalab/MinerU
[embed-model]: https://huggingface.co/BAAI/bge-m3
[rerank-model]: https://huggingface.co/BAAI/bge-reranker-v2-m3
[template]: https://github.com/othneildrew/Best-README-Template

[![](https://img.shields.io/badge/powered_by-dsh-4D6BFE?style=flat-square&logo=deepseek&logoColor=white)](https://github.com/deepseek-ai/deepseek-harness)
