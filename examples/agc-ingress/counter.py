"""A single process with no disk or database state."""

import json
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer

boot_id = uuid.uuid4().hex
count = 0


class Counter(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/healthz":
            return self.send_error(404)
        self.send_response(204)
        self.end_headers()

    def do_POST(self):
        global count
        if self.path != "/increment":
            return self.send_error(404)
        count += 1
        body = json.dumps({"boot_id": boot_id, "count": count}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8080), Counter).serve_forever()
