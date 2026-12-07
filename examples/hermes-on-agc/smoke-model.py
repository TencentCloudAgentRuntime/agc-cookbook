import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = "agc-hermes-smoke"
TOTAL = """awk -F, 'NR>1 && $2=="paid" {total+=$3} END {print "status,amount"; print "paid," total}' /workspace/orders.csv"""
REGIONS = """test -s /workspace/summary.csv && awk -F, 'NR>1 && $2=="paid" {sum[$1]+=$3} END {print "region,amount"; print "north," sum["north"]; print "south," sum["south"]}' /workspace/orders.csv"""


def response(body):
    messages = body.get("messages", [])
    users = [str(m.get("content", "")) for m in messages if m["role"] == "user"]
    prompt = users[-1] if users else ""
    if "AGC-HERMES-REGIONS" in prompt:
        if not any("AGC-HERMES-TOTAL" in text for text in users[:-1]):
            return {
                "content": "Fixture could not find the previous session turn."
            }, "stop"
        command, artifact, csv, answer = (
            REGIONS,
            "/workspace/by-region.csv",
            "region,amount\nnorth,42\nsouth,8\n",
            "North 42, south 8. /workspace/by-region.csv",
        )
    elif "AGC-HERMES-TOTAL" in prompt:
        command, artifact, csv, answer = (
            TOTAL,
            "/workspace/summary.csv",
            "status,amount\npaid,50\n",
            "Paid total 50. /workspace/summary.csv",
        )
    else:
        return {"content": "AGC Hermes fixture ready."}, "stop"
    suffix = "regions" if command == REGIONS else "total"
    tools = {t.get("function", {}).get("name") for t in body.get("tools", [])}
    if not {"terminal", "read_file", "write_file"}.issubset(tools):
        return {
            "content": "Hermes must advertise terminal, read_file and write_file."
        }, "stop"

    last = messages[-1]
    if last["role"] != "tool":
        return tool_call(suffix, "terminal", {"command": command, "timeout": 30})
    call_id = last.get("tool_call_id")
    result = last.get("content", "")
    if call_id == f"call_agc_{suffix}":
        if not all(line in result for line in csv.splitlines()):
            return {"content": "Fixture did not see the expected CSV rows."}, "stop"
        # Read the existing file first so repeat runs can establish a write baseline.
        return tool_call(f"baseline_{suffix}", "read_file", {"path": artifact})
    if call_id == f"call_agc_baseline_{suffix}":
        return tool_call(
            f"write_{suffix}", "write_file", {"path": artifact, "content": csv}
        )
    if call_id == f"call_agc_write_{suffix}":
        if json.loads(result).get("verified") is True:
            return {"content": answer}, "stop"
        return {"content": "Hermes did not verify the CSV write."}, "stop"
    return {"content": "Unexpected tool response."}, "stop"


def tool_call(suffix, name, args):
    return {
        "tool_calls": [
            {
                "id": f"call_agc_{suffix}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
        ]
    }, "tool_calls"


class ModelHandler(BaseHTTPRequestHandler):
    def send_json(self, doc, status=200):
        data = json.dumps(doc).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":
            self.send_json({"status": "ok"})
        elif self.path == "/v1/models":
            self.send_json(
                {
                    "object": "list",
                    "data": [
                        {"id": MODEL, "object": "model", "owned_by": "agc-fixture"}
                    ],
                }
            )
        else:
            self.send_json({"error": "unknown path"}, 404)

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self.send_json({"error": "unknown path"}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 1024 * 1024:
                raise ValueError
            body = json.loads(self.rfile.read(length))
        except ValueError:
            self.send_json({"error": "invalid request"}, 400)
            return
        delta, finish = response(body)
        meta = {
            "id": f"chatcmpl-{time.time_ns()}",
            "created": int(time.time()),
            "model": MODEL,
        }
        if body.get("stream"):
            if "tool_calls" in delta:
                delta["tool_calls"] = [
                    {"index": i, **call} for i, call in enumerate(delta["tool_calls"])
                ]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for chunk, reason in [
                ({"role": "assistant"}, None),
                (delta, None),
                ({}, finish),
            ]:
                data = {
                    **meta,
                    "object": "chat.completion.chunk",
                    "choices": [{"index": 0, "delta": chunk, "finish_reason": reason}],
                }
                self.wfile.write(f"data: {json.dumps(data)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            return
        self.send_json(
            {
                **meta,
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": None, **delta},
                        "finish_reason": finish,
                    }
                ],
            }
        )


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), ModelHandler).serve_forever()
