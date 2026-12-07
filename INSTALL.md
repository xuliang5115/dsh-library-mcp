# 安装

写给 Agent 照着做，每一步都有检查点。检查不通过就查末尾的排错表，不要自己发明绕路。

装完会有三样东西：一个装 PDF 和索引的库目录、一个用 stdio 提供六个工具的 MCP 服务、一个能调它的客户端。

## 0 · 依赖

| 需要 | 为什么 | 怎么查 |
|---|---|---|
| Python 3.10+ **或** [uv](https://docs.astral.sh/uv/) | 跑工具，uv 还会顺带取解释器 | `python --version` / `uv --version` |
| 一个库目录 | 放 PDF、解析产物和索引 | — |
| 可选的 GPU 机器 | MinerU 把 PDF 变成页块 | 只有要投递 PDF 时才需要 |
| 可选的 4.4 GB 显存或 CPU | bge-m3 与重排模型 | 只有要语义检索时才需要 |
| 可选的 DeepSeek Harness | 一键 bundle，也可以换任意 MCP 客户端 | — |

其余都是标准库。向量要 `numpy`，页几何要 `pymupdf`，两者在 `knowledge.py` 里用 PEP 723 声明，`uv run` 会按需装。

## 1 · 取代码

```bash
ssh -T git@github.com          # 期望回 Hi <user>! You've successfully authenticated
git clone git@github.com:xuliang5115/dsh-library-mcp.git
cd dsh-library-mcp
```

第一行若回 `Permission denied (publickey)`，说明这把钥匙没登记在这个账号下：把**公钥**加到 GitHub → Settings → SSH keys → **Authentication key**，不是 Signing key。加密私钥需要 agent 代签，构建机上用无口令的 ed25519 更省事。

直接拷目录也一样。**代码和库要分开**：仓库是代码，库是数据，只有库需要备份。

## 2 · 配一次

在 `tools/` 旁建 `library.env`，该文件不进 git：

```ini
LIBRARY_ROOT=/path/to/library
LIBRARY_DB=/path/to/library/catalog/knowledge.sqlite3
LIBRARY_SOURCE=/path/to/pdfs            # 统计"还没入库"时扫描这里
LIBRARY_ML_URLS=http://127.0.0.1:8077   # 可选，逗号分隔
```

环境变量优先于这个文件，`$LIBRARY_CONFIG` 可以指向别处。路径都可以不写，默认就是仓库自己。全部键见 `tools/library.env.example`。

```powershell
# Windows
Copy-Item tools\library.env.example library.env
notepad library.env
```

## 3 · 建索引

```bash
uv run tools/knowledge.py rebuild
uv run tools/knowledge.py doctor
```

`doctor` 应给出 `database_exists: true`、`coverage.documents` 等于你的文档数、`search_mode: bm25`，模型服务起来后才会变 `hybrid`。用现成 Python 时换成 `python -X utf8 -B tools/knowledge.py rebuild`。

## 4 · 加文献

```bash
uv run tools/ingest.py ~/papers --dry-run     # 先看会做什么
uv run tools/ingest.py ~/papers               # 算 SHA-256、复制进 inbox/、入队
```

`ingest` 会跳过已解析或已登记的文件。解析本身是可选的流水线，见 [docs/pipeline.md](docs/pipeline.md)：GPU 上的 worker 把 `inbox/*.pdf` 变成 `store/<ab>/<cd>/<sha256>/`，里面是 `markdown.md`、`structured_content.json` 和 `images/`。没有流水线也可以手写这几个文件，`rebuild` 一样能索引。

## 5 · 可选：语义检索

```bash
uv run tools/fetch_models.py     # 从 ModelScope 下 bge-m3 与 bge-reranker-v2-m3，约 4.4 GB
uv run tools/ml_service.py       # FastAPI，:8077，fp16
uv run tools/knowledge.py embed  # 每个文本块一条向量
uv run tools/knowledge.py doctor # search_mode 应变 hybrid
```

机器上没有 `torch` 时，把服务跑在另一台机器上，用 `LIBRARY_ML_URLS` 指过去。服务不可达时客户端自动退回 BM25，并在 `mode` 里写 `bm25`。

## 6 · 接客户端

**前置插件。** 严格来说没有必须装的。DeepSeek Harness 自带 MCP 客户端；唯一可选的附加是 `dsh-mcp-tools`，它在设置页管理服务器与工具、保存前能测连接。可在应用的市场里装，或 `dshm_install id=dsh-mcp-tools`。其他客户端什么都不用装，直接说 stdio。

**任意 MCP 客户端：**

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

**DeepSeek Harness：** 先渲染本机配置，再装 bundle。

```powershell
pwsh -File tools/install-library-mcp.ps1
# plugin_manager action=install_bundle target="file:<checkout>/dsh/library-mcp"
```

**DeepSeek Harness 配 `dsh-mcp-tools`：** 设置 → MCP → 添加服务器 → 传输 `stdio`，命令 `uv`，参数 `run --quiet --directory <checkout> tools/knowledge_mcp.py`，工作目录留空。保存前点「测试连接」，应报六个工具。

**加上公式工具（可选）：** 同一个 bundle 里还有第二个服务 `t2w`，把 t2w 的公式 CLI 暴露成 `t2w_tools` / `t2w_generate` / `t2w_check` / `t2w_describe`。渲染配置时指一下 t2w 的检出目录：

```powershell
pwsh -File tools/install-library-mcp.ps1 -T2wRoot D:\path\to\t2w
```

也可以用环境变量 `T2W_ROOT`（或写进 `library.env`）。没有 `dist\cli\t2w.exe` 时服务改用 `python -m t2w`，需要该解释器装有 `python-docx`、`lxml`、`Pillow`、`olefile`。任意 MCP 客户端手写配置的写法见 README「顺手把公式也接上」。

## 7 · 验收

| 检查 | 期望 |
|---|---|
| `doctor` | `database_exists true`，coverage 数字对得上，模式正确 |
| MCP `list_documents` | 每篇文档，外加 `coverage.pdfs_on_disk` |
| MCP `search "某主题"` | 带 `mode` 的页块，含 `pdf_page` |
| 对一句你确定存在的原话调 `verify` | `exact`，页码正确 |
| 对同一页调 `page` | 该页正文与 LaTeX |
| MCP `t2w_tools` | 返回 t2w 的输入 schema 与命令表 |

只有 `verify` 判 `exact` 的引文才可信。`partial` 与 `moved` 说明引文或页码不对，`missing` 说明这句不在库里。

## 8 · 排错

| 现象 | 原因 | 处理 |
|---|---|---|
| `doctor` 报 `database_exists false` | `LIBRARY_ROOT` / `LIBRARY_DB` 不对 | 改 `library.env` 后重跑 `rebuild` |
| `mode` 一直是 `bm25` | 没有向量，或服务没起 | `embed`，或启动 `ml_service.py` |
| 客户端显示 0 个工具 | 服务启动即退出 | 手动跑那条命令看 stderr |
| 第一次 `uv run` 要等约 40 秒 | 在下解释器和轮子 | 先跑一次预热，再接客户端 |
| `verify` 返回 `partial` | 引文与库内文本不一致 | 按原文逐字引，或先用 `search` |
| 想重新入一篇但报 `already-parsed` | SHA-256 命中 | 删掉对应的 `store/<…>` 再投 |
| `page` 里中文乱码 | 源 PDF 字体编码问题 | `tools/textrepair.py report/apply` |

## 9 · 卸载

从客户端删掉那条配置，再删代码目录。库目录是自包含的：删掉它就删掉了索引和解析产物，原始 PDF 不受影响。

[![](https://img.shields.io/badge/powered_by-dsh-4D6BFE?style=flat-square&logo=deepseek&logoColor=white)](https://github.com/deepseek-ai/deepseek-harness)
