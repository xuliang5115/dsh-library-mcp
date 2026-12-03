<!-- 让 back to top 链接在旧版渲染器里也能用 -->
<a id="readme-top"></a>

[![Python][python-shield]][python-url]
[![SQLite FTS5][sqlite-shield]][sqlite-url]
[![MCP stdio][mcp-shield]][mcp-url]
[![MIT License][license-shield]][license-url]

<br />
<div align="center">
  <h3 align="center">dsh-library-mcp</h3>

  <p align="center">
    让 Agent 读正文所在的那一页，而不是摘要。
    <br />
    <a href="INSTALL.md"><strong>安装指南 »</strong></a>
    <br />
    <br />
    <a href="INSTALL.md">安装</a>
    &middot;
    <a href="AGENTS.md">给 Agent 的说明</a>
    &middot;
    <a href="docs/pipeline.md">解析流水线</a>
    &middot;
    <a href="https://github.com/xuliang5115/dsh-library-mcp/issues">报告问题</a>
  </p>
</div>

<!-- 目录 -->
<details>
  <summary>目录</summary>
  <ol>
    <li>
      <a href="#关于项目">关于项目</a>
      <ul>
        <li><a href="#为什么还要做一个检索工具">为什么还要做一个检索工具</a></li>
        <li><a href="#技术栈">技术栈</a></li>
      </ul>
    </li>
    <li>
      <a href="#快速开始">快速开始</a>
      <ul>
        <li><a href="#前置条件">前置条件</a></li>
        <li><a href="#安装">安装</a></li>
      </ul>
    </li>
    <li>
      <a href="#用法">用法</a>
      <ul>
        <li><a href="#自然语言与工具对照">自然语言与工具对照</a></li>
        <li><a href="#工具">工具</a></li>
        <li><a href="#接入客户端">接入客户端</a></li>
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

<!-- 关于项目 -->
## 关于项目

![dsh-library-mcp 架构](docs/architecture.png)

> 两张图的源文件在 `docs/*.drawio`，生成它们用的声明式描述在 `docs/diagrams/*.spec.yaml`；改图请改 spec 再重新导出 PNG，不要手改 drawio XML。安装流程图见 [INSTALL.md](INSTALL.md)。

把一摞论文、书和自己的笔记指给它。它按页建索引，然后给 Agent 六个工具：找到某个话题在哪里讨论、取一个证据包、读原文那一页，以及**核验一句话是否真在它声称的那一页上**。每个结果都带 `文档ID p页码`，数字和公式能一路回溯到原页。

数据留在本机：一个 SQLite 文件，没有服务端，不上传。语义层是可选的——没有它时自动退回关键词检索（BM25），并且在返回里说明当前模式。

### 为什么还要做一个检索工具

问 Agent「这篇论文对起始场怎么讲」，它会引用摘要；问一个具体数值，它会编一个听起来对的。问题不在知识，而在**证据**：没有便宜的办法去核对一句话是否在第 500 页。

这个服务器让核对变便宜。`verify` 返回 `exact`、`partial`、`moved`（附正确页码）或 `missing`，判断依据是库里存的正文，不是模型记忆。

### 技术栈

* [![Python][python-shield]][python-url]
* [![SQLite][sqlite-shield]][sqlite-url] —— 单文件，FTS5 管关键词召回，旁边一张向量表
* [bge-m3 与 bge-reranker-v2-m3](https://huggingface.co/BAAI/bge-m3) —— 可选向量与重排
* [Model Context Protocol](https://modelcontextprotocol.io) —— stdio，六个工具，不起 HTTP 服务
* DeepSeek Harness —— 可选 bundle，一条命令接好

<p align="right">(<a href="#readme-top">回到顶部</a>)</p>

<!-- 快速开始 -->
## 快速开始

完整、可逐条核对的安装流程在 [INSTALL.md](INSTALL.md)；同一份流程写给编码 Agent 的版本是 [AGENTS.md](AGENTS.md)。下面是精简版。

### 前置条件

* Python 3.10+ **或** [uv](https://docs.astral.sh/uv/)（它替你下解释器）
  ```sh
  uv --version || python --version
  ```
* 一个放库的目录；PDF 仍然是你的
* 可选：一台带 GPU 的机器做解析；约 4.4 GB 显存跑语义层；DeepSeek Harness 用来装 bundle

### 安装

1. 用 SSH 克隆
   ```sh
   git clone git@github.com:xuliang5115/dsh-library-mcp.git
   cd dsh-library-mcp
   ```
2. 在 `tools/` 旁写一份 `library.env`（已被 git 忽略），或从示例复制
   ```sh
   cp tools/library.env.example library.env
   ```
   ```ini
   LIBRARY_ROOT=/path/to/library
   LIBRARY_DB=/path/to/library/catalog/knowledge.sqlite3
   LIBRARY_SOURCE=/path/to/pdfs
   LIBRARY_ML_URLS=http://127.0.0.1:8077
   ```
3. 建索引并体检
   ```sh
   uv run tools/knowledge.py rebuild
   uv run tools/knowledge.py doctor
   ```
4. 加入文献（按 SHA-256 跳过已解析、已登记的）
   ```sh
   uv run tools/ingest.py ~/papers --dry-run
   uv run tools/ingest.py ~/papers
   ```
5. 可选语义层
   ```sh
   uv run tools/fetch_models.py
   uv run tools/ml_service.py
   uv run tools/knowledge.py embed
   ```
6. 接客户端 —— 见[接入客户端](#接入客户端)

<p align="right">(<a href="#readme-top">回到顶部</a>)</p>

<!-- 用法 -->
## 用法

### 自然语言与工具对照

| 你说 | 应答的工具 | 底层实际做了什么 |
|---|---|---|
| 「我这儿有哪些讲抛物方程的？」 | `search` | 页块上的 BM25 + bge-m3 向量，按倒数排名融合，可选交叉编码器重排 |
| 「哪几篇讨论距离相关的噪声？」 | `search`（不传 `document`） | 同上，跨全部文档；每条命中都带 `文档ID p页码` |
| 「给我起始场这个问题的证据」 | `brief` | 挑出最相关的 3 个小节，按预算返回正文、公式与图注 |
| 「第 500 页到底怎么写的？」 | `page` | 把那一页按顺序读成块：正文、LaTeX、带图片路径的题注 |
| 「这句话真在第 150 页吗？」 | `verify` | 对库内块做最长公共子串匹配，返回 `exact` / `partial` / `moved` / `missing` |
| 「把这些 PDF 加进库里」 | `ingest` | 逐份算哈希，已有的跳过，其余复制进 `inbox/` 交给解析器 |
| 「我的目录里还有多少没入库？」 | `list_documents` | `coverage`：库内页数对比源目录里尚未解析的 PDF 数 |
| 「重建索引」/「这台机器配好了吗？」 | `doctor`、`rebuild`（命令行） | 重新扫描 `store/` 与 `library/`，打印根目录、数据库、覆盖率、检索模式、向量数 |
| 「把这本书的章节排出来」 | `bookindex.py index`（命令行） | 用目录与正文标题推出印张页码偏移，生成 `INDEX.md` |
| 「正文写成 `Œ0; s`，应该是 `[0, s]`」 | `textrepair.py report/apply`（命令行） | 每处修正记进 `text-repairs.json`，读取时生效，可整体撤销 |

### 工具

| 工具 | 参数 | 返回 |
|---|---|---|
| `list_documents` | — | 每份文档的页数、阅读索引路径，以及覆盖率 |
| `search` | `query`、`document?`、`limit?`、`mode?`、`rerank?` | 页块：`document, pdf_page, block, kind, section, excerpt, asset` 与分数 |
| `page` | `document`、`pdf_page`、`from_block?`、`count?` | 一页的块序列：正文、公式 LaTeX、带图片路径的题注 |
| `brief` | `document`、`topic`、`budget?` | 最相关的 3 个小节，含正文、公式与图注 |
| `verify` | `document`、`pdf_page`、`quote` | `exact` / `partial` / `moved` / `missing`、分数与命中的原文 |
| `ingest` | `paths`、`dry_run?`、`limit?` | 把 PDF 排进解析队列，已在库的按哈希跳过 |

`document` 是源 PDF 的 SHA-256 前 8 位以上，例如 `aae501c2`。`mode` 取 `hybrid`（默认）、`bm25` 或 `vector`；`rerank` 是交叉编码器重排的条数（0 表示关闭）。

### 接入客户端

没有必须先装的插件：DeepSeek Harness 自带 MCP 客户端，其它客户端只要会说 stdio。`dsh-mcp-tools` 是可选的——它给一个设置页，能按工具开关，也能在保存前先「测试连接」。

**任意 MCP 客户端（stdio）**，六个工具，不起 HTTP 服务：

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

**DeepSeek Harness**：先按本机渲染配置，再装 bundle：

```powershell
pwsh -File tools/install-library-mcp.ps1
# plugin_manager action=install_bundle target="file:<checkout>/dsh/library-mcp"
```

<p align="right">(<a href="#readme-top">回到顶部</a>)</p>

<!-- 配置 -->
## 配置

全部可选。取值顺序是：环境变量 → `<checkout>/library.env` → `<root>/library.env` → 默认值。示例见 [tools/library.env.example](tools/library.env.example)。

| 键 | 含义 |
|---|---|
| `LIBRARY_ROOT` | 库根目录（默认是代码仓库自身） |
| `LIBRARY_DB` | 索引数据库（默认 `<root>/catalog/knowledge.sqlite3`） |
| `LIBRARY_SOURCE` | 用来统计「尚未入库的 PDF」的源目录 |
| `LIBRARY_ML_URLS` | 模型服务地址，逗号分隔 |
| `LIBRARY_MODELS_DIR` | 本地模型目录 |
| `LIBRARY_GB10_SSH`、`LIBRARY_SSH_KEY`、`LIBRARY_SSH_KNOWN_HOSTS`、`LIBRARY_REMOTE_ROOT` | 解析流水线的传输参数 |

解析是另一条可选流水线：[docs/pipeline.md](docs/pipeline.md)。`tools/bookindex.py` 为每本书生成 `INDEX.md`；`tools/textrepair.py` 通过可复核的侧车文件修字体编码造成的乱码。

<p align="right">(<a href="#readme-top">回到顶部</a>)</p>

<!-- 路线图 -->
## 路线图

- [x] 一个 SQLite 索引上的六个 MCP 工具
- [x] 混合检索：BM25 + 向量 + 倒数排名融合 + 交叉编码器重排
- [x] `verify` 给出 `exact` / `partial` / `moved` / `missing`
- [x] 可移植：模板 + 安装脚本、五个环境变量、`doctor` 自检
- [x] 每本书的 `INDEX.md`，含印张与 PDF 页码换算
- [x] 可复核的文本修订，用于字体编码乱码
- [ ] `search` 结果带块级出处（小节 + 页码范围）
- [ ] 面向大库的 `genre` / `collection` 过滤
- [ ] 向量超过约 20 万时，用开关切到 ANN 索引

已知问题与提案见 [issues](https://github.com/xuliang5115/dsh-library-mcp/issues)。

<p align="right">(<a href="#readme-top">回到顶部</a>)</p>

<!-- 参与贡献 -->
## 参与贡献

欢迎贡献。最有用的三类是：解析质量、检索排序、安装路径上的坑。

1. Fork 本仓库
2. 建分支（`git checkout -b feature/AmazingFeature`）
3. 提交（`git commit -m 'Add some AmazingFeature'`）
4. 推送（`git push origin feature/AmazingFeature`）
5. 发 Pull Request

请不要提交 `library.env`、`store/`、`library/`、`catalog/` —— 那些是数据。

<p align="right">(<a href="#readme-top">回到顶部</a>)</p>

<!-- 许可证 -->
## 许可证

MIT 许可证，详见 [LICENSE](LICENSE)。

<p align="right">(<a href="#readme-top">回到顶部</a>)</p>

<!-- 联系方式 -->
## 联系方式

徐亮 — xuliang5115@users.noreply.github.com

项目地址：[https://github.com/xuliang5115/dsh-library-mcp](https://github.com/xuliang5115/dsh-library-mcp)

<p align="right">(<a href="#readme-top">回到顶部</a>)</p>

<!-- 致谢 -->
## 致谢

* [MinerU](https://github.com/opendatalab/MinerU) —— 保留 LaTeX 公式的页块解析
* [BAAI bge-m3](https://huggingface.co/BAAI/bge-m3) 与 [bge-reranker-v2-m3](https://huggingface.co/BAAI/bge-reranker-v2-m3)
* [uv](https://docs.astral.sh/uv/) —— 脚本内联依赖，不用建虚拟环境
* [Best-README-Template](https://github.com/othneildrew/Best-README-Template) —— 本文档的结构取自这里
* [draw.io](https://www.drawio.com/) —— `docs/` 里的两张图

<p align="right">(<a href="#readme-top">回到顶部</a>)</p>

<!-- 链接与图片变量 -->
[python-shield]: https://img.shields.io/badge/python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white
[python-url]: https://www.python.org/
[sqlite-shield]: https://img.shields.io/badge/SQLite-FTS5%20%2B%20vectors-003B57?style=for-the-badge&logo=sqlite&logoColor=white
[sqlite-url]: https://www.sqlite.org/
[mcp-shield]: https://img.shields.io/badge/MCP-stdio-1D4ED8?style=for-the-badge
[mcp-url]: https://modelcontextprotocol.io
[license-shield]: https://img.shields.io/badge/license-MIT-green?style=for-the-badge
[license-url]: https://github.com/xuliang5115/dsh-library-mcp/blob/main/LICENSE
