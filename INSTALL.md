# 安装

写给 Agent 照着做，每一步都有检查点。检查不通过就查末尾的排错表，不要自己发明绕路。

装完会有三样东西：一个装 PDF 和索引的库目录、一个用 stdio 提供六个文献工具加 `mathtype` 的 MCP 服务、一个能调它的客户端。**换新设备或整套重配**另见 [docs/new-machine-setup.md](docs/new-machine-setup.md)。

## 0 · 依赖

| 需要 | 为什么 | 怎么查 |
|---|---|---|
| Python 3.10+ **或** [uv](https://docs.astral.sh/uv/) | 跑工具，uv 还会顺带取解释器 | `python --version` / `uv --version` |
| 一个库目录 | 放 PDF、解析产物和索引 | — |
| 可选的 GPU 机器 | MinerU 把 PDF 变成页块 | 只有要投递 PDF 时才需要 |
| 可选的 4.4 GB 显存或 CPU | bge-m3 与重排模型 | 只有要语义检索时才需要 |
| 可选的 DeepSeek Harness 0.3+ | 用官方 Connectors 接入；也可以换任意 MCP 客户端 | — |
| 可选的 MathType 7 桌面版 + Microsoft Word 桌面版 + Pandoc 3.x | 只有用 `mathtype` 工具才需要 | `python tools/mathtype/scripts/mt_env.py`（最后一行应为 `READY`） |

其余都是标准库。向量要 `numpy`，页几何要 `pymupdf`，两者在 `knowledge.py` 里用 PEP 723 声明，`uv run` 会按需装。MathType 工具的 Python 依赖（`pywin32`、`lxml`、`python-docx`、`Pillow`、`PyMuPDF`）在 [tools/mathtype/requirements.txt](tools/mathtype/requirements.txt)。

## 1 · 取代码

```bash
ssh -T git@github.com          # 期望回 Hi <user>! You've successfully authenticated
git clone git@github.com:xuliang5115/dsh-library-mcp.git
cd dsh-library-mcp
```

第一行若回 `Permission denied (publickey)`，说明这把钥匙没登记在这个账号下：把**公钥**加到 GitHub → Settings → SSH keys → **Authentication key**，不是 Signing key。加密私钥需要 agent 代签，构建机上用无口令的 ed25519 更省事。

直接拷目录也一样。**代码和库要分开**：仓库是代码，库是数据，只有库需要备份。

> 仓库已设为**私有**（仅个人使用）：匿名访问返回 404。没配 SSH 时，用 `gh auth login` 后 `gh repo clone xuliang5115/dsh-library-mcp`，或登录 GitHub 网页后 Code → Download ZIP；HTTPS 克隆需 Personal Access Token / Git Credential Manager。完整换机清单与 Connectors 注意事项见 [docs/new-machine-setup.md](docs/new-machine-setup.md)。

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

**前置插件。** 不需要第三方 MCP 管理器。DeepSeek Harness 0.3+ 用官方 **Connectors** 新增、编辑、测试、开关自定义 MCP；其他客户端什么都不用装，直接说 stdio。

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

**DeepSeek Harness 0.3+（官方 Connectors）：**

1. 打开 **插件 → Connectors**（连接器）。这是官方实验 bundle；本机 profile 若没有该页，先在插件页启用 `@deepseek-ai/dsh-client-ui-connectors`。
2. 点 **Add MCP server**（添加 MCP 服务器）：名称 `library`，传输 `stdio`，命令填 Python 解释器绝对路径，参数逐项填 `-X`、`utf8`、`-B`、`<checkout>\tools\knowledge_mcp.py`，工作目录填库根目录。
3. 环境变量填 `LIBRARY_ROOT=<库根>`、`LIBRARY_DB=<库根>\catalog\knowledge.sqlite3`、`LIBRARY_SOURCE=<原始 PDF 目录>`。没有密钥；保存后点 **测试连接**，应显示 7 个工具（6 个文献工具 + `mathtype`）。
4. 保存后它是 profile patch 里的 `mcp-server-library` 行（`@deepseek-ai/dsh-mcp-manager/server`），以后在 Connectors 的自定义服务器区管理。

> **配置 Connectors 的注意事项**（仓库已设为私有；名称固定 `library`；必须用绝对路径；测试应显示 7 个工具；改代码或 env 后要重启 MCP 进程；旧 `dsh-mcp-tools` / `@local/dsh-library-mcp` 不要再装）见 [docs/new-machine-setup.md#connector-notes](docs/new-machine-setup.md#connector-notes)。

也可以直接写 profile 的 `cordis.patch.yml`（适合脚本或无 UI 环境）：

```yaml
- insert:
    - id: mcp-server-library
      name: "@deepseek-ai/dsh-mcp-manager/server"
      config:
        serverName: library
        transport: stdio
        command: 'C:\path\to\python.exe'
        args: ['-X', 'utf8', '-B', 'C:\path\to\dsh-library-mcp\tools\knowledge_mcp.py']
        cwd: 'D:\path\to\library'
        env:
          LIBRARY_ROOT: 'D:\path\to\library'
          LIBRARY_DB: 'D:\path\to\library\catalog\knowledge.sqlite3'
          LIBRARY_SOURCE: 'D:\path\to\pdfs'
```

旧版 DeepSeek Harness 0.2.x 仍可用渲染脚本生成静态 bundle：`pwsh -File tools/install-library-mcp.ps1`，再 `plugin_manager action=install_bundle target="file:<checkout>/dsh/library-mcp"`。0.3+ 不要再用它：旧 bundle 把 `@deepseek-ai/dsh-mcp-client` 固定在 0.2.x，会被 0.3 的兼容检查禁用。

**加上公式工具（可选）：** `tools/t2w_mcp.py` 是第二个服务，把 t2w 的公式 CLI 暴露成 `t2w_tools` / `t2w_generate` / `t2w_check` / `t2w_describe`。在 Connectors 里同样添加一个名为 `t2w` 的自定义 MCP 服务器：解释器同 `library`，参数最后一项换成 `<checkout>\tools\t2w_mcp.py`，环境变量设 `T2W_ROOT`、`T2W_EXE`、`T2W_PYTHON`。没有 `dist\cli\t2w.exe` 时服务改用 `python -m t2w`，需要该解释器装有 `python-docx`、`lxml`、`Pillow`、`olefile`。任意 MCP 客户端手写配置的写法见 README「顺手把公式也接上」。

**MathType 公式工具（可选，已并入 `library` 服务）：** 不需要另配 MCP 服务器。装好 MathType 7、Word 桌面版与 `pip install -r tools\mathtype\requirements.txt`（`build` 还要 Pandoc 3.x）后，在会话里调用 `mathtype` 工具：`action="env"` 自检，`action="convert"` 把 `.docx` 的 LaTeX 占位符换成真正的 MathType OLE 对象，`action="build"` 从 Markdown 生成带 MathType 公式的 docx + PDF。后台任务用 `action="status"` 轮询。细节与示例见 [tools/mathtype/README.md](tools/mathtype/README.md)。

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
| 作业 `done` 但 `quality` 是 `unchecked` | 视觉复核端点不可达（默认取 ML 主机的 8888 端口） | 启动视觉模型服务并设 `LIBRARY_VLM_URLS`；只需检索时也可设 `LIBRARY_GATE=off` |
| 想重新入一篇但报 `already-parsed` | SHA-256 命中 | 删掉对应的 `store/<…>` 再投 |
| `page` 里中文乱码 | 源 PDF 字体编码问题 | `tools/textrepair.py report/apply` |

## 9 · 卸载

从客户端删掉那条配置，再删代码目录。库目录是自包含的：删掉它就删掉了索引和解析产物，原始 PDF 不受影响。

[![](https://img.shields.io/badge/powered_by-dsh-4D6BFE?style=flat-square&logo=deepseek&logoColor=white)](https://github.com/deepseek-ai/deepseek-harness)
