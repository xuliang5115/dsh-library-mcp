# MathType 公式工具（dsh-library-mcp 内置）

把 LaTeX 占位符写成 **真正的 MathType OLE 公式对象**（`ProgID="Equation.DSMT4"`，Word 里双击可编辑），不是 Word 原生 OMML，也不是图片。原实现来自作者此前的 `mathtype-kit` / `dsh-mathtype` 工作，现在收进 `dsh-library-mcp`，既可作为 MCP 工具调用，也可直接命令行使用。

## 在 MCP 里用

`library` MCP 服务新增了一个 `mathtype` 工具（`tools/knowledge_mcp.py` → `tools/mathtype_tool.py`），无需再单独配置一个 MCP 服务器。

### 动作

| action | 作用 | 是否启动 Word |
|---|---|---|
| `env` | 检查 MathType、Word、SDK、Python 依赖是否就绪 | 只做 COM 探测 |
| `convert` | 把已有 `.docx` 中的 LaTeX 占位符替换成 MathType OLE | 是（`dry_run: true` 时否） |
| `build` | Markdown → 带 MathType 公式的 `.docx`（默认同时导出 PDF） | 是 |
| `status` | 查询后台任务；不传 `job_id` 时列出最近 10 个任务 | 否 |

`convert` / `build` 是长任务（Word 自动化可能数分钟），会在后台运行：
- 工具先等待 `wait_seconds`（默认 20，最多 45 秒）；
- 没完成就返回 `job_id`，继续用 `action="status", job_id="..."` 轮询；
- 任务记录与日志在 `<library root>/catalog/mathtype-jobs/<job_id>/`（`job.json`、`run.log`、报告 JSON）。
- 实际开始前请关闭 Word 和 MathType（工具会检查并拒绝启动，避免关掉你正在编辑的 Word 文档）；`build` 需要 Pandoc 3.x。

### 示例调用（MCP）

```json
{"action": "env"}
```
```json
{"action": "convert", "docx": "D:\\输出\\report.docx", "output": "D:\\输出\\report-MathType.docx", "size": "10.5"}
```
```json
{"action": "build", "markdown": "D:\\输出\\report.md", "out_dir": "D:\\输出", "size": "12"}
```
```json
{"action": "status", "job_id": "mt-20261219-...", "wait_seconds": 30}
```
```json
{"action": "convert", "docx": "D:\\输出\\report.docx", "dry_run": true}
```

### convert 的占位符写法

在 `.docx` 中每个公式单独占一个段落：

- `\[a=b\]` — 居中显示公式，无编号
- `\[a=b\tag{7}\]` — 保留编号 `(7)` / `SEQ` 域 / 书签
- `$a=b$` — 行内公式占位段落

转换会保留书签、`SEQ` 域、表格、图片、样式；`verify_docx.py` 会检查 `Equation.DSMT4`、CFB/`Equation Native`、关系引用、残留 LaTeX 等。

### build 的 Markdown 写法

在 `build` 模式里写 `\\[ ... \\]`（双反斜杠，前后空行），不要写 `\tag{}`——编号由 `postprocess_eq.py` 自动加。行内变量用普通斜体。模板为 `templates/reference-cn-custom.docx`（仿宋_GB2312 + Times New Roman，小四，固定 24 磅；公式段落被设为单倍行距，避免分式被裁）。详细技术说明见同目录 `SKILL.md` 和 `scripts/references/`。

## 直接命令行使用（不经过 MCP）

```powershell
cd D:\backpack\dsh-library-mcp
$py = "$env:USERPROFILE\.conda\envs\torch_env\python.exe"

# 1) 自检，最后一行应是 READY
& $py -X utf8 -B tools\mathtype\scripts\mt_env.py

# 2) 验收：生成 6 个带 SEQ 域的公式，再转换与校验（约 2 分钟）
& $py -X utf8 -B tools\mathtype\scripts\make_fixture.py -o scratch\fixture.docx -f
& $py -X utf8 -B tools\mathtype\scripts\convert_docx.py scratch\fixture.docx -o scratch\fixture-mt.docx --size 10.5
& $py -X utf8 -B tools\mathtype\scripts\verify_docx.py scratch\fixture.docx scratch\fixture-mt.docx --expect 6

# 3) Markdown → MathType docx + PDF（默认模板）
& $py -X utf8 -B tools\mathtype\build.py tools\mathtype\examples\demo.md --out-dir scratch\demo
```

`convert_docx.py` 的完整参数（`--align`、`--overrides`、`--report` 等）见 `python tools\mathtype\scripts\convert_docx.py --help`。

## 新设备前置条件

| 组件 | 要求 |
|---|---|
| 操作系统 | Windows 10/11（COM + OLE；没有 macOS/Linux 方案） |
| MathType | MathType 7 桌面版**完整安装**（不是只有字体；需要 `System\<arch>\MT6.dll`） |
| Microsoft Word | 桌面版 Word 2016/2019/2021/365（不能是 Viewer/LibreOffice/WPS） |
| Python | 3.10+，位数与 `MT6.dll` 一致（64 位 Python ↔ `System\64\MT6.dll`）；依赖见 `requirements.txt` |
| Pandoc | 仅 `build` 需要；3.x，`PANDOC` 环境变量可覆盖路径 |
| Python 包 | `pywin32`, `lxml`, `python-docx`, `Pillow`, `PyMuPDF`（库检索另需 `numpy`） |

```powershell
# 在你在用的 Python 环境里
python -m pip install -r tools\mathtype\requirements.txt
```

首次配置完成用 `action="env"` 或 `scripts\mt_env.py` 检查；`READY` 后再跑 `make_fixture.py` 验收。

## 安全说明

- 转换通过 Word COM 操作文档；本实现开始前会拒绝在 Word/MathType 已运行时启动任务，不会主动去杀用户进程。若转换过程中 Word 崩溃，`word_session.py` 的恢复逻辑可能 `taskkill` 同名进程（沿用原套件），所以请先保存并关闭其他 Word 文档。
- 只处理 `.docx` / `.md`，不要对已在 Word 中打开的文档执行转换。
- 原 `mathtype-kit` 的 `build.ps1` 会无条件 `Stop-Process WINWORD, MathType`；本仓的 `build.py` 不这么做，改用上述“运行中则拒绝”的保护。
