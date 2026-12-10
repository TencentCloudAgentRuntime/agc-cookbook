"""AgentScope Service and its AGC-specific workspace Pod settings."""
import os
import re
import secrets

from agentscope.app import create_app
from agentscope.app.message_bus import RedisMessageBus
from agentscope.app.storage import RedisStorage
from agentscope.app.workspace_manager import IsolationPolicy, K8sWorkspaceManager
from agentscope.workspace import K8sWorkspace
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

UID = 10001


class CubeWorkspace(K8sWorkspace):
    _gateway_home = "/opt/agentscope-gateway"
    desired_node = None

    async def _create_pod(self) -> None:
        # Delegate Pod/PVC lifecycle and naming to AgentScope. Apply task-local
        # security and scheduling before the API call on this client only.
        original = self._v1.create_namespaced_pod

        async def create(namespace, body):
            body.spec.runtime_class_name = "cube"
            body.spec.automount_service_account_token = False
            from kubernetes_asyncio import client
            body.spec.security_context = client.V1PodSecurityContext(
                run_as_non_root=True,
                run_as_user=UID,
                run_as_group=UID,
                fs_group=UID,
                fs_group_change_policy="OnRootMismatch",
                seccomp_profile=client.V1SeccompProfile(type="RuntimeDefault"),
            )
            body.spec.containers[0].security_context = client.V1SecurityContext(
                allow_privilege_escalation=False,
                capabilities=client.V1Capabilities(drop=["ALL"]),
            )
            if self.desired_node:
                body.spec.node_selector = {
                    **(body.spec.node_selector or {}),
                    "kubernetes.io/hostname": self.desired_node,
                }
            return await original(namespace, body)

        self._v1.create_namespaced_pod = create
        try:
            await super()._create_pod()
        finally:
            self._v1.create_namespaced_pod = original


class CubeWorkspaceManager(K8sWorkspaceManager):
    def __init__(self, settings):
        self.settings = settings
        self.placement = {}
        super().__init__(isolation=IsolationPolicy.PER_SESSION, **settings)

    async def _build_and_start(self, *, workspace_id):
        workspace = CubeWorkspace(workspace_id=workspace_id, **self.settings)
        workspace.desired_node = self.placement.get(workspace_id)
        try:
            await workspace.initialize()
        except BaseException:
            await self._dispose_uninitialized(workspace)
            raise
        return workspace


selector = {"kubernetes.io/arch": "amd64", "agc.cloud.tencent.com/cube-ready": "true"}
if os.getenv("CUBE_SOURCE_NODE"):
    selector["kubernetes.io/hostname"] = os.environ["CUBE_SOURCE_NODE"]
manager = CubeWorkspaceManager({
    "namespace": os.environ["POD_NAMESPACE"],
    "image": os.environ["WORKSPACE_IMAGE"],
    "image_pull_secrets": [os.environ["IMAGE_PULL_SECRET"]] if os.getenv("IMAGE_PULL_SECRET") else [],
    "storage_class": os.getenv("AWV_STORAGE_CLASS", "awv-btrfs"),
    "storage_size": os.getenv("AWV_SIZE", "10Gi"),
    "node_selector": selector,
    "service_account": "workspace",
    "resources": {"requests": {"cpu": "100m", "memory": "256Mi"}, "limits": {"cpu": "1", "memory": "1024Mi"}},
    "delete_pvc_on_close": False,
})
redis = {"host": os.getenv("REDIS_HOST", "redis"), "port": int(os.getenv("REDIS_PORT", "6379")),
         "password": os.environ["REDIS_PASSWORD"]}
app = create_app(
    RedisStorage(**redis), RedisMessageBus(db=1, **redis), manager,
    enable_index_worker=False, enable_channel_worker=False, enable_scheduler=False,
    download_secret=os.environ["DOWNLOAD_SECRET"],
)
identities = {name: os.environ[f"DEMO_TOKEN_{name.upper()}"] for name in ("a", "b")}
ops_token = os.environ["DEMO_TOKEN_OPS"]


@app.middleware("http")
async def authenticate(request: Request, call_next):
    path = request.url.path.rstrip("/")
    if path == "/health":
        request.scope["headers"] = [(k, v) for k, v in request.scope["headers"] if k != b"x-user-id"]
        request.scope["headers"].append((b"x-user-id", b"probe"))
        return await call_next(request)
    if path == "/fixture/v1/chat/completions":
        return await call_next(request)
    auth = request.headers.get("authorization", "")
    if not auth.startswith("Bearer "):
        return JSONResponse({"detail": "Sign-in required"}, status_code=401)
    supplied = auth.removeprefix("Bearer ")
    if path == "/ops/park":
        if not secrets.compare_digest(supplied, ops_token):
            return JSONResponse({"detail": "Operator access required"}, status_code=403)
        return await call_next(request)
    matches = [user for user, token in identities.items() if secrets.compare_digest(supplied, token)]
    if not matches:
        return JSONResponse({"detail": "Sign-in required"}, status_code=401)
    if request.method == "POST" and path == "/sessions":
        try:
            data = await request.json()
        except ValueError:
            return JSONResponse({"detail": "A JSON object is required"}, status_code=400)
        if not isinstance(data, dict) or data.get("workspace_id"):
            return JSONResponse({"detail": "Workspace placement is assigned by the service"}, status_code=400)
    if not (
        (request.method == "POST" and path in {"/credential", "/agent", "/sessions", "/chat"})
        or (request.method == "PATCH" and re.fullmatch(r"/sessions/[^/]+", path))
        or (request.method == "GET" and (
            path == "/workspace/files" or re.fullmatch(r"/sessions/[^/]+/(messages|status|stream)", path)
        ))
    ):
        return JSONResponse({"detail": "Route is outside the private demo"}, status_code=404)
    request.scope["headers"] = [(k, v) for k, v in request.scope["headers"] if k != b"x-user-id"]
    request.scope["headers"].append((b"x-user-id", matches[0].encode()))
    return await call_next(request)


class ParkRequest(BaseModel):
    user_id: str
    agent_id: str
    session_id: str
    target_node: str


@app.post("/ops/park")
async def park(spec: ParkRequest, request: Request):
    # This demo operation is used after the client observes an idle session.
    if spec.target_node not in os.environ.get("CUBE_TARGET_NODES", "").split(","):
        raise HTTPException(400, "Node is outside the demo placement list")
    record = await request.app.state.storage.get_session(spec.user_id, spec.agent_id, spec.session_id)
    if record is None or record.agent_id != spec.agent_id:
        raise HTTPException(404, "Demo session not found")
    status = await request.app.state.session_service.get_session_status(spec.user_id, spec.agent_id, spec.session_id)
    if status.value != "idle":
        raise HTTPException(409, "Wait for the session to become idle")
    workspace_id = record.config.workspace_id
    if workspace_id not in manager._cache:
        raise HTTPException(409, "Workspace is not active in this service")
    manager.placement[workspace_id] = spec.target_node
    await manager.close(workspace_id)
    return {"workspace_id": workspace_id, "parked": True}


FIXTURE_MODEL = "agc-order-fixture"

@app.post("/fixture/v1/chat/completions")
async def fixture(request: Request):
    if request.headers.get("authorization") != "Bearer " + os.environ["FIXTURE_TOKEN"]:
        raise HTTPException(401)
    body = await request.json()
    if body.get("model") != FIXTURE_MODEL:
        raise HTTPException(400, "Unsupported fixture model")
    from fixture import completion
    return completion(body)
