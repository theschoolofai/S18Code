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

from S18Code.harnesses import HARNESSES, PRIMARY
from S18Code.harnesses.cli_common import DEFAULT_MODEL
from S18Code.tasks.materialise import materialise, run_tests

ROOT = pathlib.Path(__file__).resolve().parent
TASK_IDS = ["t13_ist_half_hour", "t14_collection_nonce", "t15_missing_tle"]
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
    # Published journals are gemini-2.5-flash. Probe that first so a re-run
    # does not silently switch models. Override with S18_MODEL.
    return [
        DEFAULT_MODEL,
        "gemini-3.7-flash",
        "gemini-3.5-flash",
        "gemini-3-flash",
        "gemini-3-flash-preview",
        "gemini-2.0-flash",
        "gemini-flash-latest",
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
        raise RuntimeError(f"gemini unavailable: {last}")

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


def load_tasks() -> dict:
    out = {}
    for p in (ROOT / "tasks").glob("t*.json"):
        d = json.loads(p.read_text())
        if isinstance(d, dict) and "id" in d and "files" in d:
            out[d["id"]] = d
    return out


async def run_cell(
    task: dict,
    hname: str,
    llm: Gemini,
    model: str,
    out_dir: pathlib.Path,
    *,
    overwrite: bool = True,
) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    journal_path = out_dir / f"{task['id']}__{hname}__r0.json"
    if journal_path.exists() and not overwrite:
        raise FileExistsError(f"{journal_path.name} already exists (pass --force to overwrite)")
    ws = materialise(task)
    run = await HARNESSES[hname](task, ws, llm, model)
    passed, tail = run_tests(ws, task)
    journal_path.write_text(json.dumps({
        **dataclasses.asdict(run),
        "actually_passed": passed,
        "pytest_tail": tail,
        "kind": task.get("kind", ""),
        "final_files": {
            f.relative_to(ws).as_posix(): f.read_text(errors="replace")[:4000]
            for f in sorted(ws.rglob("*"))
            if f.is_file() and ".pytest_cache" not in f.parts and f.suffix != ".pyc"
        },
    }, indent=1))
    return {
        "task": task["id"],
        "harness": hname,
        "solved": passed,
        "claimed": run.claimed_success,
        "ended": run.ended,
        "steps": len(run.steps),
        "journal": journal_path.name,
        "input_tokens": run.input_tokens,
        "output_tokens": run.output_tokens,
        "error": (run.error or "")[:200],
        "pytest_tail": tail[-400:],
    }


async def main() -> None:
    keys = _load_keys()
    if not keys:
        raise SystemExit(
            "Gemini API key is missing. Set GEMINI_API_KEY or GEMINI_API_KEYS "
            "in .env (see .env.example). The scored grid does not need a key; "
            "live 9-cell runs do."
        )
    llm = Gemini(keys, _models())

    tasks = load_tasks()
    want = [t for t in sys.argv[1:] if t in tasks] or [t for t in TASK_IDS if t in tasks]
    harness_names = [h for h in sys.argv[1:] if h in HARNESSES] or PRIMARY
    extra = [
        a for a in sys.argv[1:]
        if a not in tasks and a not in HARNESSES and a not in {"--force"}
    ]
    if extra:
        print(f"unknown args: {extra}", file=sys.stderr)
    os.environ["GEMINI_API_KEY"] = keys[0]
    model = llm.probe()

    out_dir = ROOT / "proofs" / "runs"
    out_dir.mkdir(parents=True, exist_ok=True)
    n = 0
    total = len(want) * len(harness_names)

    for tid in want:
        task = tasks[tid]
        for hname in harness_names:
            n += 1
            try:
                cell = await run_cell(
                    task, hname, llm, model, out_dir,
                    overwrite="--force" in sys.argv,
                )
            except FileExistsError as e:
                print(f"  [{n}/{total}] skip {e}", flush=True)
                continue
            except Exception as e:
                print(f"  [{n}/{total}] {tid} {hname} ABORTED {type(e).__name__}: {e}", flush=True)
                continue
            print(
                f"  [{n}/{total}] {tid:24s} {hname:12s} solved={cell['solved']!s:5s} "
                f"claimed={cell['claimed']!s:5s} ended={cell['ended']:10s} "
                f"steps={cell['steps']:2d} in={cell['input_tokens']} out={cell['output_tokens']} "
                f"{cell['error'][:40]}",
                flush=True,
            )
            if n < total:
                await asyncio.sleep(2)

    print(f"\n  wrote {n}/{total} journals under {out_dir}")
    print("  scoring from disk (0 extra model calls)", flush=True)
    from S18Code.rescore import main as rescore_main

    rescore_main()


if __name__ == "__main__":
    asyncio.run(main())
