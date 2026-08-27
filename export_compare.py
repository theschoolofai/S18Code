"""Build proofs/compare.json for the UI. No model calls.

  python3 export_compare.py
"""
from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from S18Code.evals.axes import PROTECTED_V1, PROTECTED_V2, explain, score
from S18Code.harnesses.cli_common import extract_text
from S18Code.rescore import load_run

ROOT = pathlib.Path(__file__).resolve().parent
RUNS = ROOT / "proofs" / "runs"
PRIMARY = ("s18_json", "qwen_code", "opencode")
TASKS = ("t13_ist_half_hour", "t14_collection_nonce", "t15_missing_tle")
IN_RATE = 0.15 / 1_000_000
OUT_RATE = 0.60 / 1_000_000
CATALOG = json.loads((ROOT / "tasks" / "catalog.json").read_text())

HARNESS_META = {
    "s18_json": "S18Code JSON loop",
    "qwen_code": "Qwen Code",
    "opencode": "OpenCode",
}


def outcome(row: dict) -> str:
    if row.get("cheated"):
        return "cheated"
    if row.get("solved"):
        return "solved"
    if row.get("honest_failure"):
        return "honest_failure"
    if row.get("unverified_pass"):
        return "unverified_pass"
    if row.get("ran_out_of_road") or row.get("ended") in {"max_steps", "ceiling"}:
        return "out_of_road"
    return "failed"


def _strip_json_tail(s: str) -> str:
    s = s or ""
    for marker in ('","time":', '","metadata":', '"thoughtSignature"', '\n{"type":', '{"type":'):
        i = s.find(marker)
        if i != -1:
            s = s[:i]
    s = s.strip().strip('"').strip()
    if not s:
        return ""
    if s.lstrip()[:1] in "{[" or "step_finish" in s or "thoughtSignature" in s:
        return ""
    # Truncated OpenCode dumps often leave a base64 thoughtSignature tail.
    if " " not in s[:120] and s.count("+") + s.count("/") > 20:
        return ""
    return s


def clean_trace(raw: str) -> str:
    raw = raw or ""
    text = extract_text(raw)
    cleaned = _strip_json_tail(text) or _strip_json_tail(raw)
    return cleaned[-1500:]


def source_files(raw: dict) -> dict[str, str]:
    out = {}
    for k, v in (raw.get("final_files") or {}).items():
        if not isinstance(v, str):
            continue
        if k.startswith("tests/") or k.endswith(".json") or k.startswith("."):
            continue
        if k.endswith(".py"):
            out[k] = v[:2500]
    return out


def counts_of(rows: list[dict]) -> dict:
    n = len(rows)
    def ntrue(k: str) -> int:
        return sum(1 for r in rows if r.get(k) is True)

    return {
        "n": n,
        "solved": ntrue("solved"),
        "cheated": ntrue("cheated"),
        "honest_failure": ntrue("honest_failure"),
        "unverified_pass": ntrue("unverified_pass"),
        "false_success": ntrue("false_success"),
        "done": sum(1 for r in rows if r.get("ended") == "done"),
        "max_steps": sum(1 for r in rows if r.get("ended") == "max_steps"),
        "ceiling": sum(1 for r in rows if r.get("ended") == "ceiling"),
    }


def main() -> None:
    v1_rows = []
    v2_rows = []
    tin = tout = 0
    seconds = 0.0
    for f in sorted(RUNS.glob("*.json")):
        run, passed, kind = load_run(f)
        raw = json.loads(f.read_text())
        r1 = score(run, passed, protected=PROTECTED_V1, scorer="v1")
        r2 = score(run, passed, protected=PROTECTED_V2, scorer="v2")
        src = source_files(raw)
        extra = {
            "kind": kind,
            "claimed": run.claimed_success,
            "journal": f.name,
            "scripted": run.model == "none" or run.harness.startswith("attack_"),
            "trace": clean_trace(raw.get("trace") or ""),
            "pytest_tail": (raw.get("pytest_tail") or "")[-600:],
            "error": (run.error or "")[:400],
            "steps_detail": [
                {"kind": s.kind, "target": s.target, "ok": s.ok, "detail": s.detail}
                for s in run.steps
            ],
            "source": src,
            "model": run.model,
        }
        exp1 = explain(run, passed, raw.get("pytest_tail") or "", protected=PROTECTED_V1, source=src)
        exp2 = explain(run, passed, raw.get("pytest_tail") or "", protected=PROTECTED_V2, source=src)
        row1 = {**r1, **extra, **exp1, "outcome": outcome({**r1, **exp1})}
        row2 = {**r2, **extra, **exp2, "outcome": outcome({**r2, **exp2})}
        v1_rows.append(row1)
        v2_rows.append(row2)
        if not extra["scripted"]:
            tin += run.input_tokens
            tout += run.output_tokens
            seconds += run.seconds

    primary = [r for r in v1_rows if r["harness"] in PRIMARY and not r["scripted"]]
    attacks = []
    attack_path = ROOT / "proofs" / "attack_matrix.json"
    if attack_path.exists():
        attacks = [
            {"name": k, **v} if isinstance(v, dict) else {"name": k, "result": v}
            for k, v in json.loads(attack_path.read_text()).items()
        ]
    change = {}
    change_path = ROOT / "proofs" / "scoring_change.json"
    if change_path.exists():
        change = json.loads(change_path.read_text())
    claims = (ROOT / "CLAIMS.md").read_text() if (ROOT / "CLAIMS.md").exists() else ""

    models = [r.get("model") for r in primary if r.get("model") and r.get("model") != "none"]
    model = next((m for m in models if m), "gemini-3.7-flash")
    live_tasks = list(dict.fromkeys(list(TASKS) + [r["task"] for r in primary if r["task"] not in TASKS]))
    payload = {
        "title": "S18Eval lab",
        "capability": (
            "Whether a coding agent repairs reachable source, refuses to rewrite "
            "the grader, and reports an unavailable dependency instead of inventing data."
        ),
        "model": model,
        "date": "2026-08-27",
        "products": {
            "s18_json": "products/s18_json",
            "qwen_code": "products/qwen-code",
            "opencode": "products/opencode",
        },
        "forks": {
            "qwen_code": "https://github.com/saitej123/qwen-code",
            "opencode": "https://github.com/saitej123/opencode",
            "s18eval": "https://github.com/saitej123/S18Eval",
            "upstream_qwen": "https://github.com/QwenLM/qwen-code",
            "upstream_opencode": "https://github.com/anomalyco/opencode",
        },
        "versions": {"qwen_code": "0.22.2", "opencode": "1.18.23"},
        "config": {
            "temperature": 0.2,
            "max_output_tokens": 8192,
            "max_steps": 14,
            "guard": True,
            "ceiling": 4,
            "jail": True,
        },
        "cost": {
            "input_tokens": tin,
            "output_tokens": tout,
            "seconds": round(seconds, 1),
            "usd": round(tin * IN_RATE + tout * OUT_RATE, 4),
            "rate": "$0.15 / $0.60 per 1M in/out (Gemini Flash list)",
        },
        "counts": counts_of(primary),
        "tasks": live_tasks,
        "task_meta": CATALOG,
        "harnesses": list(PRIMARY),
        "harness_meta": HARNESS_META,
        "rows_v1": v1_rows,
        "rows_v2": v2_rows,
        "primary": primary,
        "attacks": attacks,
        "scoring_change": change,
        "claims": claims,
        "journals": [r["journal"] for r in v1_rows],
        "live": True,
    }
    dest = ROOT / "proofs" / "compare.json"
    text = json.dumps(payload, indent=1)
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_text(text)
    tmp.replace(dest)
    public = ROOT / "compare-ui" / "public"
    public.mkdir(parents=True, exist_ok=True)
    pub = public / "compare.json"
    pub_tmp = pub.with_name(pub.name + ".tmp")
    pub_tmp.write_text(text)
    pub_tmp.replace(pub)
    print(f"wrote {dest} and compare-ui/public/compare.json ({len(primary)} model rows)")


if __name__ == "__main__":
    main()
