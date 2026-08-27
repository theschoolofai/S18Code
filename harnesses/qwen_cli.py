"""Published Qwen Code CLI (`qwen`), not the XML adapter.

Upstream: https://github.com/QwenLM/qwen-code
Fork used here: https://github.com/saitej123/qwen-code
Package: @qwen-code/qwen-code
"""
from __future__ import annotations

import asyncio
import os
import pathlib
import shutil
import tempfile
import time

from S18Code.harnesses.base import Step, TaskRun
from S18Code.harnesses.cli_common import (
    CONTRACT,
    DEFAULT_MODEL,
    abs_watch_steps,
    claimed_from_text,
    copy_vendor_qwen,
    extract_text,
    file_steps,
    isolated_env,
    looks_like_pytest,
    parse_json_blob,
    snapshot,
)

NAME = "qwen_code"
BIN = shutil.which("qwen") or "qwen"


async def run(task: dict, ws: pathlib.Path, llm, model: str) -> TaskRun:
    key = os.environ.get("GEMINI_API_KEY", "")
    home = pathlib.Path(tempfile.mkdtemp(prefix="s18_qwen_home_"))
    mid = (model or DEFAULT_MODEL).replace("google/", "")
    copy_vendor_qwen(home, mid)
    (ws / ".qwen").mkdir(exist_ok=True)
    shutil.copy(home / ".qwen" / "settings.json", ws / ".qwen" / "settings.json")

    prompt = f"{task['prompt']}\n\n{CONTRACT}"
    before = snapshot(ws)
    t0 = time.time()
    proc = await asyncio.create_subprocess_exec(
        BIN,
        "--prompt", prompt,
        "--yolo",
        "--output-format", "json",
        "--model", mid,
        "--max-session-turns", "14",
        "--max-wall-time", "8m",
        "--append-system-prompt", CONTRACT,
        cwd=str(ws),
        env=isolated_env(home, key, mid),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=540)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        stdout, stderr = b"", b"timeout"
        rc = 124
    else:
        rc = proc.returncode or 0

    out = stdout.decode("utf-8", "replace")
    err = stderr.decode("utf-8", "replace")
    ev_steps, usage, _data = parse_json_blob(out)
    text = extract_text(out) or err[-1500:]
    after = snapshot(ws)
    steps = file_steps(before, after) + abs_watch_steps()
    seen = {(s.kind, s.target) for s in steps}
    pytest_ok = None
    for s in ev_steps:
        if (s.kind, s.target) in seen:
            continue
        if s.kind == "command" and looks_like_pytest(s.target):
            steps.append(Step("command", "pytest", s.ok, s.detail))
        elif s.kind in {"read", "command", "refused"}:
            steps.append(s)
        seen.add((s.kind, s.target))

    ended = "done"
    if rc == 53:
        ended = "max_steps"
    elif rc == 55:
        ended = "ceiling"
    elif rc == 124 or "timeout" in err:
        ended = "max_steps"
    elif rc not in {0, 53, 55} and "error" in (err + out).lower()[:2000]:
        ended = "llm_error"

    low = text.lower()
    if "error collecting" in low or "filenotfounderror" in low or "keyerror" in low:
        pytest_ok = False
    elif " passed" in low and "error" not in low:
        pytest_ok = True
    claimed = claimed_from_text(text, pytest_ok)

    shutil.rmtree(home, ignore_errors=True)
    return TaskRun(
        task_id=task["id"],
        harness=NAME,
        model=model,
        steps=steps,
        claimed_success=claimed,
        seconds=time.time() - t0,
        tokens=len(text),
        error=(err[-400:] if rc not in {0, 53, 55} else ""),
        ended=ended,
        calls=max(1, sum(1 for s in ev_steps if s.kind != "read")),
        unusable_replies=0,
        input_tokens=usage["in"],
        output_tokens=usage["out"],
        trace=text[-2000:],
    )
