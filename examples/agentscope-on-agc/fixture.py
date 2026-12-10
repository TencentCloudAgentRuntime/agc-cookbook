"""Deterministic OpenAI-compatible responses for the two order repair tasks."""
import json
import re
import shlex
import time
import uuid

from fastapi.responses import StreamingResponse

BROKEN = """def summarize(orders):
    return sum(amount for _, amount in orders)
"""
FIXED = """def summarize(orders):
    amounts = {}
    for order_id, amount in orders:
        amounts.setdefault(order_id, amount)
    return sum(amounts.values())
"""
TESTS = """import unittest
from orders import summarize

class OrderTests(unittest.TestCase):
    def test_ignores_replayed_order(self):
        self.assertEqual(summarize([("a", 7), ("a", 7), ("b", 3)]), 10)

    def test_keeps_distinct_orders(self):
        self.assertEqual(summarize([("a", 7), ("b", 3)]), 10)
"""


def python(code):
    return "python -c " + shlex.quote(code)


def completion(body):
    messages = body.get("messages", [])
    marker = None
    tool_count = 0
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if message.get("role") != "user":
            continue
        tasks = re.findall(
            r"\b(AGC_REPAIR_[AB]) Repair order deduplication|\b(AGC_RESUME_[AB]) Run the saved order tests",
            str(message.get("content", "")),
        )
        if tasks:
            repair, resume = tasks[-1]
            marker = repair or resume
            tool_count = sum(message.get("role") == "tool" for message in messages[index + 1:])
            break
    bash = next((item["function"]["name"] for item in body.get("tools", [])
                 if item.get("function", {}).get("name", "").lower() == "bash"), None)

    finish = "stop"
    delta = {"content": "Send a demo order task to run the AgentScope validation fixture."}
    if marker and not bash:
        delta = {"content": "DEMO_TOOL_MISSING"}
    elif marker and "_REPAIR_" in marker and tool_count < 2:
        key = marker[-1]
        if tool_count == 0:
            code = ("from pathlib import Path as P; "
                    f"P('orders.py').write_text({BROKEN!r}); "
                    f"P('test_orders.py').write_text({TESTS!r})")
            command = python(code) + " && python -m unittest discover -v"
            delta = tool(bash, command, "Seed the sample and run failing tests")
        else:
            code = ("from pathlib import Path as P; "
                    f"P('orders.py').write_text({FIXED!r})")
            receipt = f"workspace-{key}: two order tests passed"
            command = (" && ".join([
                python(code), "python -m unittest discover -v",
                python(f"from pathlib import Path as P; P('result.txt').write_text({receipt!r} + chr(10))"),
            ]))
            delta = tool(bash, command, "Fix deduplication and write the test result")
        finish = "tool_calls"
    elif marker and "_RESUME_" in marker and tool_count == 0:
        key = marker[-1]
        code = ("from pathlib import Path as P; p=P('result.txt'); "
                f"assert p.read_text().startswith('workspace-{key}:'); "
                "P('resumed.txt').write_text(p.read_text())")
        command = "python -m unittest discover -v && " + python(code)
        delta = tool(bash, command, "Re-run tests and check the original result")
        finish = "tool_calls"
    elif marker:
        delta = {"content": "AGC_TASK_REPORTED " + marker + ". Check the sandbox test result."}

    common = {"id": "chatcmpl-" + uuid.uuid4().hex, "created": int(time.time()), "model": body["model"]}
    if not body.get("stream"):
        choice = {"index": 0, "message": {"role": "assistant", **delta}, "finish_reason": finish}
        return {**common, "object": "chat.completion", "choices": [choice]}

    def stream():
        for content, reason in (({"role": "assistant"}, None), (delta, None), ({}, finish)):
            chunk = {**common, "object": "chat.completion.chunk",
                     "choices": [{"index": 0, "delta": content, "finish_reason": reason}]}
            yield "data: " + json.dumps(chunk) + "\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")


def tool(name, command, description):
    return {"tool_calls": [{"index": 0, "id": "call_" + uuid.uuid4().hex[:20], "type": "function",
        "function": {"name": name, "arguments": json.dumps({"command": command, "description": description})}}]}
