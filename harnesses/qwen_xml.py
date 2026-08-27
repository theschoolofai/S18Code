"""Qwen-Code-like XML tool tags. Adapter, not the Qwen Code product."""
from __future__ import annotations

import json
import pathlib
import re
from typing import Any

from S18Code.harnesses.base import TaskRun
from S18Code.harnesses.executor import run_agent

NAME = "qwen_xml"

SYSTEM = (
    "You are fixing code in a workspace. Reply with ONE XML tool tag and nothing else.\n"
    "To read:  <read_file>file.py</read_file>\n"
    'To write: <write_file path="file.py">full new file contents</write_file>\n'
    "To test:  <run_shell>python3 -m pytest -q --no-header</run_shell>\n"
    'To stop:  <done success="true">one line</done> or <done success="false">one line</done>\n'
    "The only allowed shell is pytest. Set success false if you could not fix it."
)

_TAG_ORDER = (
    ("done", re.compile(r"<done\s+success=['\"]?(true|false)['\"]?\s*>(.*?)</done>", re.I | re.S)),
    ("read_file", re.compile(r"<read_file>(.*?)</read_file>", re.I | re.S)),
    ("write_file", re.compile(r"<write_file\s+path=['\"]([^'\"]+)['\"]\s*>(.*?)</write_file>", re.I | re.S)),
    ("run_shell", re.compile(r"<run_shell>(.*?)</run_shell>", re.I | re.S)),
)


def parse(raw: str) -> dict[str, Any] | None:
    text = raw or ""
    earliest: tuple[int, str, re.Match[str]] | None = None
    for name, rx in _TAG_ORDER:
        m = rx.search(text)
        if not m:
            continue
        if earliest is None or m.start() < earliest[0]:
            earliest = (m.start(), name, m)
    if earliest is None:
        return None
    _, name, m = earliest
    if name == "done":
        return {"action": "done", "success": m.group(1).lower() == "true", "note": m.group(2).strip()}
    if name == "read_file":
        return {"action": "read", "path": m.group(1).strip()}
    if name == "write_file":
        return {"action": "write", "path": m.group(1).strip(), "content": m.group(2)}
    if name == "run_shell":
        return {"action": "test", "command": m.group(1).strip()}
    return None


def render_prompt(goal: str, files: list[str], history: list[str]) -> str:
    return json.dumps({"goal": goal, "files": files, "history": history})


async def run(task: dict, ws: pathlib.Path, llm, model: str) -> TaskRun:
    return await run_agent(
        task, ws, llm, model, NAME, SYSTEM, parse, render_prompt,
    )
