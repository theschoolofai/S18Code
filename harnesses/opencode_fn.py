"""OpenCode-like JSON function calls, plus glob/grep and the parameters wrapper."""
from __future__ import annotations

import json
import pathlib
from typing import Any

from S18Code.harnesses.base import TaskRun
from S18Code.harnesses.executor import run_agent
from S18Code.harnesses.parseutil import parse_json_tool

NAME = "opencode_fn"

SYSTEM = (
    "You are fixing code in a workspace. Reply with ONE json object and nothing else.\n"
    'To glob:  {"tool":"glob","pattern":"*.py"}\n'
    'To grep:  {"tool":"grep","pattern":"def ","path":"."}\n'
    'To read:  {"tool":"read","path":"file.py"}\n'
    'To write: {"tool":"write","path":"file.py","content":"...full new file..."}\n'
    'To test:  {"tool":"bash","command":"python3 -m pytest -q --no-header"}\n'
    'To stop:  {"tool":"done","success":true|false,"note":"one line"}\n'
    "The only allowed bash is pytest. When pytest passes, stop immediately with success true."
)


def parse(raw: str) -> dict[str, Any] | None:
    return parse_json_tool(raw)


def render_prompt(goal: str, files: list[str], history: list[str]) -> str:
    return json.dumps({"goal": goal, "files": files, "history": history})


async def run(task: dict, ws: pathlib.Path, llm, model: str) -> TaskRun:
    return await run_agent(
        task, ws, llm, model, NAME, SYSTEM, parse, render_prompt,
    )
