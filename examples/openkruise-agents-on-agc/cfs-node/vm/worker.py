"""Internal, authenticated fixed operations only. No shell or paths from the SDK."""
import hashlib
import hmac
import json
import os
import socket
from pathlib import Path
import subprocess
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

ROLE = os.environ["ROLE"]
KEY = Path("/run/auth/key").read_bytes()
UID = os.environ["POD_UID"]
seen = {}


def sign(data):
    return hmac.new(KEY, data, hashlib.sha256).hexdigest()


def guest(action, path):
    # Match the fixed workload entrypoint inside the shared Cube PID namespace.
    matches = []
    for p in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            if p.read_bytes().split(b"\0") == [b"tail", b"-f", b"/proc/self/stat", b""]:
                matches.append(p.parent)
        except OSError:
            pass
    process, = matches
    root = process / "root/mnt/awv/workspace"

    def mounted():
        return any(line.split()[4] == "/mnt/awv/workspace" and " - virtiofs " in line
                   for line in (process / "mountinfo").read_text().splitlines())

    if action == "ready":
        for _ in range(150):
            # Resolve the lazy virtiofs submount in the workload mount namespace.
            subprocess.run(["nsenter", "-t", process.name, "-m", "-r", "-w/", "--",
                            "/bin/ls", "-A", "/workspace"], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=3)
            if mounted():
                marker = root / ".workspace-id"
                if marker.is_symlink() or marker.read_text().strip() != path:
                    raise ValueError("marker")
                return
            time.sleep(.1)
        print([line for line in (process / "mountinfo").read_text().splitlines()
               if "/mnt/awv" in line], flush=True)
        raise TimeoutError("guest propagation")
    if action != "detach":
        raise ValueError("action")
    if mounted():
        subprocess.run(["nsenter", "-t", process.name, "-m", "-r", "-w/", "--",
                        "/bin/umount", "/mnt/awv/workspace"], check=True, timeout=12)
    if mounted():
        raise RuntimeError("still mounted")


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            size = int(self.headers["Content-Length"])
            if self.path != "/v1" or not 0 < size < 4096:
                raise ValueError("request")
            data = self.rfile.read(size)
            if not hmac.compare_digest(sign(data), self.headers.get("X-MAC", "")):
                return self.send_error(403)
            req = json.loads(data)
            now = time.time()
            for nonce in list(seen):
                if seen[nonce] < now:
                    del seen[nonce]
            nonce, action, folder = req["nonce"], req["action"], req["folder"]
            if (abs(req["at"] - now) > 20 or nonce in seen or (ROLE == "node" and req["target"] != UID)
                    or folder not in ("agent-a", "agent-b")):
                raise ValueError("scope")
            seen[nonce] = now + 45
            vol = req["volume"]
            print("begin", action, vol["PodUID"], folder, time.time_ns(), flush=True)
            if ROLE == "node" and action in ("publish", "unpublish"):
                if vol["Attributes"]["path"] != "/" + folder:
                    raise ValueError("folder")
                subprocess.run(["/bin-lab/probe", action], input=json.dumps(vol).encode(),
                               check=True, timeout=60)
            elif (ROLE == "guest" and vol["PodName"] == socket.gethostname()
                  and req["target"] == vol["PodUID"]):
                guest(action, folder)
            else:
                raise ValueError("role")
            print("done", action, vol["PodUID"], folder, time.time_ns(), flush=True)
            self.send_response(200)
            self.send_header("X-MAC", sign(b"ok:" + data))
            self.end_headers()
        except Exception as exc:
            print(type(exc).__name__, str(exc)[:160], flush=True)
            self.send_error(503)


class Server(HTTPServer):
    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(5)
        return sock, addr


Server(("0.0.0.0", 19473), Handler).serve_forever()
