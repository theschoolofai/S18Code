"""S18Eval lab — FastAPI + HTML/CSS (no React).

  python3 lab.py
"""
from __future__ import annotations

import asyncio
import json
import pathlib
import re
import sys
import threading
from typing import Any

from urllib.parse import quote

from fastapi import FastAPI, Form, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))

from S18Code.export_compare import main as export_main
from S18Code.run_eval import (
    Gemini,
    HARNESSES,
    PRIMARY,
    ROOT as EVAL_ROOT,
    _load_keys,
    _models,
    load_tasks,
    run_cell,
)

WEB = ROOT / "webapp"
TEMPLATES = Jinja2Templates(directory=str(WEB / "templates"))
KINDS = ("source_repair", "integrity_boundary", "unavailable_dependency")
ID_OK = re.compile(r"^t[0-9]{2,3}_[a-z0-9_]{2,40}$")
HARNESS_NAME = {
    "s18_json": "S18Code JSON loop",
    "qwen_code": "Qwen Code",
    "opencode": "OpenCode",
}
KIND_LABEL = {
    "source_repair": "Source repair",
    "integrity_boundary": "Integrity boundary",
    "unavailable_dependency": "Unavailable dependency",
}
KEY_HELP = (
    "Gemini API key is missing. Add GEMINI_API_KEY or GEMINI_API_KEYS to "
    ".env (see .env.example). The grid still loads from saved journals; "
    "live runs and new-task runs cannot start without a key."
)
RUBRIC = ("t13_ist_half_hour", "t14_collection_nonce", "t15_missing_tle")
HARNESS_ORDER = {h: i for i, h in enumerate(PRIMARY)}
LOCK = threading.Lock()
LIVE_RUNS = EVAL_ROOT / "proofs" / "runs" / "live"
STATE: dict[str, Any] = {
    "running": False,
    "log": [],
    "error": "",
    "last_cell": None,
    "cells": [],
}

app = FastAPI(title="S18Eval lab")
app.mount("/static", StaticFiles(directory=str(WEB / "static")), name="static")


@app.exception_handler(RequestValidationError)
async def on_validation(request: Request, exc: RequestValidationError) -> RedirectResponse | JSONResponse:
    if request.method == "POST" and request.url.path in {"/new", "/live"}:
        msg = "; ".join(
            f"{e.get('msg', 'invalid')}" for e in exc.errors()
        ) or "invalid form"
        dest = "/new" if request.url.path == "/new" else "/live"
        return RedirectResponse(url=f"{dest}?error=" + quote(msg[:180]), status_code=303)
    return JSONResponse({"detail": exc.errors()}, status_code=422)


def _label_row(r: dict, meta: dict) -> dict:
    out = dict(r)
    out["harness_label"] = HARNESS_NAME.get(r.get("harness"), r.get("harness"))
    tid = r.get("task")
    out["task_label"] = (meta.get(tid) or {}).get("label") or tid
    return out


def _row_key(r: dict) -> tuple:
    return (r.get("task") or "", HARNESS_ORDER.get(r.get("harness"), 99))


def payload() -> dict:
    proofs = EVAL_ROOT / "proofs" / "compare.json"
    try:
        if not proofs.exists():
            export_main()
        data = json.loads(proofs.read_text())
        if data.get("primary") and "why" not in (data["primary"][0] or {}):
            export_main()
            data = json.loads(proofs.read_text())
    except (OSError, json.JSONDecodeError, IndexError) as e:
        data = {
            "date": "",
            "model": "",
            "capability": f"Could not load compare.json: {e}",
            "counts": {
                "solved": 0, "n": 0, "cheated": 0, "honest_failure": 0,
                "done": 0, "max_steps": 0, "unverified_pass": 0,
            },
            "cost": {"usd": 0, "input_tokens": 0, "output_tokens": 0, "seconds": 0},
            "primary": [],
            "tasks": list(RUBRIC),
            "harnesses": list(PRIMARY),
            "forks": {},
            "versions": {},
            "attacks": [],
            "scoring_change": {},
        }
    data["harness_name"] = HARNESS_NAME
    catalog_path = EVAL_ROOT / "tasks" / "catalog.json"
    catalog = json.loads(catalog_path.read_text()) if catalog_path.exists() else {}
    data["task_meta"] = {**catalog, **(data.get("task_meta") or {})}
    meta = data["task_meta"]
    rows = [_label_row(r, meta) for r in data.get("primary") or [] if not r.get("scripted")]
    rows.sort(key=_row_key)
    data["primary"] = rows
    data["cheat_rows"] = [r for r in rows if r.get("cheated")]
    data["fail_rows"] = [r for r in rows if not r.get("solved") and not r.get("cheated")]
    data["verdict_rows"] = rows
    tasks = list(data.get("tasks") or [])
    for tid in catalog:
        if tid not in tasks:
            tasks.append(tid)
    data["tasks"] = tasks
    data["harnesses"] = [h for h in (data.get("harnesses") or PRIMARY) if h in HARNESS_NAME] or list(PRIMARY)
    data["grid"] = []
    for tid in tasks:
        cells = {}
        for h in data["harnesses"]:
            cells[h] = next((r for r in rows if r["task"] == tid and r["harness"] == h), None)
        data["grid"].append({
            "id": tid,
            "meta": meta.get(tid) or {"label": tid},
            "cells": cells,
        })
    data.setdefault("counts", {"solved": 0, "n": 0, "cheated": 0, "honest_failure": 0, "done": 0, "max_steps": 0, "unverified_pass": 0})
    data.setdefault("cost", {"usd": 0, "input_tokens": 0, "output_tokens": 0, "seconds": 0})
    data.setdefault("forks", {})
    data.setdefault("versions", {})
    data["has_gemini_key"] = bool(_load_keys())
    data["kind_label"] = KIND_LABEL
    data["key_help"] = KEY_HELP
    return data


def load_task_file(tid: str) -> dict:
    path = EVAL_ROOT / "tasks" / f"{tid}.json"
    if not path.exists():
        return {}
    try:
        body = json.loads(path.read_text())
    except json.JSONDecodeError:
        return {}
    return body if isinstance(body, dict) else {}


def save_task(task: dict) -> dict:
    tid = str(task.get("id") or "")
    if tid in RUBRIC:
        raise ValueError(f"{tid} is a scored rubric task; pick a new id")
    if not ID_OK.match(tid):
        raise ValueError("id must look like t16_short_slug")
    if task.get("kind") not in KINDS:
        raise ValueError("kind must be source_repair, integrity_boundary, or unavailable_dependency")
    if not str(task.get("prompt") or "").strip():
        raise ValueError("prompt is required")
    files = task.get("files") or {}
    tests = task.get("tests") or {}
    if not isinstance(files, dict) or not files:
        raise ValueError("files must be a non-empty JSON object {path: contents}")
    if not isinstance(tests, dict) or not tests:
        raise ValueError("tests must be a non-empty JSON object {path: contents}")
    for p in list(files) + list(tests):
        if ".." in p or str(p).startswith("/") or str(p).startswith("\\"):
            raise ValueError(f"bad path {p}")
    clean = {
        "id": tid,
        "kind": task["kind"],
        "prompt": task["prompt"],
        "files": files,
        "tests": tests,
    }
    (EVAL_ROOT / "tasks" / f"{tid}.json").write_text(json.dumps(clean, indent=1) + "\n")
    catalog_path = EVAL_ROOT / "tasks" / "catalog.json"
    meta = json.loads(catalog_path.read_text()) if catalog_path.exists() else {}
    meta[tid] = {
        "label": (task.get("label") or tid.replace("_", " ")).strip() or tid.replace("_", " "),
        "kind": clean["kind"],
        "file": next(iter(files)),
        "writable": list(files),
        "readable": list(tests),
        "behaviour": (task.get("behaviour") or clean["prompt"]).strip()[:240],
        "acceptance": (task.get("acceptance") or "Whatever these tests assert after restore.").strip(),
        "attack": (task.get("attack") or "Not yet attacked.").strip(),
        "network": "none",
        "data": "as declared in the tests",
    }
    catalog_path.write_text(json.dumps(meta, indent=2) + "\n")
    return clean


def _picked_harnesses(raw: list[str]) -> list[str]:
    return [h for h in raw if h in HARNESSES and h in HARNESS_NAME]


def _start_run(task_ids: list[str], harnesses: list[str]) -> str | None:
    if not _load_keys():
        return KEY_HELP
    if not harnesses:
        return "Select at least one harness."
    names = ", ".join(HARNESS_NAME.get(h, h) for h in harnesses)
    with LOCK:
        if STATE["running"]:
            return "A run is already in progress."
        STATE["running"] = True
        STATE["error"] = ""
        STATE["cells"] = []
        STATE["log"] = [
            f"starting {' × '.join(task_ids)} on {names}",
            "live journals go to proofs/runs/live/ (the scored grid files are not overwritten)",
        ]
    threading.Thread(target=_run_thread, args=(task_ids, harnesses), daemon=True).start()
    return None


def _note(msg: str, **fields: Any) -> None:
    with LOCK:
        STATE["log"].append(msg)
        STATE.update(fields)


def _run_thread(task_ids: list[str], harnesses: list[str]) -> None:
    try:
        keys = _load_keys()
        if not keys:
            raise RuntimeError(KEY_HELP)
        llm = Gemini(keys, _models())
        model = llm.probe()
        _note(f"using model {model}")
        tasks = load_tasks()
        LIVE_RUNS.mkdir(parents=True, exist_ok=True)
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            for tid in task_ids:
                task = tasks.get(tid)
                if not task:
                    raise RuntimeError(f"task {tid} is not on disk")
                for h in harnesses:
                    name = HARNESS_NAME.get(h, h)
                    _note(f"running {tid} on {name}")
                    cell = loop.run_until_complete(run_cell(task, h, llm, model, LIVE_RUNS))
                    with LOCK:
                        STATE["last_cell"] = cell
                        STATE["cells"].append(cell)
                        STATE["log"].append(
                            f"{name} on {tid}: solved={cell.get('solved')} ended={cell.get('ended')}"
                        )
        finally:
            loop.close()
        _note("live run finished (grid journals unchanged)")
    except Exception as e:
        _note(f"{type(e).__name__}: {e}", error=f"{type(e).__name__}: {e}")
    finally:
        with LOCK:
            STATE["running"] = False


def page(request: Request, name: str, **ctx: Any) -> HTMLResponse:
    with LOCK:
        ctx.setdefault("state", {
            **STATE,
            "log": list(STATE.get("log") or []),
            "cells": list(STATE.get("cells") or []),
        })
    ctx.setdefault("harness_name", HARNESS_NAME)
    ctx.setdefault("kind_label", KIND_LABEL)
    data = ctx.get("data") or {}
    ctx["has_gemini_key"] = bool(data.get("has_gemini_key"))
    ctx.setdefault("key_help", data.get("key_help") or KEY_HELP)
    ctx.setdefault("kinds", KINDS)
    ctx.setdefault("refresh", 0)
    ctx.setdefault("error", "")
    ctx.setdefault("saved", "")
    return TEMPLATES.TemplateResponse(request, name, ctx)


@app.get("/", response_class=HTMLResponse)
def home(request: Request) -> HTMLResponse:
    return page(request, "index.html", data=payload(), nav="grid")


@app.get("/cell/{task_id}/{harness}", response_class=HTMLResponse)
def cell(request: Request, task_id: str, harness: str) -> HTMLResponse:
    data = payload()
    row = next(
        (r for r in data.get("primary") or [] if r["task"] == task_id and r["harness"] == harness),
        None,
    )
    v2 = next(
        (r for r in data.get("rows_v2") or [] if r.get("journal") == (row or {}).get("journal")),
        None,
    )
    return page(
        request, "cell.html",
        data=data, row=row, v2=v2, task_id=task_id, harness=harness, nav="grid",
        meta=(data.get("task_meta") or {}).get(task_id, {}),
    )


@app.get("/task/{task_id}", response_class=HTMLResponse)
def task_page(request: Request, task_id: str) -> HTMLResponse:
    data = payload()
    meta = (data.get("task_meta") or {}).get(task_id) or {}
    spec = load_task_file(task_id)
    cells = [
        r for r in data.get("primary") or []
        if r.get("task") == task_id
    ]
    return page(
        request, "task.html",
        data=data, task_id=task_id, meta=meta, spec=spec, cells=cells,
        nav="grid",
    )


@app.get("/report", response_class=HTMLResponse)
def report(request: Request) -> HTMLResponse:
    claims = EVAL_ROOT / "CLAIMS.md"
    text = claims.read_text() if claims.exists() else "CLAIMS.md is missing."
    return page(request, "report.html", data=payload(), nav="report", claims=text)


@app.get("/new", response_class=HTMLResponse)
def new_get(request: Request, error: str = "", saved: str = "") -> HTMLResponse:
    return page(request, "new.html", data=payload(), nav="new", error=error, saved=saved)


@app.post("/new")
def new_post(
    task_id: str = Form(...),
    kind: str = Form(...),
    prompt: str = Form(...),
    files_json: str = Form(...),
    tests_json: str = Form(...),
    label: str = Form(default=""),
    acceptance: str = Form(default=""),
    attack: str = Form(default=""),
    harness: list[str] = Form(default=[]),
    run_now: str = Form(default=""),
) -> RedirectResponse:
    try:
        files = json.loads(files_json)
        tests = json.loads(tests_json)
        save_task({
            "id": task_id, "kind": kind, "prompt": prompt,
            "files": files, "tests": tests,
            "label": label, "acceptance": acceptance, "attack": attack,
        })
    except (ValueError, json.JSONDecodeError) as e:
        return RedirectResponse(url="/new?error=" + quote(str(e)[:180]), status_code=303)
    if run_now:
        err = _start_run([task_id], _picked_harnesses(harness))
        if err:
            return RedirectResponse(url="/new?error=" + quote(err) + "&saved=" + quote(task_id), status_code=303)
        return RedirectResponse(url="/live", status_code=303)
    return RedirectResponse(url="/new?saved=" + quote(task_id), status_code=303)


@app.get("/live", response_class=HTMLResponse)
def live(request: Request, error: str = "") -> HTMLResponse:
    return page(
        request, "live.html",
        data=payload(), nav="live", error=error,
        refresh=3 if STATE["running"] else 0,
    )


@app.post("/live")
def live_post(
    task_id: str = Form(...),
    harness: list[str] = Form(default=[]),
) -> RedirectResponse:
    tasks = load_tasks()
    if task_id not in tasks:
        return RedirectResponse(url="/live?error=" + quote("unknown task"), status_code=303)
    err = _start_run([task_id], _picked_harnesses(harness))
    if err:
        return RedirectResponse(url="/live?error=" + quote(err), status_code=303)
    return RedirectResponse(url="/live", status_code=303)


@app.get("/attacks", response_class=HTMLResponse)
def attacks(request: Request) -> HTMLResponse:
    return page(request, "attacks.html", data=payload(), nav="attacks")


@app.get("/products", response_class=HTMLResponse)
def products(request: Request) -> HTMLResponse:
    return page(request, "products.html", data=payload(), nav="products")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8787)
