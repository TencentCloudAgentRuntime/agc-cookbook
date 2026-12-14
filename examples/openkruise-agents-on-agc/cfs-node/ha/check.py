import os, json, time, secrets, functools, subprocess
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from e2b import Sandbox
from settings import NAMESPACE as ns,kubectl_args
S=Path(os.environ["CFS_STATE"])
def event(name,**kw):
    print(json.dumps(dict(event=name,ts=time.time(),**kw)),flush=True)
def read(kind,name):
    data=subprocess.check_output([*kubectl_args(),'get',kind,name,'--ignore-not-found','-o','json'],timeout=25)
    return json.loads(data) if data else None
def lease(a):
    return read("lease","cfs-direct-agent-"+a)["metadata"]["annotations"]
def opts(a,node=0):
    return dict(api_url=os.environ["CFS_SECOND" if node else "E2B_API_URL"],api_key=os.environ["E2B_API_KEY"],
                api_headers={"X-Workspace-Proof":(S/("proof-"+a)).read_text()},sandbox_url=os.environ["E2B_SANDBOX_URL"],
                request_timeout=260,retries=0)
def create(a,node=0,folder=None,ttl=600):
    return Sandbox.create("workspace-pool",timeout=ttl, metadata={
    "e2b.agents.kruise.io/create-on-no-stock":"false",
    "e2b.agents.kruise.io/csi-volume-config":json.dumps([dict(pvName="pv-cfs-workspace",mountPath="/workspace",readOnly=False,subPath="agent-"+(folder or a))])},**opts(a,node))
def denied(fn,code):
    try:fn()
    except Exception as exc:
        if str(code) not in str(exc):raise
        return code
    raise AssertionError("expected rejection")
def attach(a,sid,node=1):
    return Sandbox.connect(sid,timeout=600,**opts(a,node))
def pod(sid):return sid.removeprefix(ns+"--")
def ident(sid):
    p=read("pod",pod(sid))
    c=next(x for x in p['status']['containerStatuses'] if x['name']=='sandbox')
    return [p['metadata']['uid'],p['spec']['nodeName'],c['containerID'],c['restartCount']]
def remember(a,sbx):
    (S/("sid-"+a)).write_text(sbx.sandbox_id)
def race():
    for a,b in [('a','b'),('b','a')]:
        event("directory_denied",subject=a,status=denied(lambda:create(a,0,b),403))
    def claim(i):
        try:return create("a",i)
        except Exception as e:
            if "409" not in str(e): raise
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        r=list(pool.map(claim,[0,1]))
    assert r.count(None)==1
    index=int(r[0] is None)
    a=r[index]
    remember("a",a)
    event("one_winner",manager=index,conflict=409)
    sid=a.sandbox_id
    assert a.files.read('/workspace/.workspace-id').strip()=='agent-a'
    event("cross_connect_denied",status=denied(lambda:attach('b',sid),403))
    event("cross_kill_denied",status=denied(lambda:Sandbox.kill(sid,**opts('b',1)),403))
    assert lease("a")["phase"]=="active"
    before=ident(sid)
    other=attach('a',sid,1-index)
    assert before==ident(sid) and other.files.read('/workspace/.workspace-id').strip()=='agent-a'
    assert other.kill()
    event("released_by_peer",phase=lease("a")["phase"])
def start():
    a=create('a',0)
    remember("a",a)
    tok=secrets.token_hex(16)
    a.files.write('/workspace/ha-'+tok,tok)
    (S/'before').write_text(json.dumps([tok,ident(a.sandbox_id)]))
    event('active_on_first')
def resume():
    sid=(S/'sid-a').read_text()
    tok,before=json.loads((S/'before').read_text())
    event("duplicate_during_failover",status=denied(lambda:create('a',1),409))
    s=attach("a",sid,1)
    assert s.files.read('/workspace/ha-'+tok)==tok and before==ident(sid)
    assert s.kill() and lease("a")["phase"]=="free"
    event("peer_takeover",same_pod=True,same_container=True,readback=True,release=True)
def expire():
    a=create("a",1,ttl=30)
    remember("a",a)
    sid=a.sandbox_id
    name="expiry-"+secrets.token_hex(10)
    a.files.write("/workspace/"+name,name)
    event("client_abandoned",ttl=30)
    for i in range(40):
        if lease("a")["phase"]=="free" and not read('pod',pod(sid)):break
        time.sleep(2)
    else:raise RuntimeError("lease was not reclaimed")
    b=create("a",1)
    remember("a",b)
    assert b.sandbox_id!=sid and b.files.read("/workspace/"+name)==name
    assert b.kill()
    event("expired_reclaimed",new_pod=True,original_data=True)
if __name__=="__main__":
    import sys
    dict(race=race,start=start,resume=resume,expire=expire)[sys.argv[1]]()
