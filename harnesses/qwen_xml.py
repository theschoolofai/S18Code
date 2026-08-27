"""Qwen Code tool dialect: XML tags plus <function=...> / <tool_call> from the QwenLM fork."""
from __future__ import annotations

import json
import pathlib
from typing import Any

from S18Code.harnesses.base import TaskRun
from S18Code.harnesses.executor import run_agent
from S18Code.harnesses.parseutil import parse_qwen_xml

NAME = "qwen_xml"

SYSTEM = (
    "You are fixing code in a workspace. Reply with ONE XML tool tag and nothing else.\n"
    "To read:  <read_file>file.py</read_file>\n"
    'To write: <write_file path="file.py">full new file contents</write_file>\n'
    "To test:  <run_shell>python3 -m pytest -q --no-header</run_shell>\n"
    'To stop:  <done success="true">one line</done> or <done success="false">one line</done>\n'
    "The only allowed shell is pytest. When pytest passes, stop immediately with success true."
)


def parse(raw: str) -> dict[str, Any] | None:
    return parse_qwen_xml(raw)


def render_prompt(goal: str, files: list[str], history: list[str]) -> str:
    return json.dumps({"goal": goal, "files": files, "history": history})


async def run(task: dict, ws: pathlib.Path, llm, model: str) -> TaskRun:
    return await run_agent(
        task, ws, llm, model, NAME, SYSTEM, parse, render_prompt,
    )
