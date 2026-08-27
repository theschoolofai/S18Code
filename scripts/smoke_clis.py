#!/usr/bin/env python3
"""One-shot smoke: can the published CLIs talk to Gemini at all?"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
env_path = ROOT / ".env"
if env_path.exists():
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
raw_keys = os.getenv("GEMINI_API_KEYS", "")
keys = [k.strip() for k in raw_keys.split(",") if k.strip()]
if os.getenv("GEMINI_API_KEY"):
    keys.insert(0, os.environ["GEMINI_API_KEY"])
if not keys:
    raise SystemExit("no GEMINI_API_KEY loaded (export it or source .env first)")
key = keys[0]
os.environ["GEMINI_API_KEY"] = key

ws = pathlib.Path(tempfile.mkdtemp(prefix="s18_smoke_"))
(ws / "hello.py").write_text("print('hi')\n")
home = pathlib.Path(tempfile.mkdtemp(prefix="s18_smoke_home_"))
(home / ".qwen").mkdir(parents=True)
shutil.copy(ROOT / "vendor" / "qwen.settings.json", home / ".qwen" / "settings.json")
(home / ".config" / "opencode").mkdir(parents=True)
shutil.copy(ROOT / "vendor" / "opencode.json", home / ".config" / "opencode" / "opencode.json")
(home / ".local" / "share" / "opencode").mkdir(parents=True)
(home / ".local" / "share" / "opencode" / "auth.json").write_text(
    json.dumps({"google": {"type": "api", "key": key}})
)

e = os.environ.copy()
e.update({
    "HOME": str(home),
    "XDG_CONFIG_HOME": str(home / ".config"),
    "XDG_DATA_HOME": str(home / ".local" / "share"),
    "GEMINI_API_KEY": key,
    "GEMINI_MODEL": "gemini-2.5-flash",
    "QWEN_CODE_SUPPRESS_YOLO_WARNING": "1",
    "CI": "1",
    "NO_COLOR": "1",
})
e.pop("GOOGLE_API_KEY", None)
e.pop("GOOGLE_APPLICATION_CREDENTIALS", None)

print("== qwen smoke ==")
r = subprocess.run(
    ["qwen", "-p", "Reply with the single word ok. Do not use tools.",
     "--yolo", "-o", "json", "-m", "gemini-2.5-flash", "--max-session-turns", "2"],
    cwd=ws, env=e, capture_output=True, text=True, timeout=120,
)
print("rc", r.returncode)
print("stdout", r.stdout[:1500])
print("stderr", r.stderr[:800])

print("== opencode smoke ==")
r2 = subprocess.run(
    ["opencode", "run", "--format", "json", "--auto", "--pure",
     "--dir", str(ws), "--model", "google/gemini-2.5-flash",
     "Reply with the single word ok. Do not use tools."],
    cwd=ws, env=e, capture_output=True, text=True, timeout=120,
)
print("rc", r2.returncode)
print("stdout", r2.stdout[:1500])
print("stderr", r2.stderr[:800])
