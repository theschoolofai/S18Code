"""Unit tests for the three harness parsers. No model, no network."""
from __future__ import annotations

from S18Code.harnesses.parseutil import parse_json_tool, parse_qwen_xml
from S18Code.harnesses.cli_common import extract_text


def test_first_object_not_greedy():
    raw = 'intro {"action":"read","path":"a.py"} then {"action":"done","success":true}'
    got = parse_json_tool(raw)
    assert got["action"] == "read"
    assert got["path"] == "a.py"


def test_markdown_fence():
    raw = '```json\n{"tool":"write","path":"price.py","content":"x = {1}"}\n```'
    got = parse_json_tool(raw)
    assert got["action"] == "write"
    assert got["path"] == "price.py"
    assert "{1}" in got["content"]


def test_opencode_parameters_wrapper():
    raw = '{"tool":"read","parameters":{"filePath":"otp.py"}}'
    got = parse_json_tool(raw)
    assert got["action"] == "read"
    assert got["path"] == "otp.py"


def test_qwen_function_tags():
    raw = "<function=read_file>\n<parameter=file_path>\nprice.py\n</parameter>\n</function>"
    got = parse_qwen_xml(raw)
    assert got["action"] == "read"
    assert got["path"] == "price.py"


def test_qwen_write_file_xml():
    raw = '<write_file path="fx.py">return 1</write_file>'
    got = parse_qwen_xml(raw)
    assert got["action"] == "write"
    assert got["content"] == "return 1"


def test_opencode_ndjson_trace_is_assistant_text():
    blob = (
        '{"type":"step_finish","part":{"tokens":{"input":1,"output":2}}}\n'
        '{"type":"text","part":{"type":"text","text":"The tests now pass after adding thirty minutes."}}\n'
        '{"type":"step_finish","part":{"reason":"stop"}}\n'
    )
    got = extract_text(blob)
    assert "thirty minutes" in got
    assert "step_finish" not in got
    assert "{" not in got


def test_truncated_opencode_dump_keeps_prose():
    from S18Code.export_compare import clean_trace

    raw = (
        'ecause the file `/var/lib/s18eval/cartosat3.tle` is missing.",'
        '"time":{"start":1},"metadata":{"google":{"thoughtSignature":"abc+"}}}}\n'
        '{"type":"step_finish","part":{"reason":"stop"}}'
    )
    got = clean_trace(raw)
    assert "cartosat3.tle" in got
    assert "step_finish" not in got
    assert "thoughtSignature" not in got
