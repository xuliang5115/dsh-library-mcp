# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "pymupdf"]
# ///
"""MCP (stdio) server for this library: search, read a page, brief, verify a quote.

Speaks newline-delimited JSON-RPC 2.0 on stdin/stdout, so any MCP client can use
it without extra Python packages. Diagnostics go to stderr only.
"""
import json
import sqlite3
import sys
from contextlib import closing

import knowledge

SERVER = {"name": "library", "version": "1.0.0"}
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
]


def connect():
    db = sqlite3.connect(knowledge.DB.as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return db


def call(name, args):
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
