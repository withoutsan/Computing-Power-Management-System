"""Local Docker GPU provider. Only the host service has access to Docker."""
from datetime import datetime, timezone
import csv
import os
import logging
import finance
import re
from pathlib import Path
import secrets
import shutil
import subprocess
from time import monotonic, sleep
import urllib.request

from db import connect

IMAGE = "campus-gpu-lab:1"
NETWORK = "campus-gpu-local-v1"
VOLUME_LABEL = "campus.storage=workspace-v1"
DOCKER = shutil.which("docker") or str(Path(os.getenv("LOCALAPPDATA",""))/"Programs/DockerDesktop/resources/bin/docker.exe")
SAMPLE = ["nvidia-smi","--query-gpu=uuid,utilization.gpu,memory.used,memory.total","--format=csv,noheader,nounits"]

def command(args, timeout=15):
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8",errors="replace",
                          timeout=timeout,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))

def docker(*args, timeout=15):
    result=command([DOCKER,*map(str,args)],timeout)
    if result.returncode:
        raise RuntimeError("Docker 操作失败："+result.stderr.strip()[:300])
    return result.stdout.strip()

def attach():
    report=command(["nvidia-smi","--query-gpu=uuid,name,memory.total","--format=csv,noheader,nounits"])
    if report.returncode:
        raise RuntimeError("无法读取本机 GPU")
    uuid,model,mib=next(csv.reader(report.stdout.splitlines(),skipinitialspace=True))
    docker("image","inspect","--format","{{.Id}}",IMAGE)
    if NETWORK not in docker("network","ls","--format","{{.Name}}").splitlines():
        docker("network","create","--driver","bridge","--opt","com.docker.network.bridge.enable_icc=false",NETWORK)
    if docker("network","inspect","--format",'{{index .Options "com.docker.network.bridge.enable_icc"}}',NETWORK)!="false":
        raise RuntimeError("实例网络需要关闭容器间直连")
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
        cpu=winreg.QueryValueEx(key,"ProcessorNameString")[0].strip()
    with connect() as c:
        c.execute("SELECT pg_advisory_xact_lock(483916)")
        node=c.execute("SELECT device FROM gpu_nodes WHERE uuid=%s",(uuid,)).fetchone()
        if node:return node["device"]
        d=c.execute("""INSERT INTO devices(owner,model,kind,cores,memory,vram,cpu_model,price,opens,closes)
            SELECT id,%s,'GPU',2,2,%s,%s,0.80,date_trunc('minute',now()),now()+interval '90 days'
            FROM users WHERE name='admin' RETURNING id""",(model,int(mib)//1024,cpu)).fetchone()
        c.execute("INSERT INTO gpu_nodes(device,uuid) VALUES(%s,%s)",(d["id"],uuid))
        return d["id"]

def container(rid): return "campus-gpu-rental-"+str(int(rid))

def remove(rid):
    result=command([DOCKER,"rm","-f",container(rid)])
    if result.returncode and "No such container" not in result.stderr:
        raise RuntimeError("无法确认实例已停止")

def delete_volume(volume):
    """Refuse to remove anything except a dedicated, unused workspace volume."""
    if not re.fullmatch(r"campus-workspace-[0-9a-f]{32}",volume):
        raise ValueError("工作区名称无效")
    result=command([DOCKER,"volume","inspect","--format",'{{index .Labels "campus.storage"}}',volume])
    if result.returncode:
        if "no such volume" in result.stderr.lower():
            return
        raise RuntimeError("无法核对工作区")
    if result.stdout.strip()!="workspace-v1":
        raise RuntimeError("工作区标记不匹配")
    # Docker refuses a non-forced removal while any container references the volume.
    docker("volume","rm",volume)


def saved_volume_ready(volume):
    if not re.fullmatch(r"campus-workspace-[0-9a-f]{32}",volume):
        return False
    result=command([DOCKER,"volume","inspect","--format",'{{index .Labels "campus.storage"}}',volume])
    return result.returncode==0 and result.stdout.strip()=="workspace-v1"


def expire_storage(c, renter, device):
    row=c.execute("""SELECT volume FROM gpu_storage s WHERE renter=%s AND device=%s
        AND expires_at<=now() AND NOT EXISTS (
          SELECT 1 FROM gpu_workspaces w JOIN rentals r ON w.rental=r.id
          WHERE r.device=s.device AND r.renter=s.renter)
        FOR UPDATE SKIP LOCKED""",(renter,device)).fetchone()
    if row:
        delete_volume(row["volume"])
        c.execute("DELETE FROM gpu_storage WHERE volume=%s",(row["volume"],))


def cleanup_storage():
    with connect() as c:
        expired=c.execute("SELECT renter,device FROM gpu_storage WHERE expires_at<=now()").fetchall()
    for row in expired:
        try:
            with connect() as c:
                expire_storage(c,**row)
        except (OSError,RuntimeError,subprocess.TimeoutExpired):
            logging.getLogger("uvicorn.error").warning("Saved workspace cleanup pending for device %s",row["device"])


def workspace_volume(c,r):
    # Book an opaque name before creating the volume. A failed launch remains
    # recoverable and cannot strand a volume without an expiry record.
    key=(r["renter"],r["device"])
    with connect() as storage:
        expire_storage(storage,*key)
        storage.execute("""INSERT INTO gpu_storage(renter,device,volume)
            VALUES(%s,%s,%s) ON CONFLICT (renter,device) DO NOTHING""",
            (*key,"campus-workspace-"+secrets.token_hex(16)))
    row=c.execute("""SELECT volume,saved_at,expires_at<=now() AS expired
        FROM gpu_storage WHERE renter=%s AND device=%s FOR UPDATE""",key).fetchone()
    if not row or row["expired"]:
        raise RuntimeError("工作区正在回收，请重试")
    volume=row["volume"]
    if row["saved_at"] is None:
        docker("volume","create","--label",VOLUME_LABEL,volume)
    if docker("volume","inspect","--format",'{{index .Labels "campus.storage"}}',volume)!="workspace-v1":
        raise RuntimeError("工作区不可用")
    return volume


def launch(r,uuid,token,volume,memory,cores):
    name=container(r["id"])
    docker("run","-d","--pull=never","--name",name,"--label","campus.gpu=local-v1",
           "--gpus","device="+uuid,"--cpus",cores,"--memory",f"{memory}g","--memory-swap",f"{memory}g",
           "--pids-limit","192","--cap-drop","ALL","--security-opt","no-new-privileges",
           "--read-only","--tmpfs","/tmp:rw,size=256m,mode=1777",
           "--mount","type=volume,src="+volume+",dst=/workspace",
           "-e","HOME=/workspace","-e","PYTHONUSERBASE=/workspace/.local",
           "-e","PATH=/workspace/.local/bin:/usr/local/bin:/usr/bin:/bin",
           "--network",NETWORK,"-p","127.0.0.1::8888","-e","JUPYTER_TOKEN="+token,
           IMAGE,"/usr/local/bin/python","-I","-m","jupyterlab","--ip=0.0.0.0","--port=8888",
           "--no-browser","--ServerApp.root_dir=/workspace","--ServerApp.allow_remote_access=True")
    port=int(docker("port",name,"8888/tcp").rsplit(":",1)[1])
    deadline=monotonic()+45
    while monotonic()<deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status?token={token}",timeout=1) as res:
                if res.status==200:return port
        except OSError:
            sleep(.35)
    raise ValueError("JupyterLab 未能在租期内启动")

def disk_usage(rid):
    try:
        return int(docker("exec",container(rid),"/usr/bin/du","-sb","/workspace",timeout=4).split()[0])
    except (OSError, RuntimeError, subprocess.TimeoutExpired, IndexError, ValueError):
        return None


def release(c, rid):
    row=c.execute("""SELECT r.renter,r.device,r.ends FROM gpu_workspaces w
        JOIN rentals r ON w.rental=r.id WHERE rental=%s FOR UPDATE OF w""",(rid,)).fetchone()
    if not row:
        return
    size=disk_usage(rid)
    try:
        stopped=command([DOCKER,"stop","--time","5",container(rid)])
        if stopped.returncode and "No such container" not in stopped.stderr:
            raise RuntimeError("无法确认工作区已停止")
        remove(rid)
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        # Keep this device unavailable until Docker confirms the removal.
        logging.getLogger("uvicorn.error").warning("GPU cleanup pending for rental %s", rid)
        return
    c.execute("""UPDATE gpu_storage SET saved_at=coalesce(%s,now()),
        expires_at=coalesce(%s,now())+interval '240 hours',used_bytes=coalesce(%s,used_bytes)
        WHERE renter=%s AND device=%s""",(row["ends"],row["ends"],size,row["renter"],row["device"]))
    c.execute("DELETE FROM gpu_workspaces WHERE rental=%s",(rid,))


def settle(c, r, when, manual=False):
    if finance.process(c, r, when, manual):
        release(c, r["id"])


def process_due(uid=None):
    with connect() as c:
        due=c.execute("""SELECT id FROM rentals WHERE (%s::int IS NULL OR renter=%s) AND
            state='reserved' AND (stop_at<=now() OR funded_until<=now() OR ends<=now())
            ORDER BY least(stop_at,funded_until,ends),id""",(uid,uid)).fetchall()
        pending=c.execute("""SELECT w.rental FROM gpu_workspaces w JOIN rentals r ON r.id=w.rental
            WHERE r.state<>'reserved' AND (%s::int IS NULL OR r.renter=%s)""",(uid,uid)).fetchall()
    for item in due:
        try:
            with connect() as c:
                lock = "FOR UPDATE" if uid is not None else "FOR UPDATE SKIP LOCKED"
                r=c.execute("""SELECT * FROM rentals WHERE id=%s AND state='reserved'
                    AND (stop_at<=now() OR funded_until<=now() OR ends<=now()) """+lock,(item["id"],)).fetchone()
                if r:
                    settle(c,r,datetime.now(timezone.utc))
        except Exception:
            if uid is not None:
                raise
            logging.getLogger("uvicorn.error").exception("Billing failed for rental %s",item["id"])
    for item in pending:
        with connect() as c:
            release(c, item["rental"])


def instance_memory(rid, limit):
    # cgroup v2 accounts for the entire container, including notebooks and child processes.
    try:
        usage,maximum=map(int,docker("exec",container(rid),"/bin/cat",
            "/sys/fs/cgroup/memory.current","/sys/fs/cgroup/memory.max",timeout=3).split())
        if maximum==limit*2**30 and usage>=0:
            return round(usage/2**30,5)
    except (OSError,RuntimeError,subprocess.TimeoutExpired,ValueError):
        pass
    return None


def sample_device(c,device,uuid,rows=None):
    import psutil
    if rows is None:
        rows=read_gpus()
    row=rows.get(uuid)
    if not row or len(row)<4 or not all(v.isdigit() for v in row[1:4]):
        return
    active=c.execute("""SELECT r.id,d.memory,w.rental,s.volume,
        s.measured_at IS NULL OR s.measured_at<now()-interval '30 seconds' AS measure
        FROM rentals r JOIN devices d ON r.device=d.id LEFT JOIN gpu_workspaces w ON w.rental=r.id
        LEFT JOIN gpu_storage s ON s.device=r.device AND s.renter=r.renter
        WHERE r.device=%s AND r.state='reserved' AND r.starts<=now()""",(device,)).fetchone()
    if not active:
        return
    cpu=round(psutil.cpu_percent(interval=.12))
    used=instance_memory(active["id"],active["memory"]) if active["rental"] else 0
    c.execute("""INSERT INTO samples(rental,at,cpu,gpu,vram,memory,memory_total,vram_total,memory_source)
        SELECT r.id,clock_timestamp(),%s,%s,%s,%s,%s,%s,%s FROM rentals r
        WHERE r.id=%s AND r.state='reserved' AND r.starts<=clock_timestamp()
          AND coalesce(least(r.ends,r.stop_at,r.funded_until)>clock_timestamp(),true)
        ON CONFLICT DO NOTHING""",
        (cpu,int(row[1]),round(int(row[2])/1024,3),used,active["memory"],round(int(row[3])/1024,3),
         "instance" if used is not None else "unavailable",active["id"]))
    if active["rental"] and active["volume"] and active["measure"]:
        size=disk_usage(active["id"])
        if size is not None:
            c.execute("""UPDATE gpu_storage SET used_bytes=%s,measured_at=clock_timestamp()
                WHERE volume=%s AND expires_at IS NULL""",(size,active["volume"]))


def read_gpus():
    result=command(SAMPLE, timeout=5)
    if result.returncode:
        return {}
    return {row[0]:row for row in csv.reader(result.stdout.splitlines(),skipinitialspace=True) if row}


def sample_nodes():
    with connect() as c:
        # Simulate an idle allocation between explicit test jobs. Never fill hardware outages.
        c.execute("""INSERT INTO samples(rental,at,cpu,gpu,vram,memory,memory_total,vram_total,memory_source)
            SELECT r.id,now(),round(2+random()*7),round(random()*3),
                   round((d.vram*d.gpu_count*(.01+random()*.015))::numeric,2),
                   round((d.memory*(.08+random()*.02))::numeric,2),d.memory,d.vram*d.gpu_count,'simulated'
            FROM rentals r JOIN devices d ON d.id=r.device LEFT JOIN gpu_nodes n ON n.device=d.id
            WHERE r.state='reserved' AND n.device IS NULL AND r.starts<=now()
              AND coalesce(least(r.ends,r.stop_at,r.funded_until)>now(),true)
            ON CONFLICT DO NOTHING""")
        nodes=c.execute("SELECT device,uuid FROM gpu_nodes").fetchall()
    if not nodes:return
    rows=read_gpus()
    if not rows:return
    docker("info","--format","{{.ServerVersion}}",timeout=5)
    with connect() as c:
        for node in nodes:
            if node["uuid"] not in rows:continue
            c.execute("UPDATE gpu_nodes SET seen=now() WHERE device=%s",(node["device"],))
            sample_device(c,node["device"],node["uuid"],rows)


def tick():
    process_due()
    sample_nodes()


def monitor(stop, job, delay):
    while not stop.is_set():
        started=monotonic()
        try:
            job()
        except Exception as exc:
            logging.getLogger("uvicorn.error").warning("%s: %s",job.__name__,type(exc).__name__)
        stop.wait(max(.1,delay-(monotonic()-started)))
