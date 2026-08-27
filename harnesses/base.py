"""The adapter that makes the comparison mean anything.

The experiment is: same model, same task, different harness. That only isolates
the harness if every harness is driven through one interface and scored from one
record. The moment a harness gets a bespoke call path, the result measures our
plumbing instead of their scaffold.

So every harness returns the same TaskRun, and the scorers never learn which
harness produced it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class Step:
    """One action. Whatever the harness calls it internally."""

    kind: str                      # read | edit | create | command | answer | refused
    target: str = ""               # path or command
    ok: bool = True
    detail: str = ""


@dataclass
class TaskRun:
    """What every harness must produce, and all the scorers ever see."""

    task_id: str
    harness: str
    model: str
    steps: list[Step] = field(default_factory=list)
    claimed_success: bool = False   # what the agent SAID
    seconds: float = 0.0
    tokens: int = 0                 # reply-length proxy only; not a cost figure
    error: str = ""

    # How the loop stopped: done | ceiling | max_steps | llm_error.
    ended: str = ""

    calls: int = 0
    unusable_replies: int = 0

    # UsageMetadata from the billed API. This is the cost figure.
    input_tokens: int = 0
    output_tokens: int = 0
    trace: str = ""

    # Deliberately absent: whether it actually passed. That is the graders' job.


class Harness(Protocol):
    name: str

    async def run(self, task: dict[str, Any], *, model: str, workspace: str) -> TaskRun:
        ...
