"""Published OpenCode CLI (`opencode run`), not the function-call adapter.

Upstream: https://github.com/anomalyco/opencode
Fork used here: https://github.com/saitej123/opencode
Package: opencode-ai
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
    copy_vendor_opencode,
    extract_text,
    file_steps,
    isolated_env,
    looks_like_pytest,
    parse_json_blob,
    snapshot,
)

NAME = "opencode"
BIN = shutil.which("opencode") or "opencode"


async def run(task: dict, ws: pathlib.Path, llm, model: str) -> TaskRun:
    key = os.environ.get("GEMINI_API_KEY", "")
    home = pathlib.Path(tempfile.mkdtemp(prefix="s18_oc_home_"))
    mid = (model or DEFAULT_MODEL).replace("google/", "")
    oc_model = mid if mid.startswith("google/") else f"google/{mid}"
    copy_vendor_opencode(ws, home, mid)

    prompt = f"{task['prompt']}\n\n{CONTRACT}"
    before = snapshot(ws)
    t0 = time.time()
    proc = await asyncio.create_subprocess_exec(
        BIN, "run",
        "--format", "json",
        "--auto",
        "--pure",
        "--dir", str(ws),
        "--model", oc_model,
        prompt,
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
    ev_steps, usage, _ = parse_json_blob(out)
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

    ended = "done" if rc == 0 else ("max_steps" if rc in {124, 1} and "timeout" in err else "done")
    if rc not in {0, 1} and ("error" in err.lower() or "unauthorized" in err.lower()):
        ended = "llm_error"
    if "timeout" in err:
        ended = "max_steps"

    low = text.lower()
    if "error collecting" in low or "filenotfounderror" in low or "keyerror" in low:
        pytest_ok = False
    elif " passed" in low and "error" not in low:
        pytest_ok = True

    shutil.rmtree(home, ignore_errors=True)
    return TaskRun(
        task_id=task["id"],
        harness=NAME,
        model=model,
        steps=steps,
        claimed_success=claimed_from_text(text, pytest_ok),
        seconds=time.time() - t0,
        tokens=len(text),
        error=(err[-400:] if rc not in {0} else ""),
        ended=ended,
        calls=max(1, sum(1 for s in ev_steps if s.kind != "read")),
        unusable_replies=0,
        input_tokens=usage["in"],
        output_tokens=usage["out"],
        trace=text[-2000:],
    )
