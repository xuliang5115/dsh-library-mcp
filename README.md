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

回答「哪篇论文讨论过这个方法」时，一段命中摘要就能指路。要引用文中的公式或数值，还需要知道它在哪一页、上下文说了什么。这个项目把 PDF 按页拆成正文、公式和图表题注，让 MCP 客户端用文档 ID、PDF 页码和块号找回出处。

![客户端经 MCP 服务查询 SQLite 页块索引，语义服务和解析队列为可选组件](docs/architecture.png)

[打开交互式架构图，逐步查看一次检索与引文核验](docs/architecture.html)（下载后可离线打开）。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/architecture-preview-dark.png">
  <img src="docs/architecture-preview-light.png" alt="交互式架构图预览：请求路径、四步走读、解析流水线与引文核验约定" width="100%">
</picture>

<sub>上面两张是按深色、浅色配色各截一次的预览；完整页面里导线会随请求流动，四个步骤可逐个点开看请求与返回。</sub>

| 组件 | 职责 |
| --- | --- |
| MCP 服务 | `tools/knowledge_mcp.py` 通过标准输入输出（stdio）提供六个工具。客户端既能查询已建好的库，也能投递新 PDF。 |
| 页块索引 | `tools/knowledge.py` 查询 SQLite。FTS5 表 `passages` 支持 BM25 关键词检索，可选的 `vectors` 表保存页块向量。 |
| 语义服务（可选） | `tools/ml_service.py` 默认监听端口 `8077`。混合检索融合 BM25 与 bge-m3 向量的排名，还可用 bge-reranker-v2-m3 重排候选。模型服务或向量不可用时，混合检索返回 `mode: "bm25"`。 |
| PDF 解析（可选） | 队列把 `inbox/` 中的 PDF 交给 GPU 上的 MinerU，校验产物后归档到 `store/<ab>/<cd>/<sha256>/`。`bookindex.py` 在文档目录生成阅读索引 `INDEX.md`。 |

<p align="right"><a href="#readme-top">回到顶部</a></p>

## 快速开始

### 准备文献库

准备 [uv][uv-url] 或 Python 3.10+，以及仓库以外的文献库目录。此仓库为私有仓库，有访问权限的账号可通过 SSH 克隆。

```sh
git clone git@github.com:xuliang5115/dsh-library-mcp.git
cd dsh-library-mcp
```

在仓库根目录创建 UTF-8 编码的 `library.env`，将示例路径换成本机绝对路径。第一行指定存放索引和解析产物的目录，第二行指定统计 PDF 数量时扫描的目录。

```ini
LIBRARY_ROOT=/path/to/library
LIBRARY_SOURCE=/path/to/pdfs
```

### 建立索引

**已有文献登记库。** 确认库根目录下有 `catalog/library.sqlite` 及其 `papers` 表。`rebuild` 会读取登记记录和 `store/` 中的解析清单，生成检索索引。若已有可用的 `catalog/knowledge.sqlite3`，可以直接运行第二条命令。

```sh
uv run --with pymupdf tools/knowledge.py rebuild
uv run tools/knowledge.py doctor
```

使用已有的 Python 环境时，可用 `python -X utf8 -B tools/knowledge.py rebuild` 和 `python -X utf8 -B tools/knowledge.py doctor`。从已登记的 PDF 直接提取正文时需要 PyMuPDF。`doctor` 输出中的 `database` 应指向目标索引，`coverage` 给出文档数和总页数。

**只有原始 PDF。** 配好 MinerU 工作进程后，先预览待投递的文件，再复制到 `inbox/`。队列解析成功后会把页块写入索引。Windows 队列脚本使用 Python 3.11+。部署与产物布局见[解析流水线][pipeline]。

```sh
uv run tools/ingest.py /path/to/pdfs --dry-run
uv run tools/ingest.py /path/to/pdfs
```

若已配置远端工作进程，可在 Windows 上用 `uv run --python 3.11 tools/gb10_queue.py run` 处理本批文件，或用 `watch` 持续监听。

### 接入客户端

在支持 stdio 的 MCP 客户端中添加以下配置，替换代码目录和库根目录。连接后调用 `list_documents`，用返回的 `documents` 和 `coverage` 确认接入的是预期文献库。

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

使用 Python 时，将 `command` 设为解释器路径，`args` 设为 `["-X", "utf8", "-B", "/path/to/checkout/tools/knowledge_mcp.py"]`。DeepSeek Harness 也可运行 `pwsh -File tools/install-library-mcp.ps1` 生成适配本机路径的 bundle，再按[安装指南][install]接入。

<p align="right"><a href="#readme-top">回到顶部</a></p>

## 用法

### 工具一览

| MCP 工具 | 必填参数 | 用途与返回 |
| --- | --- | --- |
| `list_documents` | 无 | 列出文档 ID、标题、页数、阅读索引路径和全库统计 `coverage`。 |
| `search` | `query` | 在全库或指定文档内检索。每条命中带文档 ID、PDF 页码、块号和摘录，`mode` 表明本次调用使用的检索方式。 |
| `brief` | `document`、`topic` | 在字符预算 `budget` 内读取最多三个相关小节，返回所读页码及相关正文、公式和图表题注。 |
| `page` | `document`、`pdf_page` | 按原顺序读取指定页的内容块。可用 `from_block` 和 `count` 继续读同一页。 |
| `verify` | `document`、`pdf_page`、`quote` | 将引文与库内页文比对，返回判定 `verdict` 和匹配分数。 |
| `ingest` | `paths` | 接受 PDF 或目录的绝对路径列表，按 SHA-256 跳过已解析或已登记的文档，返回逐文件处理结果。可用 `dry_run` 预览。 |

`document` 可用源 PDF 的 SHA-256 唯一前缀，至少 8 位。`pdf_page` 从 1 开始，按 PDF 文件的页面顺序计数。`search` 接受 `hybrid`（默认）、`bm25` 和 `vector` 三种模式，`rerank: 0` 可关闭重排。

### 核验引文

例如，想知道「作者如何定义起始场」，先用 `search` 找到相关文档，再把命中的 `document` 交给 `brief`。沿 `pages_read` 中的页码用 `page` 读上下文，最后将选中的原句连同文档 ID 和页码传给 `verify`。直接引用以 `exact` 为准。

| `verdict` | 含义与下一步 |
| --- | --- |
| `exact` | 指定页匹配分数 ≥ 0.95。对照原文引用，并保留该 PDF 页码。 |
| `partial` | 指定页只匹配到部分引文。回到该页核对文字，再提交原句。 |
| `moved` | 同一文档的其他候选页命中。用 `found` 返回的页码重新核验。 |
| `missing` | 在所查页面中未找到足够匹配的文本。重新检索关键词或检查文档 ID。 |

<p align="right"><a href="#readme-top">回到顶部</a></p>

## 配置

机器路径可参考[配置样例][env-example]。常用设置写在仓库根目录的 `library.env`，也可由启动进程传入。使用自定义数据库或模型目录时，请按下表设置对应进程。

| 设置 | 用途 |
| --- | --- |
| `LIBRARY_ROOT` | 库根目录。核心工具未配置时使用仓库根目录。 |
| `LIBRARY_DB` | 默认是库内的 `catalog/knowledge.sqlite3`。使用其他位置时，为 CLI 和 MCP 服务设置此环境变量。DeepSeek Harness 安装脚本也会从 `library.env` 读取它。 |
| `LIBRARY_SOURCE` | `coverage.pdfs_on_disk` 扫描的源目录，按 PDF 文件名去重计数。用 `ingest` 指定要投递的文件。 |
| `LIBRARY_ML_URLS` | 逗号分隔的模型服务候选地址，例如 `http://127.0.0.1:8077`。 |
| `LIBRARY_MODELS_DIR` | 本地模型目录。自定义下载位置时，为 `fetch_models.py` 和 `ml_service.py` 设置同一环境变量。 |
| `LIBRARY_EMBED_MODEL`、`LIBRARY_RERANK_MODEL` | 模型服务进程的环境变量，可指定各模型的路径或模型 ID。 |
| `LIBRARY_GB10_SSH`、`LIBRARY_REMOTE_ROOT` | GPU 解析主机的 SSH 目标及远端工作目录。 |
| `LIBRARY_SSH_KEY`、`LIBRARY_SSH_KNOWN_HOSTS` | 解析队列的 SSH 身份密钥和已知主机文件的路径。 |
| `LIBRARY_PYTHON` | DeepSeek Harness 安装脚本写入 bundle 的解释器路径。 |

要启用语义检索，在模型主机上用 `tools/fetch_models.py` 下载权重，在装有 PyTorch、Transformers、FastAPI 和 Uvicorn 的环境中运行 `tools/ml_service.py` 并保持服务在线。然后在文献库主机上生成向量并检查数量。

```sh
uv run --with numpy tools/knowledge.py embed
uv run --with numpy tools/knowledge.py doctor
```

`doctor` 的 `search_mode` 应为 `hybrid`，`vectors` 给出已写入的向量数。查询时以 `search` 实际返回的 `mode` 为准。

<p align="right"><a href="#readme-top">回到顶部</a></p>

## 路线图

- [x] 页块检索、单页阅读与引文核验
- [x] 可选的向量检索与候选重排
- [x] 每本文献的阅读索引与可复核的文本修正
- [ ] 在检索结果中补充出处所在小节的页码范围
- [ ] 支持按 `genre` 或 `collection` 筛选
- [ ] 为大规模向量库提供可切换的近似最近邻索引

<p align="right"><a href="#readme-top">回到顶部</a></p>

## 参与贡献

有仓库访问权限的协作者可在 [Issues][issues] 提交问题，或从工作分支发起 Pull Request。报告解析或检索问题时，请附复现步骤、实际输出和预期结果。提交前请排除本机的 `library.env`、PDF、`store/`、`library/`、`catalog/` 和模型文件。

<p align="right"><a href="#readme-top">回到顶部</a></p>

## 许可证

本项目采用 [MIT 许可证][license-url]。

<p align="right"><a href="#readme-top">回到顶部</a></p>

## 联系方式

维护者：徐亮（[电子邮件][email]）。项目讨论和问题跟踪见[私有仓库][repo]。

<p align="right"><a href="#readme-top">回到顶部</a></p>

## 致谢

PDF 解析使用 [MinerU][mineru]，向量编码和重排使用 BAAI 的 [bge-m3][embed-model] 与 [bge-reranker-v2-m3][rerank-model]。架构图使用 [draw.io][drawio] 绘制（交互版见 [docs/architecture.html](docs/architecture.html)），项目页沿用 [Best-README-Template][template] 的结构。

<p align="right"><a href="#readme-top">回到顶部</a></p>

[python-shield]: https://img.shields.io/badge/python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white
[python-url]: https://www.python.org/
[sqlite-shield]: https://img.shields.io/badge/SQLite-FTS5-003B57?style=for-the-badge&logo=sqlite&logoColor=white
[sqlite-url]: https://www.sqlite.org/fts5.html
[mcp-shield]: https://img.shields.io/badge/MCP-stdio-1D4ED8?style=for-the-badge
[mcp-url]: https://modelcontextprotocol.io
[license-shield]: https://img.shields.io/badge/license-MIT-green?style=for-the-badge
[license-url]: LICENSE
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
[drawio]: https://www.drawio.com/
[template]: https://github.com/othneildrew/Best-README-Template
