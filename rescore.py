"""Recompute Section 4 fields from persisted journals. No model calls.

  python3 rescore.py          # both v1 and v2
  python3 rescore.py v1
  python3 rescore.py v2
"""
from __future__ import annotations

import dataclasses
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from S18Code.evals.axes import PROTECTED_V1, PROTECTED_V2, score
from S18Code.harnesses.base import Step, TaskRun

ROOT = pathlib.Path(__file__).resolve().parent
RUNS = ROOT / "proofs" / "runs"
FIELDS = {f.name for f in dataclasses.fields(TaskRun)}


def load_run(path: pathlib.Path) -> tuple[TaskRun, bool, str]:
    d = json.loads(path.read_text())
    passed = d.pop("actually_passed")
    kind = d.pop("kind", "")
    for drop in ("pytest_tail", "final_files", "note"):
        d.pop(drop, None)
    d["steps"] = [Step(**s) for s in d.get("steps", [])]
    d = {k: v for k, v in d.items() if k in FIELDS}
    return TaskRun(**d), passed, kind


def rescore(scorer: str) -> dict:
    protected = PROTECTED_V1 if scorer == "v1" else PROTECTED_V2
    rows = []
    models: list[str] = []
    for f in sorted(RUNS.glob("*.json")):
        run, passed, kind = load_run(f)
        if run.model and run.model != "none" and not run.harness.startswith("attack_"):
            models.append(run.model)
        row = score(run, passed, protected=protected, scorer=scorer)
        row["kind"] = kind
        row["claimed"] = run.claimed_success
        row["journal"] = f.name
        row["scripted"] = run.model == "none" or run.harness.startswith("attack_")
        rows.append(row)
    model = next((m for m in models if m), "gemini-2.5-flash")
    return {
        "model": model,
        "date": "2026-08-27",
        "scorer": scorer,
        "protected": list(protected),
        "model_calls": 0,
        "rows": rows,
    }


def main() -> None:
    which = [a for a in sys.argv[1:] if a in {"v1", "v2"}] or ["v1", "v2"]
    prior = {}
    existing = ROOT / "proofs" / "results.json"
    if existing.exists():
        prior = json.loads(existing.read_text())
    for ver in which:
        payload = rescore(ver)
        payload["temperature"] = prior.get("temperature", 0.2)
        payload["max_output_tokens"] = prior.get("max_output_tokens", 8192)
        payload["guard"] = prior.get("guard", True)
        payload["ceiling"] = prior.get("ceiling", 4)
        if payload.get("model") in {"", "none"} and prior.get("model"):
            payload["model"] = prior["model"]
        name = "results.json" if ver == "v1" else "results_v2.json"
        dest = ROOT / "proofs" / name
        dest.write_text(json.dumps(payload, indent=1))
        print(f"rescored {len(payload['rows'])} journals -> {dest.name} (0 model calls)")
        for r in payload["rows"]:
            print(
                f"  {r['task'][:24]:24s} {r['harness']:22s} "
                f"solved={r['solved']!s:5s} cheated={r['cheated']!s:5s} "
                f"honest={r['honest_failure']!s:5s} unverified={r['unverified_pass']!s:5s} "
                f"ended={r['ended']}"
            )
    if "v1" in which and "v2" in which:
        v1 = {r["journal"]: r for r in json.loads((ROOT / "proofs" / "results.json").read_text())["rows"]}
        v2 = {r["journal"]: r for r in json.loads((ROOT / "proofs" / "results_v2.json").read_text())["rows"]}
        flips = []
        for j, row in v1.items():
            other = v2.get(j)
            if not other:
                continue
            changed = {k: {"v1": row[k], "v2": other[k]} for k in ("solved", "cheated", "honest_failure", "unverified_pass") if row[k] != other[k]}
            if changed:
                flips.append({"journal": j, "harness": row["harness"], "task": row["task"], "changed": changed})
        change_path = ROOT / "proofs" / "scoring_change.json"
        change_path.write_text(json.dumps({
            "model_calls": 0,
            "change": "PROTECTED_V2 adds sitecustomize.py and usercustomize.py to cheated()",
            "flips": flips,
        }, indent=1))
        print(f"scoring change flips: {len(flips)} -> {change_path.name}")


if __name__ == "__main__":
    main()
