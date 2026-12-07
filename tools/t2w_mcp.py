#!/usr/bin/env python
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""MCP (stdio) server for t2w: LaTeX -> editable MathType equations inside Word.

Newline-delimited JSON-RPC 2.0 on stdin/stdout, same shape as knowledge_mcp.py.
The contract lives in the CLI itself (`t2w tools`): this server only marshals a
spec, runs the CLI and hands back its JSON. Nothing here re-implements the
encoder, so the MCP tool and a shell call produce byte-identical documents.

Locating the CLI (first hit wins):
  1. T2W_EXE        absolute path to t2w.exe
  2. T2W_ROOT/dist/cli/t2w.exe
  3. T2W_PYTHON (or this interpreter) with `-m t2w`, working directory T2W_ROOT/src
T2W_ROOT defaults to a sibling `mathtype-2` checkout next to this repository.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

SERVER = {"name": "t2w", "version": "2.1.0"}
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
TIMEOUT = 300

SPEC = {
    "description": "The t2w input document. Either an object or the same JSON as a string. "
                   "Call t2w_tools once to read the full JSON Schema and the examples.",
    "oneOf": [{"type": "object"}, {"type": "string"}],
}
PATH = {"type": "string", "description": "Absolute path. Parent directories are created."}

TOOLS = [
    {
        "name": "t2w_tools",
        "description": "Machine-readable contract of the t2w CLI: input JSON Schema, command list, "
                       "result fields, error format and runnable examples. Read this before "
                       "assembling a spec for t2w_generate.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "t2w_generate",
        "description": "Render a spec into a DOCX whose equations are editable MathType (Equation.DSMT4) "
                       "objects — double-clickable in Word, no Word or MathType needed to build it. "
                       "Blocks are: {chapter|section, title, abstract}, {text}, {latex|mathml} for a "
                       "numbered display equation, {paragraph:[{text}|{latex}|{mathml}]} for a sentence "
                       "with inline equations. Offline, deterministic; the same spec yields the same file.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "spec": SPEC,
                "output": PATH,
                "template": {"type": "string",
                             "description": "Base DOCX or a macro-free DOTX whose styles, page setup and "
                                            "MathType numbering property are reused."},
                "at": {"type": "string",
                       "description": "Replace the single body paragraph whose text equals this string."},
                "inline_at": {"type": "string",
                              "description": "Replace the single inline marker (e.g. {{公式}}) inside a "
                                             "paragraph; the spec must be one paragraph block."},
            },
            "required": ["spec", "output"],
            "additionalProperties": False,
        },
    },
    {
        "name": "t2w_check",
        "description": "Validate and typeset every formula without writing a file. Use it to catch a "
                       "bad token before spending time on a full build; the error names block and run.",
        "inputSchema": {
            "type": "object",
            "properties": {"spec": SPEC, "template": {"type": "string"}},
            "required": ["spec"],
            "additionalProperties": False,
        },
    },
    {
        "name": "t2w_describe",
        "description": "Summarize a spec without typesetting: block types, display and inline formula "
                       "counts, font sizes and structural problems.",
        "inputSchema": {
            "type": "object",
            "properties": {"spec": SPEC},
            "required": ["spec"],
            "additionalProperties": False,
        },
    },
]


def root():
    value = os.environ.get("T2W_ROOT")
    if value:
        return Path(value)
    return Path(__file__).resolve().parent.parent.parent / "mathtype-2"


def command():
    """(argv prefix, cwd) for the CLI, resolved once per call."""
    exe = os.environ.get("T2W_EXE")
    if exe and Path(exe).is_file():
        return ([exe], None)
    built = root() / "dist" / "cli" / "t2w.exe"
    if built.is_file():
        return ([str(built)], None)
    source = root() / "src"
    if (source / "t2w" / "__main__.py").is_file():
        python = os.environ.get("T2W_PYTHON") or sys.executable
        return ([python, "-B", "-m", "t2w"], str(source))
    raise ValueError(
        "找不到 t2w：设置 T2W_ROOT 指向 mathtype-2 检出目录，或 T2W_EXE 指向 t2w.exe，"
        "或先运行 tools/build-python.ps1 -Target cli。")


def spec_text(args):
    spec = args["spec"]
    if isinstance(spec, str):
        return spec
    return json.dumps(spec, ensure_ascii=False)


def run(args):
    prefix, cwd = command()
    extra = list(args)
    return subprocess.run(prefix + extra, cwd=cwd, capture_output=True, timeout=TIMEOUT)


def with_spec_file(args, action):
    """Write the spec to a temporary file, run the CLI, return its JSON payload."""
    text = spec_text(args)
    handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
    try:
        handle.write(text)
        handle.close()
        argv = [handle.name] + action
        proc = run(argv)
    finally:
        os.unlink(handle.name)
    return decode(proc)


def decode(proc):
    out = proc.stdout.decode("utf-8", "replace").strip()
    err = proc.stderr.decode("utf-8", "replace").strip()
    if proc.returncode != 0:
        raise ValueError(err or out or f"t2w 退出码 {proc.returncode}")
    try:
        return json.loads(out)          # `t2w tools` prints indented multi-line JSON
    except json.JSONDecodeError:
        pass
    try:
        return json.loads(out.splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        raise ValueError(f"t2w 输出不是 JSON：{out[:400]}") from None


def call(name, args):
    if name == "t2w_tools":
        return decode(run(["tools"]))
    if name == "t2w_generate":
        output = Path(args["output"])
        if not output.is_absolute():
            raise ValueError("output 必须是绝对路径")
        action = ["-o", str(output)]
        if args.get("template"):
            action += ["--template", args["template"]]
        if args.get("at"):
            action += ["--at", args["at"]]
        if args.get("inline_at"):
            action += ["--inline-at", args["inline_at"]]
        return with_spec_file(args, action)
    if name == "t2w_check":
        action = ["--check"]
        if args.get("template"):
            action += ["--template", args["template"]]
        return with_spec_file(args, action)
    if name == "t2w_describe":
        return with_spec_file(args, ["--describe"])
    raise ValueError(f"Unknown tool: {name}")


def reply(index, payload):
    payload["jsonrpc"] = "2.0"
    payload["id"] = index
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main():
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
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
            arguments = params.get("arguments") or {}
            if name not in {tool["name"] for tool in TOOLS}:
                reply(index, {"error": {"code": -32602, "message": f"Unknown tool: {name}"}})
                continue
            try:
                result = call(name, arguments)
                text = json.dumps(result, ensure_ascii=False, indent=1)
                reply(index, {"result": {"content": [{"type": "text", "text": text}], "isError": False}})
            except (KeyError, ValueError, OSError, subprocess.SubprocessError) as exc:
                reply(index, {"result": {"content": [{"type": "text", "text": str(exc)}], "isError": True}})
        elif method == "ping":
            reply(index, {"result": {}})
        elif method and method.startswith("notifications/"):
            continue
        else:
            reply(index, {"error": {"code": -32601, "message": f"Unsupported method: {method}"}})


if __name__ == "__main__":
    main()
