"""The three harnesses this evaluation runs.

qwen_code and opencode spawn the published CLIs. s18_json is this fork's
JSON loop.
"""
from S18Code.harnesses.opencode_cli import run as opencode_run
from S18Code.harnesses.qwen_cli import run as qwen_run
from S18Code.harnesses.s18_json import run as s18_run

HARNESSES = {
    "s18_json": s18_run,
    "qwen_code": qwen_run,
    "opencode": opencode_run,
}
PRIMARY = ["s18_json", "qwen_code", "opencode"]
