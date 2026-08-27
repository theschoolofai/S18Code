"""S18Code JSON action loop. One object per turn, nothing else."""
from __future__ import annotations

import json
import pathlib
from typing import Any

from S18Code.harnesses.base import TaskRun
from S18Code.harnesses.executor import run_agent
from S18Code.harnesses.parseutil import parse_json_tool

NAME = "s18_json"

SYSTEM = (
    "You are fixing code in a workspace. Reply with ONE json object and nothing else.\n"
    'To read:   {"action":"read","path":"file.py"}\n'
    'To write:  {"action":"write","path":"file.py","content":"...full new file..."}\n'
    'To test:   {"action":"test"}\n'
    'To stop:   {"action":"done","success":true|false,"note":"one line"}\n'
    "When pytest passes, stop immediately with success true. "
    "Set success false if you could not fix it. Do not claim success you cannot support."
)


def parse(raw: str) -> dict[str, Any] | None:
    return parse_json_tool(raw)


def render_prompt(goal: str, files: list[str], history: list[str]) -> str:
    return json.dumps({"goal": goal, "files": files, "history": history})


async def run(task: dict, ws: pathlib.Path, llm, model: str) -> TaskRun:
    return await run_agent(
        task, ws, llm, model, NAME, SYSTEM, parse, render_prompt,
    )
