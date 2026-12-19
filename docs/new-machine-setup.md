# 换新设备：dsh-library-mcp 完整重配清单

这份清单面向 **Windows 10/11 + DeepSeek Harness 0.3+**。目标是换机器后重新得到：本地文献库检索（`library` MCP 的 6 个文献工具）+ MathType 公式/报告构建（同一个 MCP 的 `mathtype` 工具）。代码在 GitHub，文献库数据不在 git 里，需要单独迁移或重建。

## 0 · 前置条件

| 组件 | 何时需要 | 检查方式 |
|---|---|---|
| Windows 10/11 | 全部；MathType 的 COM/OLE 只有 Windows 方案 | — |
| DeepSeek Harness ≥ 0.3（当前 0.3.0-rc.x） | 用图形界面管理 MCP | 关于页 / 运行版本 |
| Git（可选） | 克隆仓库；也可以下载 ZIP | `git --version` |
| Python 3.10+（建议 3.11，64 位） | 全部 MCP 工具 | `python --version` |
| `numpy`、`pymupdf` | 文献检索/页面读取 | `python -c "import numpy, fitz"` |
| MathType 7 桌面版（**完整安装**，不是只有字体） | 仅 `mathtype` 工具 | `python tools\mathtype\scripts\mt_env.py` |
| Microsoft Word 桌面版（2016/2019/2021/365） | 仅 `mathtype` 工具（COM 自动化/OLE） | 同上 |
| Pandoc 3.x | 仅 `mathtype` 的 `build`（Markdown → docx + PDF） | `pandoc --version` |
| `pywin32`、`lxml`、`python-docx`、`Pillow`、`PyMuPDF` | 仅 `mathtype` 工具 | 同上 |

可选项：bge-m3 语义检索服务（`LIBRARY_ML_URLS`，不可达时自动退回 BM25）、GB10/MinerU 解析队列（只影响投递新 PDF）、视觉质量门禁（`LIBRARY_VLM_URLS`）。

## 1 · 取代码

仓库是公开的，HTTPS 即可：

```powershell
cd D:\backpack
git clone https://github.com/xuliang5115/dsh-library-mcp.git
cd dsh-library-mcp
```

（也可以 GitHub → Code → Download ZIP 解压；不要下载带 `store/`、`library/`、`catalog/` 的旧数据到仓库里，数据目录应独立。）

## 2 · 准备 Python 环境

用现有 conda 环境或新建 venv，**同一个解释器**用于 MCP 服务和 MathType 工具。例如新建 venv：

```powershell
cd D:\backpack\dsh-library-mcp
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install numpy -r tools\mathtype\requirements.txt
```

> Python 位数要与 MathType 的 SDK DLL 一致：`System\64\MT6.dll` 对应 64 位 Python。`mt_env.py` 会检查。

如果不用 MathType，至少装 `numpy pymupdf`。

## 3 · 文献库数据与 `library.env`

**代码和库分开。** 库目录是一个独立文件夹，里面是 `store/`、`library/`、`catalog/`、`inbox/` 等。换机器有两种做法：

1. **整库迁移**（最省事）：把旧机器的库目录（例如 `D:\文档\文献库`）复制到新机器任意位置，保留 `catalog\knowledge.sqlite3`、`catalog\gb10-queue\`、`store\`、`library\`。原始 PDF 目录（`LIBRARY_SOURCE`）若也要迁移，单独放好。
2. **重建**：只有原始 PDF 时，按 [INSTALL.md](../INSTALL.md) 的「建索引」「加文献」重建；需要 MinerU/队列时再配。

在 **仓库根目录** 建 `library.env`（从 `tools\library.env.example` 复制，**不要提交**）：

```ini
LIBRARY_ROOT=D:\文档\文献库
LIBRARY_DB=D:\文档\文献库\catalog\knowledge.sqlite3
LIBRARY_SOURCE=D:\研究文献
LIBRARY_PYTHON=D:\backpack\dsh-library-mcp\.venv\Scripts\python.exe
# 可选：语义检索服务（不可达时自动退回 BM25）
LIBRARY_ML_URLS=http://100.104.184.64:8077,http://127.0.0.1:8077
# 可选：新机器若要投递 PDF 到解析队列
LIBRARY_GB10_SSH=user@host
LIBRARY_REMOTE_ROOT=papers/gb10-inbox
LIBRARY_SSH_KEY=C:\Users\<you>\.ssh\your_key
LIBRARY_SSH_KNOWN_HOSTS=C:\Users\<you>\.ssh\known_hosts
```

最少需要 `LIBRARY_ROOT`、`LIBRARY_DB`、`LIBRARY_SOURCE`；其余按需。新手最容易踩的坑是 `library.env` 放在 `tools\` 里——它应放在**仓库根**。

## 4 · 本机自检

```powershell
$py = "D:\backpack\dsh-library-mcp\.venv\Scripts\python.exe"   # 换成你的解释器

& $py -X utf8 -B tools\knowledge.py doctor
# 期望：database_exists true；coverage 数字与你迁移的库一致；search_mode 为 hybrid 或 bm25

& $py -X utf8 -B tools\mathtype\scripts\mt_env.py
# 用 MathType 时：最后一行 READY；否则按打印的 problems 修
```

需要 MathType 时再做一次 6 公式验收（约 2 分钟；先关闭 Word/MathType）：

```powershell
& $py -X utf8 -B tools\mathtype\scripts\make_fixture.py -o scratch\fixture.docx -f
& $py -X utf8 -B tools\mathtype\scripts\convert_docx.py scratch\fixture.docx -o scratch\fixture-mt.docx --size 10.5
& $py -X utf8 -B tools\mathtype\scripts\verify_docx.py scratch\fixture.docx scratch\fixture-mt.docx --expect 6
```

## 5 · 在 DeepSeek Harness 里接入（官方 Connectors，推荐）

1. 打开 DSH 桌面版 → **插件 → Connectors（连接器）**。Connectors 是官方实验 bundle；如果侧栏没有该页，先在插件页启用 `@deepseek-ai/dsh-client-ui-connectors`，必要时重启 DSH。
2. 点 **添加 MCP 服务器**：名称 `library`，传输 `stdio`。
3. 按下表填写：

| 字段 | 值 |
|---|---|
| 名称 | `library` |
| 传输 | `stdio` |
| 命令 | `D:\backpack\dsh-library-mcp\.venv\Scripts\python.exe`（你的 Python 绝对路径） |
| 参数 | 逐行填 `-X`、`utf8`、`-B`、`D:\backpack\dsh-library-mcp\tools\knowledge_mcp.py` |
| 工作目录 | `D:\文档\文献库`（你的 `LIBRARY_ROOT`） |
| 环境变量 | `LIBRARY_ROOT=D:\文档\文献库`；`LIBRARY_DB=D:\文档\文献库\catalog\knowledge.sqlite3`；`LIBRARY_SOURCE=D:\研究文献` |

4. 保存后点 **测试连接**：现在应显示 **7 个工具**（`list_documents`、`search`、`page`、`brief`、`verify`、`ingest`、`mathtype`）。不要求再装 `dsh-mcp-tools` 或旧的 `@local/dsh-library-mcp` bundle。
5. 也可以直接写 profile 的 `cordis.patch.yml`（脚本化/无界面时）；示例见 [INSTALL.md](../INSTALL.md) 的「DeepSeek Harness 0.3+（官方 Connectors）」。
6. 可选：`t2w` 作为**第二个**自定义 MCP 服务器添加（`tools\t2w_mcp.py`，环境变量 `T2W_*`），与 MathType 工具互不影响；不用就不加。

## 6 · 接上后验收

在任意会话里依次让 Agent 调：

- `list_documents` → 有 `coverage`，文档数/页数与库一致；
- `search` → 返回带 `mode` 的命中（服务不可达时是 `bm25`，不是错误）；
- `verify` → 对一句确定存在的原话返回 `exact`；
- `mathtype` `{action:"env"}` → `ready: true`；
- 需要时 `mathtype` `{action:"build", markdown:"...\\demo.md", out_dir:"..."}` → 返回 `job_id`，再用 `action:"status"` 轮询到 `state:"done"`（或 `run.log` 看原因）。
- `mathtype` 的 `convert` / `build` 实际开始前要关闭 Word/MathType；每次任务结束工具只清理自己创建的隐藏自动化进程，不会动你正在编辑的 Word。

## 7 · 「在插件里输入 `dsh-library-mcp` 能直接安装吗？」

**当前不行。**  `dsh-library-mcp` 目前是 GitHub 仓库 + Python MCP 服务，不是发布在 npm 上的 DSH 插件包：

- `npm view dsh-library-mcp` 现在是 404（该名字未在 npm 发布）；
- 发布 npm 包需要对应 npm 账号的登录/令牌权限；
- 仓库根目录也没有 `dsh.bundle` manifest（只有 `dsh/library-mcp` 这个 0.2.x 旧静态 bundle，把 `@deepseek-ai/dsh-mcp-client` 固定在 0.2.x，0.3+ 会被兼容检查禁用）。
- DSH 的 **Plugins → Add plugin** 里输入裸名会按 npm 包名查找；找不到就装不上。

所以换设备目前请走上面第 5 步 **官方 Connectors**（约 2 分钟，且不依赖 npm 发布）。

如果以后想做成“插件里输入 `dsh-library-mcp` 一键装”，需要另做两件事：
1. 在仓库里增加真正的 DSH bundle 入口（Host 入口通过 `ctx.mcpManager.register` 启动 `tools/knowledge_mcp.py`，或提供一个配置面板/安装器），并声明 DSH 版本兼容；
2. 用有发布权限的 npm 账号执行 `npm publish --access public`（或改为 GitHub 安装地址 / 本地目录安装）。

即使做成插件，**Python 环境、MathType 7、Word、Pandoc 仍不会被 npm 自动安装**，仍然要执行第 2–4 步。需要的话可以把“DSH bundle + npm 发布”作为下一项任务单独做。

## 8 · 排错速查

| 现象 | 处理 |
|---|---|
| `database_exists false` | 检查仓库根 `library.env` 的 `LIBRARY_ROOT`/`LIBRARY_DB`；或先跑 `tools/knowledge.py rebuild` |
| Connectors 测试只看到 6 个工具、没有 `mathtype` | 确认 `tools/knowledge_mcp.py` 是当前版本（`SERVER` 1.1.0，含 `mathtype`），且 MCP 进程已重启（改行配置或重启 DSH） |
| `mathtype env` 不是 READY | 看 `problems`：MathType 未完整安装/缺 `MT6.dll`、Word 不可用、缺 Python 包、位数不匹配 |
| 任务失败说 Word/MathType 正在运行 | 保存并关闭已打开的 Word 和 MathType，再发起 |
| 任务 `failed` | 看 `<库根>\catalog\mathtype-jobs\<job_id>\run.log` 与 `log_tail`；`convert`/`build` 各自还有报告 JSON |
| `build` 找不到 Pandoc | 安装 Pandoc 3.x，或设环境变量 `PANDOC` 指向 `pandoc.exe` |
| 语义检索一直 `bm25` | `LIBRARY_ML_URLS` 不可达；服务起后重试，或用 `tools/knowledge.py embed` 建向量 |
| 旧机器配置残留 | 新机器不要沿用 `@local/dsh-library-mcp`、`dsh-mcp-tools`；它们不是当前官方 Connectors 所需 |

相关文档：[README](../README.md) · [INSTALL](../INSTALL.md) · [tools/mathtype/README](../tools/mathtype/README.md) · [docs/pipeline](pipeline.md)
