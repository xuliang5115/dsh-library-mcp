"""Report and manage text repairs without changing the parsed document."""

import argparse
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import re
import shutil
import sqlite3
import sys

if __package__:
    from . import bookindex, knowledge
else:
    import bookindex
    import knowledge


SIDECAR = "text-repairs.json"
CONTEXT = 45


def propose(before, after, kind):
    """Suggest a replacement symbol and a confidence label from nearby text."""
    if re.search(r"\b(?:sin|cos|angle)\s*[(,]?\s*$", before, re.I):
        return "θ", "confident"
    if re.search(r"\bdB/\s*$", before, re.I):
        return "λ", "likely"
    if re.search(r"\bN\s*$", before):
        return "×", "likely"
    number_follows = re.match(r"\s*(?:\d|\.\d)", after)
    if number_follows and kind == "table":
        return "−", "likely"
    if kind == "list" or (not before.rsplit("\n", 1)[-1].strip() and re.match(r"\s*[A-Za-z]", after)):
        return "•", "likely"
    if number_follows:
        return "~", "guess"
    return "?", "guess"


def report(doc):
    """Return one record per control-character occurrence in the indexed bodies."""
    entries = []
    with closing(bookindex.open_catalog(doc["db"])) as conn:
        for pdf, block, kind, section, body in conn.execute("""
            SELECT pdf_page, block, kind, section, body FROM passages
            WHERE id=? ORDER BY pdf_page, block
        """, (doc["id"],)):
            body = body or ""
            for match in bookindex.CONTROL.finditer(body):
                before = body[max(0, match.start() - CONTEXT):match.start()]
                after = body[match.end():match.end() + CONTEXT]
                proposal, confidence = propose(before, after, kind)
                entries.append(dict(pdf_page=pdf, block=block, kind=kind, section=section or "",
                                    codepoint=f"U+{ord(match[0]):04X}", before=before, after=after,
                                    proposal=proposal, confidence=confidence))
    return entries


def render_report(doc, entries):
    """Render a Chinese review table, leaving proposals for manual confirmation."""
    confidence = {"confident": "较高", "likely": "可能", "guess": "猜测"}
    codes = {entry["codepoint"] for entry in entries}
    lines = [f"# {doc['title']} — 符号字体丢字报告", "",
             f"数据库正文中共发现 {len(entries)} 处控制字符，涉及 {len(codes)} 个码位。建议替换需核对 PDF 原页。",
             "", "| PDF 页 | 块 | 类型 | 节 | 码位 | 上下文 | 建议 | 置信度 |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for entry in entries:
        context = bookindex.table_text(entry["before"] + "⟦?⟧" + entry["after"])
        section = bookindex.table_text(entry["section"])
        lines.append(f"| {entry['pdf_page']} | {entry['block']} | {entry['kind']} | {section} | "
                     f"{entry['codepoint']} | {context} | {entry['proposal']} | {confidence[entry['confidence']]} |")
    return "\n".join(lines) + "\n"


def save_report(doc, entries, target):
    """Write the Markdown report to a regular, unprotected output path."""
    target = Path(target).resolve()
    if target.name.lower() in bookindex.PROTECTED | {"index.md"} or target == doc["db"]:
        raise ValueError(f"Protected report output path: {target}")
    target.write_text(render_report(doc, entries), encoding="utf-8", newline="\n")


def sidecar(doc):
    """Return the sidecar path for a document."""
    return doc["folder_path"] / SIDECAR


CTRL_CHARS = set(range(0x00, 0x0A)) | {0x0B, 0x0C} | set(range(0x0E, 0x20))
# Glyphs the Mathematica fonts draw into printable but meaningless code points.
PRIVATE_CHARS = set("ŒŠ‚„…‰ˆˇ˛˚˙¤ıȷƒ")


def is_suspect(char, suspects=None):
    """Return whether a character needs a repair decision."""
    if suspects is None:
        return ord(char) in CTRL_CHARS
    if char in suspects:
        return True
    return ord(char) in suspects


def occurrences(doc, suspects=None, *, apply_repairs=False):
    """List suspect-character occurrences in document order, skipping equations."""
    found = []
    for page, block, kind, _title, _section, text, *_rest in bookindex.load_blocks(doc, apply_repairs=apply_repairs)["rows"]:
        if kind == "equation":
            continue
        for index, char in enumerate(text):
            if is_suspect(char, suspects):
                found.append(dict(pdf_page=page, block=block, kind=kind, index=index, text=text, code=char))
    return found


def plan(doc, decisions, note="", suspects=None, *, apply_repairs=False):
    """Turn per-occurrence glyph decisions into a repair plan with unique context."""
    found = occurrences(doc, suspects, apply_repairs=apply_repairs)
    if len(decisions) != len(found):
        raise ValueError(f"Decision count {len(decisions)} does not match the "
                         f"{len(found)} suspect-character occurrences.")
    for entry, current in zip(decisions, found):
        if not isinstance(entry, dict) or "glyph" not in entry:
            raise ValueError("Every decision needs a glyph.")
        if (entry.get("pdf_page"), entry.get("block")) != (current["pdf_page"], current["block"]):
            raise ValueError(f"Decision at {entry.get('pdf_page')}/{entry.get('block')} does not match "
                             f"occurrence {current['pdf_page']}/{current['block']}; keep document order.")
    runs = []
    for entry, current in zip(decisions, found):
        key = (current["pdf_page"], current["block"])
        if runs and runs[-1]["key"] == key and runs[-1]["end"] + 1 == current["index"]:
            runs[-1]["end"] = current["index"]
            runs[-1]["glyphs"].append(str(entry["glyph"]))
        else:
            runs.append(dict(key=key, text=current["text"], start=current["index"],
                             end=current["index"], glyphs=[str(entry["glyph"])]))
    repairs = []
    for run in runs:
        text, first, last = run["text"], run["start"], run["end"]
        start = max(0, first - 8)
        while start < first and any(is_suspect(text[i], suspects) for i in range(start, first)):
            start += 1
        repairs.append(dict(pdf_page=run["key"][0], block=run["key"][1],
                            **{"from": text[start:last + 1], "to": text[start:first] + "".join(run["glyphs"])}))
    return dict(source_sha256=doc["id"],
                generated=datetime.now().replace(microsecond=0).isoformat(),
                note=note or "控制字符逐处目视判定后修复。", repairs=repairs)


def read_plan(path, sha):
    """Read and validate a repair file for the selected document."""
    data = knowledge.read(path)
    if not isinstance(data, dict) or data.get("source_sha256") != sha:
        raise ValueError(f"Repair file source_sha256 does not match the document: {path}")
    if (not isinstance(data.get("generated"), str) or not isinstance(data.get("note"), str)
            or not isinstance(data.get("repairs"), list)):
        raise ValueError(f"Repair file must contain generated, note and repairs: {path}")
    for index, entry in enumerate(data["repairs"], 1):
        if not isinstance(entry, dict) or set(entry) != {"pdf_page", "block", "from", "to"}:
            raise ValueError(f"Repair {index} must contain pdf_page, block, from and to.")
        if (type(entry["pdf_page"]) is not int or entry["pdf_page"] < 1
                or type(entry["block"]) is not int or entry["block"] < 1):
            raise ValueError(f"Repair {index} needs positive integer page and block numbers.")
        if not isinstance(entry["from"], str) or not entry["from"] or not isinstance(entry["to"], str):
            raise ValueError(f"Repair {index} needs a nonempty 'from' string and a 'to' string.")
    return data


def evaluate(doc, entries, *, raw=False):
    """Check repairs in file order, simulating the effects on the current text."""
    wanted = {(e["pdf_page"], e["block"]) for e in entries}
    blocks = bookindex.load_blocks(doc, apply_repairs=not raw)["rows"] if wanted else []
    texts = {(p, b): (kind, text) for p, b, kind, _, _, text, *_ in blocks if (p, b) in wanted}
    results = []
    for entry in entries:
        page_block = entry["pdf_page"], entry["block"]
        kind, text = texts.get(page_block, ("", ""))
        old, new = entry["from"], entry["to"]
        if old not in text:
            status = "stale"
        elif kind == "equation":
            status = "skipped_equation"
        elif old == new:
            status = "unchanged"
        else:
            status = "ready"
            texts[page_block] = kind, text.replace(old, new, 1)
        results.append(dict(entry, status=status))
    return results


def check(doc, file=None):
    """Validate an existing sidecar or a candidate repair file without writing."""
    current = sidecar(doc)
    candidate = Path(file).resolve() if file is not None else current
    if file is None and not candidate.exists():
        return dict(message="No sidecar found.", repairs=[])
    plan = read_plan(candidate, doc["id"])
    return dict(file=str(candidate), repairs=evaluate(doc, plan["repairs"], raw=candidate == current))


def archive_path(doc, purpose=""):
    """Build a timestamped sidecar archive path in library staging."""
    stamp = datetime.now().astimezone().strftime("%Y%m%dT%H%M%S%f%z")
    return doc["root"] / "staging" / f"text-repairs.{doc['id']}.{stamp}{purpose}.json"


def apply(doc, file=None, *, dry_run=False):
    """Validate a repair batch, then atomically commit valid additions to the sidecar."""
    current = sidecar(doc)
    candidate = Path(file).resolve() if file is not None else current
    if not candidate.exists() and file is None:
        return dict(message="No sidecar found.", applied=0, stale=0, dry_run=dry_run, repairs=[])
    plan = read_plan(candidate, doc["id"])
    original = current.read_bytes() if current.exists() else None
    existing = read_plan(current, doc["id"]) if original is not None else None
    checks = evaluate(doc, plan["repairs"])
    ready = [entry for entry, result in zip(plan["repairs"], checks) if result["status"] == "ready"]
    if candidate == current:
        for result in checks:
            if result["status"] == "ready":
                result["status"] = "already_in_sidecar"
        ready = []
    result = dict(applied=len(ready), stale=sum(r["status"] == "stale" for r in checks),
                  dry_run=dry_run, repairs=checks)
    if dry_run or not ready:
        return result

    old_repairs = existing["repairs"] if existing else []
    notes = [existing["note"], plan["note"]] if existing else [plan["note"]]
    merged = dict(source_sha256=doc["id"], generated=datetime.now().astimezone().isoformat(timespec="seconds"),
                  note="\n".join(dict.fromkeys(note for note in notes if note)), repairs=old_repairs + ready)
    temp = current.with_name(".text-repairs.json.tmp")
    stream = temp.open("x", encoding="utf-8", newline="\n")
    try:
        with stream:
            json.dump(merged, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        now = current.read_bytes() if current.exists() else None
        if now != original:
            raise ValueError("The repair sidecar changed while applying repairs; run the command again.")
        if original is not None:
            backup = archive_path(doc, ".backup")
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.write_bytes(original)
            result["backup"] = str(backup)
        temp.replace(current)
    finally:
        temp.unlink(missing_ok=True)
    result["file"] = str(current)
    return result


def revert(doc):
    """Move the sidecar into staging, preserving it as an archive."""
    current = sidecar(doc)
    if not current.exists():
        return dict(message="No sidecar found.", archived=None)
    target = archive_path(doc)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(current, target)
    return dict(archived=str(target))


def main():
    """Parse CLI arguments, report repairs and return the requested exit status."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, help="SQLite catalog path")
    parser.add_argument("--root", type=Path, default=bookindex.ROOT, help="Library root")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("report", "Report control characters"), ("check", "Check a repair file"),
        ("plan", "Build a repair file from glyph decisions"),
        ("apply", "Apply repairs to the sidecar"), ("revert", "Archive the sidecar"),
    ):
        sub = commands.add_parser(name, help=help_text)
        sub.add_argument("document", help="Document SHA-256 prefix")
        if name == "report":
            sub.add_argument("--json", action="store_true", help="Emit JSON")
            sub.add_argument("--out", type=Path, help="Write a Markdown table to this file")
        if name in {"check", "apply"}:
            sub.add_argument("--file", type=Path, help="Read a repair file (default: the current sidecar)")
        if name == "plan":
            sub.add_argument("--decisions", type=Path, required=True,
                             help='JSON list of {"pdf_page","block","glyph"} in document order')
            sub.add_argument("--out", type=Path, required=True, help="Write the candidate repair file here")
            sub.add_argument("--note", default="", help="Note stored in the repair file")
            sub.add_argument("--private", action="store_true",
                             help="Also treat the private Mathematica code points as suspects")
        if name == "apply":
            sub.add_argument("--dry-run", action="store_true", help="Check the batch without writing a sidecar")
    args = parser.parse_args()
    try:
        doc = bookindex.document(args.document, args.db, args.root)
        if args.command == "report":
            entries = report(doc)
            if args.out:
                save_report(doc, entries, args.out)
            if args.json:
                print(json.dumps(entries, ensure_ascii=False, indent=2))
            elif args.out:
                print(args.out)
            else:
                print(render_report(doc, entries), end="")
        else:
            if args.command == "check":
                result = check(doc, args.file)
            elif args.command == "plan":
                decisions = knowledge.read(args.decisions)
                if not isinstance(decisions, list):
                    raise ValueError(f"Decisions must be a JSON list: {args.decisions}")
                target = Path(args.out).resolve()
                if target.name.lower() in bookindex.PROTECTED | {"index.md"} or target == doc["db"]:
                    raise ValueError(f"Protected plan output path: {target}")
                result = plan(doc, decisions, args.note,
                              CTRL_CHARS | PRIVATE_CHARS if args.private else None)
                target.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
                result = dict(file=str(target), repairs=result["repairs"])
            elif args.command == "apply":
                result = apply(doc, args.file, dry_run=args.dry_run)
            else:
                result = revert(doc)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            if args.command == "apply" and not result["applied"]:
                return 4
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, RuntimeError) as exc:
        parser.exit(1, f"{exc}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
