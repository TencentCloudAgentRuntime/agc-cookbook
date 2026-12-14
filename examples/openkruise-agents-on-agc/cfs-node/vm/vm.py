"""Compare a process-generated nonce with the pre-pause observation on the test host."""
import json
import secrets
import shlex
import subprocess
import time

from check import create, attach, lease, denied, pod, read, ident, remember, event, S
from settings import kubectl_args


def snapshot():
    rows=json.loads(subprocess.check_output([*kubectl_args(),"get","pods","-l","placement=cfs-workload","-o","json"],timeout=25))["items"]
    return {p["metadata"]["uid"] for p in rows if not p["metadata"].get("deletionTimestamp") and all(c["ready"] for c in p["status"].get("containerStatuses",[])) and p["status"].get("containerStatuses")}


def external(folder,path,value):
    actual=subprocess.check_output([*kubectl_args(),"exec","cfs-node-reader","--","cat","/check/"+folder+"/"+path.split("/")[-1]],timeout=30).decode()
    assert actual==value


worker = """import os,socket,secrets,json
seed=secrets.token_hex(24)
counter=41
with socket.socket() as s:
    s.bind(('127.0.0.1',37661))
    s.listen()
    while True:
        c,_=s.accept()
        with c:
            c.sendall(json.dumps([os.getpid(),seed,counter]).encode())
            counter+=1
"""


def probe(s):
    cmd="""import socket
with socket.create_connection(('127.0.0.1',37661),timeout=3) as c:print(c.recv(4096).decode())"""
    return json.loads(s.commands.run('python -c '+shlex.quote(cmd)).stdout)


def run():
    ready=snapshot()
    a=create("a",0)
    remember('vm',a)
    sid=a.sandbox_id
    name=pod(sid)
    box=read("sandbox",name)["metadata"]["uid"]
    before=ident(sid)
    assert before[0] in ready and a.files.read('/workspace/.workspace-id').strip()=='agent-a'
    event('warm_claim',preheated=True,uid=before[0],node=before[1])
    tag=secrets.token_hex(12)
    path="/workspace/vm-"+tag
    a.files.write(path,tag)
    a.files.write("/tmp/"+tag,tag)
    cmd="import subprocess as sp,sys; sp.Popen([sys.executable,'-c',"+repr(worker)+"],start_new_session=True,stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.DEVNULL)"
    a.commands.run("sync; python -c "+shlex.quote(cmd))
    time.sleep(1)
    pid,seed,counter=probe(a)
    assert counter==41 and a.files.read(path)==tag
    (S/'vm-before').write_text(json.dumps([sid,box,before,tag,pid,seed]))
    external("agent-a",path,tag)
    event('pause_start',pid=pid,counter=counter)
    assert a.pause()
    assert lease("a")["phase"]=="paused"
    assert read("pod",name) is None
    snap=read("podsnapshot","agc-"+before[0])
    assert snap["spec"]["sourcePodRef"]["uid"]==before[0] and snap["status"]["restorable"]
    event("paused",snapshot=snap["status"]["phase"],mode=snap["spec"]["mode"],blocked=denied(lambda:create('a',1),409))
    reconnect()


def reconnect():
    sid,box,before,tag,pid,seed=json.loads((S/'vm-before').read_text())
    name=pod(sid)
    s=attach('a',sid,1)
    after=ident(sid)
    op=read("podrestore","agc-"+before[0])
    assert op["status"]["phase"]=="Ready" and op["status"]["targetUID"]==after[0]
    assert after[0]!=before[0] and before[1]!=after[1]
    assert read("sandbox",name)["metadata"]["uid"]==box and s.sandbox_id==sid
    event('restored',uid=after[0],node=after[1],same_sandbox=True)
    assert probe(s)==[pid,seed,42]
    assert s.files.read('/tmp/'+tag)==tag and s.files.read('/workspace/vm-'+tag)==tag
    s.files.write("/workspace/vm-after-"+tag,tag)
    assert s.files.read("/workspace/vm-after-"+tag)==tag
    external("agent-a","vm-after-"+tag,tag)
    assert s.files.read('/workspace/.workspace-id').strip()=='agent-a'
    event('continuity',independent_reader=True,pid=pid,counter=42,same_ram=True,same_rootfs=True,cfs=True)
    assert s.kill() and lease("a")["phase"]=="free"
    event("released")


if __name__ == "__main__":
    run()
