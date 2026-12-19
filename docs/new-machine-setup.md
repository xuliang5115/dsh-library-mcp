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

仓库已设为**私有**（仅个人使用），匿名访问会 404；克隆或用浏览器下载 ZIP 都需要有权限的 GitHub 账号授权。推荐使用 SSH（或先 `gh auth login` 再 `gh repo clone`）：

```powershell
cd D:\backpack
gh repo clone xuliang5115/dsh-library-mcp
# 或者：git clone git@github.com:xuliang5115/dsh-library-mcp.git
cd dsh-library-mcp
```

- 没有配 SSH 时：在 GitHub 网页登录后 → 仓库 → Code → Download ZIP；或 HTTPS clone 时用 Personal Access Token / Git Credential Manager。
- 不要下载带 `store/`、`library/`、`catalog/` 的旧数据到仓库里，数据目录应独立。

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

<a id="connector-notes"></a>
### 配置 Connectors 的注意事项

- **入口与版本**：DeepSeek Harness 0.3+ 的官方 Connectors 目前是实验 bundle `@deepseek-ai/dsh-client-ui-connectors`；没有 Connectors 页时先在插件页启用它，必要时重启 DSH。不要再装/启用 `dsh-mcp-tools` 或旧的 `@local/dsh-library-mcp` bundle：旧的静态 `@deepseek-ai/dsh-mcp-client` 固定在 0.2.x，0.3+ 会被兼容检查禁用，残留的同名行也不要保留。
- **服务器名固定 `library`**：工具前缀是 `mcp__library__*`，现有技能和 `AGENTS.md` 都按这个名字调用；换名会变成 `mcp__<name>__*`，必须同步修改所有说明。
- **stdio 字段**：
  - 命令必须是**绝对路径**的 Python 解释器（venv 用 `.venv\Scripts\python.exe`），且装好了 `numpy` 和 `tools\mathtype\requirements.txt`；不要只填 `python` 让 DSH 去猜 PATH。
  - 参数是四个独立值：`-X`、`utf8`、`-B`、`<repo>\tools\knowledge_mcp.py`；不要把它们拼成一个字符串。
  - 工作目录填 `LIBRARY_ROOT`；环境变量 `LIBRARY_ROOT`、`LIBRARY_DB`、`LIBRARY_SOURCE` 用绝对路径；可选 `LIBRARY_ML_URLS`、`LIBRARY_MATHTYPE_JOBS`。
  - Connectors 里的环境变量**优先于**仓库根 `library.env`；两处只留一处为真源（或保持一致），避免“测试时 A 配置、Agent 跑 B 配置”。
  - 手写 YAML 时用单引号包 Windows 路径（反斜杠不用转义）；行 id 用 `mcp-server-library`、`serverName: library`；不要同时在别处（另一行、旧 bundle、`servers:` 字典）再声明一个 `library`。
- **测试连接**：保存后应显示 **7 个工具**。只有 6 个 → 跑的是旧代码或旧 MCP 进程；0 个 → 先手动跑 `python -X utf8 -B <repo>\tools\knowledge_mcp.py` 看 stderr，并跑 `tools\knowledge.py doctor`、`mathtype action="env"` 排查依赖/路径。
- **改代码或配置后要重启 MCP 进程**：`library` 是 stdio 子进程，不会因改了 `knowledge_mcp.py`、`library.env`、MathType 脚本或环境变量而自动重载。改完后在 Connectors 里把该服务器关闭再打开、修改该行配置触发重建，或重启 DSH；只刷新页面不够。
- **MathType 不另建服务器**：`mathtype` 已并入 `library`，不要再为它添加第二个 `library` 或重复 MCP；需要独立公式生成时才加 `t2w`（独立服务器，名 `t2w`，`T2W_*`）。
- **工具调用超时**：`mathtype` 单次调用最多等 45 秒；DSH 默认工具超时通常够用，本机 profile 行配置为 `toolCallTimeoutMs: 120000`。任务未完成时用 `action="status"` 轮询，不是失败。
- **私有仓库与数据分开**：`library.env` 被 `.gitignore` 排除，不要提交；PDF、索引、`catalog\mathtype-jobs\` 都在库目录，不在仓库里。换设备时仓库拉代码，库目录另拷或重建。
- **其他 MCP 客户端**：通用 `mcpServers.library` 块同样用绝对路径 Python + `-X utf8 -B <repo>\tools\knowledge_mcp.py` + `LIBRARY_*`，行为与 Connectors 一致。

## 6 · 接上后验收

在任意会话里依次让 Agent 调：

- `list_documents` → 有 `coverage`，文档数/页数与库一致；
- `search` → 返回带 `mode` 的命中（服务不可达时是 `bm25`，不是错误）；
- `verify` → 对一句确定存在的原话返回 `exact`；
- `mathtype` `{action:"env"}` → `ready: true`；
- 需要时 `mathtype` `{action:"build", markdown:"...\\demo.md", out_dir:"..."}` → 返回 `job_id`，再用 `action:"status"` 轮询到 `state:"done"`（或 `run.log` 看原因）。
- `mathtype` 的 `convert` / `build` 实际开始前要关闭 Word/MathType；每次任务结束工具只清理自己创建的隐藏自动化进程，不会动你正在编辑的 Word。

## 7 · 不在插件里按名安装，也不发布 npm

本项目只给自己用，**不走 npm 发布，也不做可在 Plugins 里输入 `dsh-library-mcp` 一键安装的 DSH 插件**。原因与边界：

- `dsh-library-mcp` 是 GitHub 仓库 + Python MCP 服务，不是 npm 上的 DSH bundle；仓库根目录也没有 `dsh.bundle` manifest（只有 `dsh/library-mcp` 这个 0.2.x 旧静态 bundle，0.3+ 会被兼容检查禁用）。
- DSH 的 **Plugins → Add plugin** 输入裸名会按 npm 包名查找；`npm view dsh-library-mcp` 是 404，所以输入 `dsh-library-mcp` 装不上，以后也**不要**这样装。
- 换设备请从 GitHub 取代码：`gh repo clone`、`git clone`，或登录 GitHub 后 Code → Download ZIP；然后按第 2–5 步装 Python 依赖、迁移库目录、用官方 Connectors 接入。**仓库已设为私有**，克隆或下载 ZIP 需要你的 GitHub 账号授权，匿名访问 404。
- 不需要安装 `dsh-mathtype` 插件，也不需要旧 `dsh-mcp-tools`；MathType 已是 `library` 的第 7 个工具，只靠第 5 步的 Connectors 配置即可。
- **Python 环境、MathType 7、Word、Pandoc 不会被 DSH 或 GitHub 自动安装**，第 2–4 步仍然要做；`library.env` 也不在仓库里。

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
