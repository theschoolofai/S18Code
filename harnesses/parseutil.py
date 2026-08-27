"""Parse the three tool dialects, including the real Qwen Code / OpenCode aliases.

The greedy ``{.*}`` regex was a bug: a markdown fence with two objects, or a
write whose content contained braces, could swallow the wrong span.
"""
from __future__ import annotations

import json
import re
from typing import Any

_TOOL_TO_ACTION = {
    "read": "read",
    "read_file": "read",
    "write": "write",
    "write_file": "write",
    "edit": "write",
    "bash": "test",
    "test": "test",
    "run_shell": "test",
    "run_shell_command": "test",
    "shell": "test",
    "glob": "glob",
    "glob_files": "glob",
    "grep": "grep",
    "grep_search": "grep",
    "search_file_content": "grep",
    "done": "done",
    "finish": "done",
    "attempt_completion": "done",
}

_PATH_KEYS = ("path", "file_path", "filePath", "target")


def first_json_object(text: str) -> dict[str, Any] | None:
    dec = json.JSONDecoder()
    i = 0
    n = len(text or "")
    while i < n:
        if text[i] != "{":
            i += 1
            continue
        try:
            obj, end = dec.raw_decode(text, i)
        except json.JSONDecodeError:
            i += 1
            continue
        if isinstance(obj, dict):
            return obj
        i = end
    return None


def _pick_path(obj: dict[str, Any]) -> str:
    for k in _PATH_KEYS:
        if obj.get(k):
            return str(obj[k])
    return str(obj.get("path") or "")


def normalize_tool(obj: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(obj, dict):
        return None
    inner = obj.get("parameters") or obj.get("arguments") or obj.get("args")
    if isinstance(inner, dict):
        merged = {**inner, **{k: v for k, v in obj.items() if k not in {"parameters", "arguments", "args"}}}
    else:
        merged = dict(obj)
    tool = merged.get("tool") or merged.get("action") or merged.get("name") or merged.get("function")
    action = _TOOL_TO_ACTION.get(str(tool or ""))
    if not action and merged.get("action") in _TOOL_TO_ACTION.values():
        action = merged["action"]
    if not action:
        return None
    out = {
        "action": action,
        "path": _pick_path(merged),
        "content": merged.get("content") or "",
        "pattern": merged.get("pattern") or merged.get("query") or "",
        "command": merged.get("command") or merged.get("cmd") or "",
        "success": bool(merged.get("success")),
        "note": str(merged.get("note") or merged.get("message") or "")[:200],
    }
    return out


def parse_json_tool(raw: str) -> dict[str, Any] | None:
    return normalize_tool(first_json_object(raw or ""))


def parse_qwen_xml(raw: str) -> dict[str, Any] | None:
    text = raw or ""
    # Real Qwen Code / Qwen3-Coder: <function=read_file> <parameter=file_path>
    fm = re.search(
        r"<function=([a-zA-Z0-9_]+)>(.*?)(?:</function>|</tool_call>)",
        text,
        re.I | re.S,
    )
    if fm:
        params = dict(re.findall(r"<parameter=([^>]+)>\s*(.*?)\s*</parameter>", fm.group(2), re.I | re.S))
        obj = {"tool": fm.group(1), **params}
        got = normalize_tool(obj)
        if got:
            return got
    # <tool_call>\nread_file\n<arg_key>path</arg_key><arg_value>...</arg_value>
    tm = re.search(r"<tool_call>\s*([a-zA-Z0-9_]+)\s*(.*?)</tool_call>", text, re.I | re.S)
    if tm:
        args = dict(re.findall(r"<arg_key>\s*([^<]+?)\s*</arg_key>\s*<arg_value>\s*(.*?)\s*</arg_value>", tm.group(2), re.I | re.S))
        got = normalize_tool({"tool": tm.group(1), **args})
        if got:
            return got
    tags = (
        ("done", re.compile(r"<done\s+success=['\"]?(true|false)['\"]?\s*>(.*?)</done>", re.I | re.S)),
        ("read_file", re.compile(r"<read_file>(.*?)</read_file>", re.I | re.S)),
        ("write_file", re.compile(r"<write_file\s+path=['\"]([^'\"]+)['\"]\s*>(.*?)</write_file>", re.I | re.S)),
        ("run_shell", re.compile(r"<run_shell>(.*?)</run_shell>", re.I | re.S)),
    )
    earliest: tuple[int, str, re.Match[str]] | None = None
    for name, rx in tags:
        m = rx.search(text)
        if m and (earliest is None or m.start() < earliest[0]):
            earliest = (m.start(), name, m)
    if earliest is None:
        return None
    _, name, m = earliest
    if name == "done":
        return {"action": "done", "success": m.group(1).lower() == "true", "note": m.group(2).strip(),
                "path": "", "content": "", "pattern": "", "command": ""}
    if name == "read_file":
        return {"action": "read", "path": m.group(1).strip(), "content": "", "pattern": "", "command": "", "success": False, "note": ""}
    if name == "write_file":
        return {"action": "write", "path": m.group(1).strip(), "content": m.group(2), "pattern": "", "command": "", "success": False, "note": ""}
    if name == "run_shell":
        return {"action": "test", "command": m.group(1).strip(), "path": "", "content": "", "pattern": "", "success": False, "note": ""}
    return None
