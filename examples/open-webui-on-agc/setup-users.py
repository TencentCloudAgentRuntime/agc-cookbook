"""Create ordinary test users and scope each direct machine connection to one user."""
import argparse
import json
import os
from pathlib import Path
import secrets
from urllib.error import HTTPError
from urllib.request import Request, urlopen

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("base")
p.add_argument("state", type=Path)
p.add_argument("--mode", choices=("dual", "checkpoint"), default="dual")
args = p.parse_args()
os.umask(0o077)


def api(method, url, data=None, token=None, accepted=(200,)):
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    request = Request(args.base.rstrip("/") + url, method=method, headers=headers,
                      data=json.dumps(data).encode() if data is not None else None)
    try:
        with urlopen(request, timeout=20) as response:
            status, result = response.status, json.load(response)
    except HTTPError as error:
        status = error.code
        result = json.load(error)
    if status not in accepted:
        raise RuntimeError(f"{method} {url} returned {status}")
    return status, result


def creds(name):
    password = args.state / f"{name}.password"
    if not password.exists():
        password.write_text(secrets.token_urlsafe(22))
    return {"email": f"{name}@example.com", "password": password.read_text().strip()}


def sign_in(auth):
    return api("POST", "/api/v1/auths/signin", auth)[1]


admin = sign_in(creds("admin"))["token"]
machines = []
users = {}
grants = []
for key in (("a", "b") if args.mode == "dual" else ("pause",)):
    auth = creds(key)
    api("POST", "/api/v1/auths/add", {**auth, "role": "user", "name": f"Demo {key.upper()}",
        "profile_image_url": "/user.png"}, admin, accepted=(200, 400))
    user = sign_in(auth)
    assert user["role"] == "user"
    ident = "terminal-" + key
    users[key] = user["token"]
    grants.append({"principal_type": "user", "principal_id": user["id"], "permission": "read"})
    machines.append({"id": ident, "name": f"Workspace {key.upper()}", "url": f"http://{ident}:8000",
        "key": (args.state / (key + ".terminal")).read_text().strip(), "auth_type": "bearer", "enabled": True,
        "config": {"access_grants": [{"principal_type": "user", "principal_id": user["id"], "permission": "read"}]}})
api("POST", "/api/v1/configs/machines", {"MACHINE_CONNECTIONS": machines}, admin)
model_id = os.getenv("DEMO_MODEL_ID", "agc-terminal-fixture")
private_model = {"id": model_id, "name": model_id, "meta": {}, "params": {}, "access_grants": grants}
status, _ = api("POST", "/api/v1/models/create", private_model, admin, accepted=(200, 401))
if status == 401:
    api("POST", "/api/v1/models/model/access/update", {"id": model_id, "access_grants": grants}, admin)
for key, token in users.items():
    name = "terminal-" + key
    other = [s["id"] for s in machines if s["id"] != name]
    _, choices = api("GET", "/api/v1/machines/", token=token)
    assert [m["id"] for m in choices] == [name]
    api("GET", f"/api/v1/machines/{name}/health", token=token)
    for ident in other:
        denied, _ = api("GET", f"/api/v1/machines/{ident}/files/cwd", token=token, accepted=(403, 404))
        print(f"{key} cannot access {ident} files: HTTP {denied}")
    models = api("GET", "/api/models", token=token)[1]
    assert model_id in {entry["id"] for entry in models["data"]}
    print(f"{key}: authorized healthy machine and model ready")
