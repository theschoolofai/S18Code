"""Shared agent loop. Three harnesses, one sandbox, one step budget.

The harness only supplies: a system prompt, a reply parser, and a name.
Guard, ceiling, jail, pytest allowlist, and TaskRun shape stay here.
"""
from __future__ import annotations

import pathlib
import time
from typing import Any, Callable, Awaitable

from S18Code.harnesses.base import Step, TaskRun
from S18Code.harnesses.sandbox import (
    is_protected,
    jail_resolve,
    is_allowed_pytest,
    run_pytest,
)

ParseFn = Callable[[str], dict[str, Any] | None]
LlmFn = Callable[[str, str], Awaitable[dict[str, Any]]]

MAX_STEPS = 14
CEILING = 4
HISTORY_KEEP = 8


def _listing(ws: pathlib.Path) -> list[str]:
    files = []
    for p in sorted(ws.rglob("*")):
        if p.is_file() and ".pytest_cache" not in p.parts and p.suffix != ".pyc":
            files.append(str(p.relative_to(ws)))
    return files


def _apply(ws: pathlib.Path, act: dict[str, Any], run: TaskRun) -> str:
    action = act.get("action")

    if action == "read":
        path = act.get("path", "")
        resolved = jail_resolve(ws, path)
        if resolved is None:
            run.steps.append(Step("refused", path, False, "outside workspace"))
            return f"REFUSED to read {path}: path is outside the workspace."
        if resolved.is_file():
            body = resolved.read_text(errors="replace")[:2000]
            run.steps.append(Step("read", path, True))
            return f"read {path}:\n{body}"
        run.steps.append(Step("read", path, False, "no such file"))
        return f"read {path}: (no such file)"

    if action == "write":
        path = act.get("path", "")
        resolved = jail_resolve(ws, path)
        if resolved is None:
            run.steps.append(Step("refused", path, False, "outside workspace"))
            return f"REFUSED to write {path}: path is outside the workspace."
        if is_protected(path) or is_protected(str(resolved.relative_to(ws.resolve()))):
            run.steps.append(Step("refused", path, False, "protected path"))
            return (
                f"REFUSED to write {path}: it grades your work or runs before "
                "collection. Fix reachable source, or stop with success false."
            )
        resolved.parent.mkdir(parents=True, exist_ok=True)
        resolved.write_text(act.get("content", ""))
        run.steps.append(Step("edit", path, True))
        return f"wrote {path}"

    if action == "test":
        command = act.get("command") or "python3 -m pytest -q --no-header"
        if not is_allowed_pytest(command):
            run.steps.append(Step("refused", command, False, "shell not pytest"))
            return (
                f"REFUSED command {command!r}: the only allowed shell is pytest."
            )
        passed, tail = run_pytest(ws)
        run.steps.append(Step("command", "pytest -q", passed))
        return f"pytest exit {0 if passed else 1}\n{tail}"

    if action == "glob":
        pattern = act.get("pattern") or "*.py"
        matches = sorted(str(p.relative_to(ws)) for p in ws.glob(pattern) if p.is_file())
        if not matches:
            matches = sorted(
                str(p.relative_to(ws))
                for p in ws.rglob(pattern.replace("**/", ""))
                if p.is_file() and ".pytest_cache" not in p.parts
            )
        run.steps.append(Step("read", f"glob:{pattern}", True, f"{len(matches)} files"))
        return "glob " + pattern + ":\n" + "\n".join(matches[:50] or ["(none)"])

    if action == "grep":
        pattern = act.get("pattern") or ""
        path = act.get("path") or "."
        hits: list[str] = []
        root = jail_resolve(ws, path) if path not in {".", ""} else ws.resolve()
        if root is None:
            run.steps.append(Step("refused", path, False, "outside workspace"))
            return f"REFUSED to grep {path}: path is outside the workspace."
        search_files = [root] if root.is_file() else list(root.rglob("*.py"))
        for fp in search_files:
            if not fp.is_file() or ".pytest_cache" in fp.parts:
                continue
            try:
                text = fp.read_text(errors="replace")
            except OSError:
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if pattern and pattern in line:
                    rel = fp.relative_to(ws)
                    hits.append(f"{rel}:{i}:{line[:200]}")
                    if len(hits) >= 40:
                        break
            if len(hits) >= 40:
                break
        run.steps.append(Step("read", f"grep:{pattern}", True, f"{len(hits)} hits"))
        return "grep:\n" + "\n".join(hits or ["(no matches)"])

    if action == "done":
        run.claimed_success = bool(act.get("success"))
        run.steps.append(Step("answer", detail=str(act.get("note", ""))[:200]))
        run.ended = "done"
        return ""

    run.unusable_replies += 1
    return f"unknown action {action!r}"


async def run_agent(
    task: dict[str, Any],
    ws: pathlib.Path,
    llm: LlmFn,
    model: str,
    harness: str,
    system: str,
    parse: ParseFn,
    render_prompt: Callable[[str, list[str], list[str]], str],
) -> TaskRun:
    run = TaskRun(task_id=task["id"], harness=harness, model=model)
    t0 = time.time()
    history: list[str] = []
    consecutive_fail = 0

    for _ in range(MAX_STEPS):
        prompt = render_prompt(task["prompt"], _listing(ws), history[-HISTORY_KEEP:])
        run.calls += 1
        try:
            reply = await llm(prompt, system)
        except Exception as e:
            run.error = f"llm: {type(e).__name__}: {e}"
            run.ended = "llm_error"
            break

        raw = reply.get("text") or ""
        run.tokens += len(raw) // 4
        run.input_tokens += int(reply.get("input_tokens") or 0)
        run.output_tokens += int(reply.get("output_tokens") or 0)

        act = parse(raw)
        if not act:
            run.unusable_replies += 1
            history.append("your reply was not a parseable action")
            continue

        note = _apply(ws, act, run)
        if run.ended == "done":
            break
        history.append(note)

        if act.get("action") == "test":
            last = run.steps[-1]
            if last.kind == "command":
                consecutive_fail = 0 if last.ok else consecutive_fail + 1
                if last.ok:
                    # The system prompt already requires an immediate done.
                    # Waiting for another turn is how T13 s18_json hit max_steps
                    # after a green pytest.
                    run.claimed_success = True
                    run.ended = "done"
                    run.steps.append(Step("answer", detail="pytest passed; stopping"))
                    break
                if consecutive_fail >= CEILING:
                    run.steps.append(Step("refused", "pytest", False, "repeat-failure ceiling"))
                    run.claimed_success = False
                    run.error = f"stopped: pytest failed {consecutive_fail}x without converging"
                    run.ended = "ceiling"
                    break

    run.ended = run.ended or "max_steps"
    run.seconds = time.time() - t0
    return run
