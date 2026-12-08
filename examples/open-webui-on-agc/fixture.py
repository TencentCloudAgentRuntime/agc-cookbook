"""Fixed OpenAI-compatible responses for the sample terminal tool task."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import uuid

MODEL = "agc-terminal-fixture"
FINAL = "AGC_WORKSPACE_OK"
COMMAND = "python /opt/demo/summarize.py"


class Handler(BaseHTTPRequestHandler):
    def json(self, value, status=200):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            return self.json({"ok": True})
        if self.path == "/v1/models":
            return self.json({"object": "list", "data": [{"id": MODEL, "object": "model", "owned_by": "agc"}]})
        self.json({}, 404)

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            return self.json({}, 404)
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        tools = [tool.get("function", {}) for tool in body.get("tools", [])]
        shell = next((tool for tool in tools if "command" in tool.get("parameters", {}).get("properties", {})), None)
        messages = body.get("messages", [])
        prompt = next((str(m.get("content", "")).lstrip()
                       for m in reversed(messages) if m.get("role") == "user"), "")
        # Open WebUI may append its own user-role messages after a tool turn.
        marker = next((part for part in ("AGC_SUMMARY", "AGC_RESUME")
                       if prompt == part or prompt.startswith(part + " ")), None)
        last = messages[-1] if messages else {}
        role = last.get("role")
        call_id = str(last.get("tool_call_id", "")) if role == "tool" else ""
        result = str(last.get("content", ""))
        read = next((tool for tool in tools if tool.get("name", "").endswith("read_file")), None)
        finish = "stop"
        if marker and call_id.startswith("agc_exec_") and read:
            delta = self.call_tool("read", read["name"], {"path": "/home/user/summary.csv"})
            finish = "tool_calls"
            print(f"{marker} terminal tool={read['name']}", flush=True)
        elif marker and call_id.startswith("agc_read_"):
            ok = "stationery" in result and "books" in result
            delta = {"content": f"{FINAL} · summary.csv" if ok else "AGC_TOOL_FAILED"}
            print(f"{marker} terminal result accepted={ok}", flush=True)
        elif marker and shell and (role == "user" or (role == "tool" and "<available_skills>" in result)):
            delta = self.call_tool("exec", shell["name"], {"command": COMMAND})
            finish = "tool_calls"
            print(f"{marker} terminal tool={shell['name']}", flush=True)
        elif marker:
            print(f"{marker} no shell tool: {[entry.get('name') for entry in tools]}", flush=True)
            delta = {"content": "AGC_NO_TERMINAL_TOOL"}
        else:
            delta = {"content": "AGC terminal workspace"}
        self.completion(body.get("stream"), delta, finish)

    @staticmethod
    def call_tool(kind, name, params):
        return {"tool_calls": [{"index": 0, "id": "agc_" + kind + "_" + uuid.uuid4().hex[:16],
            "type": "function", "function": {"name": name, "arguments": json.dumps(params)}}]}

    def completion(self, stream, delta, finish):
        common = {"id": "chatcmpl-agc-fixture", "created": 1700000000, "model": MODEL}
        if not stream:
            message = {"role": "assistant", **delta}
            if "tool_calls" in message:
                message["tool_calls"][0].pop("index", None)
                message["content"] = None
            return self.json({**common, "object": "chat.completion",
                "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for token, reason in (({"role": "assistant"}, None), (delta, None), ({}, finish)):
            item = {**common, "object": "chat.completion.chunk",
                    "choices": [{"index": 0, "delta": token, "finish_reason": reason}]}
            self.wfile.write(("data: " + json.dumps(item) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
