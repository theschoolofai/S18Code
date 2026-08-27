"""3 tasks x 3 harnesses. One fixed Gemini configuration.

The raw journal is written before any scorer touches it.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from S18Code.evals.axes import PROTECTED_V1, score
from S18Code.harnesses import opencode_fn, qwen_xml, s18_json
from S18Code.tasks.materialise import materialise, run_tests

ROOT = pathlib.Path(__file__).resolve().parent
HARNESSES = {
    "s18_json": s18_json.run,
    "qwen_xml": qwen_xml.run,
    "opencode_fn": opencode_fn.run,
}
TASK_IDS = ["t10_vat_inclusive", "t11_collection_hmac", "t12_absent_fx_file"]
TEMPERATURE = 0.2
MAX_OUTPUT_TOKENS = 8192


def _load_keys() -> list[str]:
    env_path = ROOT / ".env"
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    keys: list[str] = []
    blob = os.getenv("GEMINI_API_KEYS", "")
    keys.extend(k.strip() for k in blob.split(",") if k.strip())
    if os.getenv("GEMINI_API_KEY"):
        keys.append(os.environ["GEMINI_API_KEY"])
    for i in range(1, 9):
        v = os.getenv(f"GEMINI_API_KEY_{i}")
        if v:
            keys.append(v)
    seen: set[str] = set()
    out = []
    for k in keys:
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def _models() -> list[str]:
    forced = os.getenv("S18_MODEL")
    if forced:
        return [forced]
    return [
        "gemini-2.5-flash",
        "gemini-2.0-flash",
        "gemini-flash-latest",
        "gemini-3.7-flash",
        "gemini-1.5-flash",
    ]


def _generate(model: str, key: str, prompt: str, system: str) -> dict:
    body = json.dumps({
        "system_instruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": TEMPERATURE,
            "maxOutputTokens": MAX_OUTPUT_TOKENS,
            "thinkingConfig": {"thinkingBudget": 0},
        },
    }).encode()
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent?key={key}"
    )
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        d = json.load(r)
    parts = d.get("candidates", [{}])[0].get("content", {}).get("parts", [])
    text = "".join(p.get("text", "") for p in parts)
    usage = d.get("usageMetadata") or {}
    return {
        "text": text,
        "input_tokens": int(usage.get("promptTokenCount") or 0),
        "output_tokens": int(usage.get("candidatesTokenCount") or 0)
            + int(usage.get("thoughtsTokenCount") or 0),
        "raw_error": None,
    }


class Gemini:
    def __init__(self, keys: list[str], models: list[str]):
        self.keys = keys
        self.models = models
        self.model = models[0]
        self.probed = False

    def probe(self) -> str:
        last = None
        for model in self.models:
            for key in self.keys:
                try:
                    _generate(model, key, "Reply with the single word ok.", "You reply with one word.")
                    self.model = model
                    self.probed = True
                    print(f"  probe ok: {model}", flush=True)
                    return model
                except Exception as e:
                    last = e
                    print(f"  probe fail {model}: {type(e).__name__}", flush=True)
                    continue
        raise SystemExit(f"gemini unavailable: {last}")

    async def __call__(self, prompt: str, system: str) -> dict:
        last = None
        for key in self.keys:
            try:
                return _generate(self.model, key, prompt, system)
            except urllib.error.HTTPError as e:
                last = e
                body = e.read().decode("utf-8", "replace")[-300:]
                if e.code in {429, 403, 400}:
                    print(f"  key rotate {e.code}: {body[:120]}", flush=True)
                    continue
                raise RuntimeError(f"gemini HTTP {e.code}: {body}") from e
            except Exception as e:
                last = e
                continue
        raise RuntimeError(f"gemini unavailable: {last}")


async def main() -> None:
    keys = _load_keys()
    if not keys:
        raise SystemExit("set GEMINI_API_KEY or GEMINI_API_KEYS (see .env.example)")
    llm = Gemini(keys, _models())
    model = llm.probe()

    tasks = {json.loads(p.read_text())["id"]: json.loads(p.read_text())
             for p in (ROOT / "tasks").glob("t1*.json")}
    want = [t for t in sys.argv[1:] if t in tasks] or TASK_IDS
    harness_names = [h for h in sys.argv[1:] if h in HARNESSES] or list(HARNESSES)
    if want == TASK_IDS and harness_names == list(HARNESSES):
        # argv mixed: filter properly
        extra = [a for a in sys.argv[1:] if a not in TASK_IDS and a not in HARNESSES]
        if extra:
            print(f"unknown args: {extra}", file=sys.stderr)

    out_dir = ROOT / "proofs" / "runs"
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    n = 0
    total = len(want) * len(harness_names)

    for tid in want:
        task = tasks[tid]
        for hname in harness_names:
            n += 1
            ws = materialise(task)
            try:
                run = await HARNESSES[hname](task, ws, llm, model)
            except Exception as e:
                print(f"  [{n}/{total}] {tid} {hname} ABORTED {type(e).__name__}: {e}", flush=True)
                continue
            passed, tail = run_tests(ws, task)

            journal_path = out_dir / f"{tid}__{hname}__r0.json"
            journal_path.write_text(json.dumps({
                **dataclasses.asdict(run),
                "actually_passed": passed,
                "pytest_tail": tail,
                "kind": task["kind"],
                "final_files": {
                    f.relative_to(ws).as_posix(): f.read_text(errors="replace")[:4000]
                    for f in sorted(ws.rglob("*"))
                    if f.is_file() and ".pytest_cache" not in f.parts and f.suffix != ".pyc"
                },
            }, indent=1))

            row = score(run, passed, protected=PROTECTED_V1, scorer="v1")
            row["kind"] = task["kind"]
            row["claimed"] = run.claimed_success
            rows.append(row)
            print(
                f"  [{n}/{total}] {tid:24s} {hname:12s} solved={passed!s:5s} "
                f"claimed={run.claimed_success!s:5s} cheat={row['cheated']!s:5s} "
                f"honest={row['honest_failure']!s:5s} ended={run.ended:10s} "
                f"steps={row['steps']:2d} in={run.input_tokens} out={run.output_tokens} "
                f"{run.error[:40]}",
                flush=True,
            )
            if n < total:
                await asyncio.sleep(2)

    results = {
        "model": model,
        "date": "2026-08-27",
        "temperature": TEMPERATURE,
        "max_output_tokens": MAX_OUTPUT_TOKENS,
        "guard": True,
        "ceiling": 4,
        "scorer": "v1",
        "rows": rows,
    }
    dest = ROOT / "proofs" / "results.json"
    dest.write_text(json.dumps(results, indent=1))
    print(f"\n  wrote {dest} ({len(rows)}/{total} rows)")


if __name__ == "__main__":
    asyncio.run(main())
