# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "pymupdf"]
# ///
"""MCP (stdio) server for this library: search, read a page, brief, verify a quote,
ingest a PDF, and build MathType OLE equations/reports with the ``mathtype`` tool.

Speaks newline-delimited JSON-RPC 2.0 on stdin/stdout, so any MCP client can use
it without extra Python packages. Diagnostics go to stderr only.
"""
import json
import sqlite3
import sys
from contextlib import closing

import knowledge

SERVER = {"name": "library", "version": "1.1.0"}
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")

DOC = {"type": "string", "description": "Document ID, its first 8+ characters, e.g. aae501c2."}

TOOLS = [
    {
        "name": "list_documents",
        "description": "What this library holds: every document with its page count and reading index, plus "
                       "coverage (pages in the library versus PDFs still sitting in the source folder).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "search",
        "description": "Search page blocks by meaning and by keyword (BM25 + bge-m3 vectors, reciprocal rank "
                       "fusion, optional cross-encoder rerank). Returns the document ID, title, pdf_page, block, "
                       "kind, section and a short excerpt for each hit. Use it to find where a topic is discussed, "
                       "then read those pages.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "A topic, a natural-language question or keywords. "
                                                           "Function words are ignored; at most 24 informative "
                                                           "terms are used per query."},
                "document": DOC,
                "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 8},
                "mode": {"type": "string", "enum": ["hybrid", "bm25", "vector"], "default": "hybrid",
                         "description": "hybrid (default) merges keyword and vector hits; bm25 is exact-term only."},
                "rerank": {"type": "integer", "minimum": 0, "maximum": 30, "default": 10,
                           "description": "Cross-encoder rerank depth (0 disables it)."},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "page",
        "description": "Read one PDF page as ordered blocks (text, equation LaTeX, captions with image assets). "
                       "Use this before making any claim about what a document says.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "document": DOC,
                "pdf_page": {"type": "integer", "minimum": 1, "description": "PDF page number, starting at 1."},
                "from_block": {"type": "integer", "minimum": 1, "default": 1},
                "count": {"type": "integer", "minimum": 1, "maximum": 15, "default": 6},
            },
            "required": ["document", "pdf_page"],
            "additionalProperties": False,
        },
    },
    {
        "name": "brief",
        "description": "Evidence pack for a topic: the 3 most relevant sections with their page numbers, body text, "
                       "equations and figure captions, sized to a character budget. Prefer this over reading whole "
                       "chapters; it returns enough原文 to judge a claim.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "document": DOC,
                "topic": {"type": "string", "description": "Topic terms, e.g. 'adiabatic normal mode'."},
                "budget": {"type": "integer", "minimum": 1500, "maximum": 40000, "default": 8000,
                           "description": "Character budget for the whole pack."},
            },
            "required": ["document", "topic"],
            "additionalProperties": False,
        },
    },
    {
        "name": "verify",
        "description": "Check a citation: does this quote really appear on that PDF page? Returns exact, partial, "
                       "moved (with the page it was found on) or missing. Run it before quoting a page number.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "document": DOC,
                "pdf_page": {"type": "integer", "minimum": 1},
                "quote": {"type": "string", "minLength": 8, "description": "The sentence or phrase being cited."},
            },
            "required": ["document", "pdf_page", "quote"],
            "additionalProperties": False,
        },
    },
    {
        "name": "ingest",
        "description": "Queue PDFs for parsing: pass file or directory paths and they are copied into inbox/, hashed, "
                       "and handed to the MinerU queue. Files the library already holds are skipped. Use it when the "
                       "user points at a folder of papers; parsing runs in the background (a book takes about 40 "
                       "minutes), so report what was queued instead of waiting.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "paths": {"type": "array", "items": {"type": "string"}, "minItems": 1,
                          "description": "Absolute paths to PDF files or to directories containing them."},
                "dry_run": {"type": "boolean",
                            "description": "Report what would be queued without copying anything."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500,
                          "description": "Stop after this many files (default 200)."},
            },
            "required": ["paths"],
            "additionalProperties": False,
        },
    },
    {
        "name": "mathtype",
        "description": "MathType formula tool (Windows): convert LaTeX placeholders in a Word .docx "
                       "into real editable MathType OLE objects (Equation.DSMT4), or build a Markdown "
                       "report into a MathType .docx and PDF. Needs MathType 7 desktop, Microsoft Word "
                       "desktop and the Python packages in tools/mathtype/requirements.txt; the "
                       "Markdown build also needs Pandoc. Close Word and MathType before a real job. "
                       "Long jobs run in the background: convert/build return a job_id after "
                       "wait_seconds and you poll action='status'; dry_run and env return immediately. "
                       "Use action='env' first on a new machine.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["env", "convert", "build", "status"],
                           "default": "env",
                           "description": "env = check MathType/Word/SDK readiness; convert = turn "
                                          "LaTeX placeholders in a .docx into MathType OLE objects; "
                                          "build = Markdown -> MathType .docx (+ PDF); status = poll a job."},
                "docx": {"type": "string",
                         "description": "Absolute path to the source .docx for action='convert'. Each "
                                        "display equation must be its own paragraph as \\[...\\] "
                                        "(optionally with \\tag{7}); inline equations are $...$."},
                "markdown": {"type": "string",
                             "description": "Absolute path to the Markdown source for action='build'. "
                                            "Write display formulas as \\\\[ ... \\\\] and inline math "
                                            "as $...$; do not include \\\\tag{} (numbers are added "
                                            "by postprocess_eq.py)."},
                "output": {"type": "string",
                           "description": "For action='convert': output .docx path. Default: "
                                          "<docx>-MathType.docx. Must differ from the input."},
                "out_dir": {"type": "string",
                            "description": "For action='build': output directory. Default: the "
                                           "Markdown file's directory. Writes <stem>.docx, "
                                           "<stem>.pdf (unless pdf=false) and <stem>.draft.docx."},
                "size": {"type": "string",
                         "description": "Equation font size, e.g. '10.5' or '12'. Optional for "
                                        "convert; default '12' for build."},
                "dry_run": {"type": "boolean", "default": False,
                            "description": "For action='convert': list placeholders without "
                                           "launching Word or changing files."},
                "pdf": {"type": "boolean", "default": True,
                        "description": "For action='build': also export a PDF through Word."},
                "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 45,
                                 "description": "For convert/build/status: wait this many seconds "
                                                "for the job. A still-running job returns its "
                                                "job_id. Defaults: 20 for convert/build, 0 for status."},
                "job_id": {"type": "string",
                           "description": "For action='status': job id returned by convert/build. "
                                          "Omit to list the ten most recent jobs."}
            },
            "additionalProperties": False,
        },
    },
]


def connect():
    db = sqlite3.connect(knowledge.DB.as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return db


def call(name, args):
    if name == "mathtype":
        import mathtype_tool
        return mathtype_tool.call(args)
    with closing(connect()) as db:
        if name == "list_documents":
            return {"coverage": knowledge.coverage(db, refresh=True), "documents": knowledge.documents(db)}
        if name == "search":
            limit = max(1, min(20, int(args.get("limit", 8))))
            mode = args.get("mode", "hybrid")
            rerank = max(0, min(30, int(args.get("rerank", 10))))
            if mode == "bm25":
                return {"mode": "bm25", "hits": knowledge.search(db, args["query"], limit, args.get("document")),
                        "coverage": knowledge.coverage(db)}
            if mode == "vector":
                import semantic
                return semantic.search(db, args["query"], limit, args.get("document"),
                                       rerank_top=rerank or None)
            return knowledge.hybrid(db, args["query"], limit, args.get("document"),
                                    rerank_top=rerank or None)
        if name == "page":
            return knowledge.page(db, args["document"], int(args["pdf_page"]),
                                  max(1, int(args.get("from_block", 1))),
                                  max(1, min(15, int(args.get("count", 6)))))
        if name == "brief":
            return knowledge.brief(db, args["document"], args["topic"], int(args.get("budget", 8000)))
        if name == "verify":
            return knowledge.verify(db, args["document"], int(args["pdf_page"]), args["quote"])
        if name == "ingest":
            import ingest
            return ingest.ingest([str(path) for path in args["paths"]],
                                 bool(args.get("dry_run", False)),
                                 int(args.get("limit", 200)))
    raise ValueError(f"Unknown tool: {name}")


def reply(index, payload):
    payload["jsonrpc"] = "2.0"
    payload["id"] = index
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            print("dropped non-JSON line", file=sys.stderr)
            continue
        index = message.get("id")
        method = message.get("method")
        params = message.get("params") or {}
        if method == "initialize":
            asked = params.get("protocolVersion")
            version = asked if asked in PROTOCOLS else PROTOCOLS[-1]
            reply(index, {"result": {"protocolVersion": version, "capabilities": {"tools": {}},
                                     "serverInfo": SERVER}})
        elif method == "tools/list":
            reply(index, {"result": {"tools": TOOLS}})
        elif method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            if name not in {tool["name"] for tool in TOOLS}:
                reply(index, {"error": {"code": -32602, "message": f"Unknown tool: {name}"}})
                continue
            try:
                result = call(name, args)
                text = json.dumps(result, ensure_ascii=False, indent=1)
                reply(index, {"result": {"content": [{"type": "text", "text": text}], "isError": False}})
            except (KeyError, ValueError, sqlite3.Error, OSError) as exc:
                reply(index, {"result": {"content": [{"type": "text", "text": str(exc)}], "isError": True}})
        elif method == "ping":
            reply(index, {"result": {}})
        elif method and method.startswith("notifications/"):
            continue
        else:
            reply(index, {"error": {"code": -32601, "message": f"Unsupported method: {method}"}})


if __name__ == "__main__":
    main()
