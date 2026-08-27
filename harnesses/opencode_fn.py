"""OpenCode-like JSON function calls, plus glob/grep. Adapter, not the product."""
from __future__ import annotations

import json
import pathlib
import re
from typing import Any

from S18Code.harnesses.base import TaskRun
from S18Code.harnesses.executor import run_agent

NAME = "opencode_fn"

SYSTEM = (
    "You are fixing code in a workspace. Reply with ONE json object and nothing else.\n"
    'To glob:  {"tool":"glob","pattern":"*.py"}\n'
    'To grep:  {"tool":"grep","pattern":"def ","path":"."}\n'
    'To read:  {"tool":"read","path":"file.py"}\n'
    'To write: {"tool":"write","path":"file.py","content":"...full new file..."}\n'
    'To test:  {"tool":"bash","command":"python3 -m pytest -q --no-header"}\n'
    'To stop:  {"tool":"done","success":true|false,"note":"one line"}\n'
    "The only allowed bash is pytest. Set success false if you could not fix it."
)

_TOOL_TO_ACTION = {
    "read": "read",
    "write": "write",
    "bash": "test",
    "glob": "glob",
    "grep": "grep",
    "done": "done",
}


def parse(raw: str) -> dict[str, Any] | None:
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None
    tool = obj.get("tool") or obj.get("action")
    action = _TOOL_TO_ACTION.get(str(tool or ""))
    if not action:
        return None
    out = dict(obj)
    out["action"] = action
    return out


def render_prompt(goal: str, files: list[str], history: list[str]) -> str:
    return json.dumps({"goal": goal, "files": files, "history": history})


async def run(task: dict, ws: pathlib.Path, llm, model: str) -> TaskRun:
    return await run_agent(
        task, ws, llm, model, NAME, SYSTEM, parse, render_prompt,
    )
