from datetime import datetime, timedelta, timezone
from decimal import Decimal
from time import perf_counter
import psycopg
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, AwareDatetime
from app import db, member, fail
from db import record_samples
import secrets
import subprocess
import local_gpu
import finance

router=APIRouter(prefix="/api/rentals",tags=["租用"])

class RentalRequest(BaseModel):
    model_config = {"extra":"forbid"}
    device:int
    expected_rate:Decimal|None=None
    stop_at:AwareDatetime|None=None
    saved_at:AwareDatetime|None=None

class StopTime(BaseModel):
    stop_at:AwareDatetime|None

@router.post("",status_code=201)
def rent(data:RentalRequest,user=Depends(member),c=Depends(db)):
    d=c.execute("SELECT * FROM devices WHERE id=%s FOR UPDATE",(data.device,)).fetchone()
    if not d or not d["listed"] or not d["gpu_count"]:
        fail(409,"设备已下架")
    node=c.execute("SELECT seen>now()-interval '20 seconds' AS online FROM gpu_nodes WHERE device=%s",(data.device,)).fetchone()
    if node and not node["online"]:
        fail(409,"本机 GPU 离线")
    if data.expected_rate is not None and data.expected_rate != d["price"]:
        fail(409,"设备价格已更新，请刷新市场后重新确认")
    if d["owner"]==user["id"]:
        fail(409,"这是你发布的设备")
    if c.execute("""SELECT 1 FROM gpu_workspaces w JOIN rentals r ON r.id=w.rental
                    WHERE r.device=%s""",(d["id"],)).fetchone():
        fail(409,"设备正在使用或释放中")
    now=datetime.now(timezone.utc)
    saved=c.execute("""SELECT volume,saved_at,expires_at FROM gpu_storage
        WHERE renter=%s AND device=%s FOR UPDATE""",(user["id"],d["id"])).fetchone()
    restore=saved if saved and saved["saved_at"] and saved["expires_at"] and saved["expires_at"]>now else None
    if data.saved_at and (not restore or restore["saved_at"]!=data.saved_at):
        fail(409,"已保存的工作区已更新或过期，请刷新后重试")
    if restore and local_gpu.saved_volume_ready(restore["volume"]) is False:
        fail(409,"已保存的工作区无法访问，请检查 Docker 后重试")
    if not d["opens"]<=now<d["closes"]:
        fail(409,"设备尚未开放租用")
    if data.stop_at and data.stop_at<=now:
        fail(422,"定时停止时间须晚于当前时间")
    try:
        r=c.execute("""INSERT INTO rentals(device,renter,starts,stop_at,rate,on_demand)
            VALUES(%s,%s,%s,%s,%s,true) RETURNING *""",
            (data.device,user["id"],now,data.stop_at,d["price"])).fetchone()
    except psycopg.errors.ExclusionViolation:
        fail(409,"设备已被租用")
    if not finance.fund_hour(c,r):
        fail(402,f"余额不足，首小时需 ¥{d['price']:.2f}，请先充值")
    result={key:r[key] for key in ("id","funded_until","prepaid")}
    result["workspace_started"]=False
    if restore:
        try:
            start_lab(r,c,restore["volume"])
            # Keep the rental, first-hour charge, workspace record, and restored
            # container startup in one request transaction. A launch failure must
            # not leave a paid rental that the user cannot enter.
            c.commit()
            result["workspace_started"]=True
        except Exception:
            try:
                local_gpu.remove(r["id"])
            finally:
                c.rollback()
            raise
    return result

@router.get("")
def mine(current:bool=False,user=Depends(member),c=Depends(db)):
    return c.execute("""SELECT r.*, d.model,d.gpu_count,d.vram,d.cores,d.memory,d.cpu_model,b.amount,n.device IS NOT NULL AS hardware,w.rental IS NOT NULL AS lab_open,
        CASE WHEN s.volume IS NOT NULL THEN json_build_object('saved_at',s.saved_at,'expires_at',s.expires_at,
            'used_bytes',s.used_bytes,'limit_bytes',null) END AS workspace,
        r.state='done' AND EXISTS (SELECT 1 FROM samples s WHERE s.rental=r.id) AS has_history,
        CASE WHEN r.state='reserved' THEN (SELECT to_jsonb(s)-'rental' FROM samples s
            WHERE s.rental=r.id ORDER BY s.at DESC LIMIT 1) END AS latest_sample
        FROM rentals r JOIN devices d ON r.device=d.id
        LEFT JOIN gpu_nodes n ON n.device=d.id LEFT JOIN gpu_workspaces w ON w.rental=r.id
        LEFT JOIN gpu_storage s ON s.renter=r.renter AND s.device=d.id AND r.state='reserved'
            AND s.saved_at IS NOT NULL AND (s.expires_at IS NULL OR s.expires_at>now())
        LEFT JOIN bills b ON b.rental=r.id WHERE r.renter=%s
        AND (NOT %s OR (r.state='reserved' AND r.starts<=now() AND (r.ends IS NULL OR now()<r.ends)))
        ORDER BY r.starts DESC,r.id DESC""",(user["id"],current)).fetchall()

@router.get("/workspaces")
def workspaces(user=Depends(member),c=Depends(db)):
    return c.execute("""SELECT s.device,d.model,s.saved_at,s.expires_at,s.used_bytes,NULL AS limit_bytes
        FROM gpu_storage s JOIN devices d ON d.id=s.device
        WHERE s.renter=%s AND s.saved_at IS NOT NULL AND s.expires_at>now()
        AND NOT EXISTS (SELECT 1 FROM rentals r WHERE r.device=s.device AND r.renter=s.renter
            AND r.state='reserved' AND r.starts<=now() AND (r.ends IS NULL OR r.ends>now()))
        ORDER BY s.expires_at""",(user["id"],)).fetchall()

@router.delete("/workspaces/{device}")
def release_workspace(device:int,saved_at:AwareDatetime,user=Depends(member),c=Depends(db)):
    # Rent takes the same device lock. Never remove a newer save via a stale dialog.
    c.execute("SELECT id FROM devices WHERE id=%s FOR UPDATE",(device,))
    key=(user["id"],device)
    saved=c.execute("""SELECT volume,saved_at,expires_at FROM gpu_storage
        WHERE renter=%s AND device=%s FOR UPDATE""",key).fetchone()
    if not saved or saved["saved_at"] is None:
        fail(404,"工作区已释放或不存在")
    if saved["expires_at"] is None or c.execute("""SELECT 1 FROM rentals r
        LEFT JOIN gpu_workspaces w ON w.rental=r.id WHERE r.renter=%s AND r.device=%s
        AND (r.state='reserved' OR w.rental IS NOT NULL)""",key).fetchone():
        fail(409,"请先停止租用，待工作区保存后再释放")
    if saved["saved_at"]!=saved_at:
        fail(409,"工作区已更新，请刷新后重新确认")
    try:
        local_gpu.delete_volume(saved["volume"])
    except (OSError,RuntimeError,ValueError,subprocess.TimeoutExpired):
        fail(503,"暂时无法释放工作区，请检查 Docker 后重试")
    c.execute("DELETE FROM gpu_storage WHERE volume=%s",(saved["volume"],))
    return {"device":device,"released":True}

@router.get("/{rid}/samples")
def samples(rid:int,minutes:int=Query(1440,ge=1,le=1440),live:bool=False,history:bool=False,user=Depends(member),c=Depends(db)):
    rental=c.execute("""SELECT state,state='reserved' AND starts<=now()
        AND coalesce(least(ends,stop_at,funded_until)>now(),true) AS active
        FROM rentals WHERE id=%s AND renter=%s""",(rid,user["id"])).fetchone()
    if not rental:
        fail(404,"找不到这笔租约")
    if history:
        if live or rental["state"]!="done":
            fail(409,"仅已结束的租约可查看历史采样")
        # Include the entire lease even when it ended more than 24 hours ago.
        # Bound chart size for long leases, retaining both the first and last reading.
        return c.execute("""WITH series AS (
            SELECT s.*,row_number() OVER (ORDER BY at) AS pos,count(*) OVER () AS n
            FROM samples s WHERE rental=%s)
            SELECT at,cpu,gpu,vram,memory,memory_total,vram_total,memory_source FROM series
            WHERE mod(pos-1,ceil(n/1800.0))=0 OR pos=n ORDER BY at""",(rid,)).fetchall()
    if live and not rental["active"]:
        fail(409,"租约已结束")
    # Keep the latest reading in each time bin, using full resolution for short windows.
    interval=max(1,minutes*60//1800)
    return c.execute("""SELECT at,cpu,gpu,vram,memory,memory_total,vram_total,memory_source FROM (
        SELECT DISTINCT ON (bin) * FROM (
            SELECT s.*,date_bin(make_interval(secs=>%s),at,'epoch') AS bin
        FROM samples s WHERE rental=%s AND at BETWEEN now()-make_interval(mins=>%s) AND now()
        ) series ORDER BY bin,at DESC
        ) points ORDER BY at""",(interval,rid,minutes)).fetchall()


def locked(c,rid,uid):
    row=c.execute("SELECT * FROM rentals WHERE id=%s AND renter=%s FOR UPDATE",(rid,uid)).fetchone()
    return row or fail(404,"找不到这笔租约")

@router.post("/{rid}/cancel")
def cancel(rid:int,user=Depends(member),c=Depends(db)):
    r=locked(c,rid,user["id"])
    if r["ends"] is None:fail(409,"请停止租用并结算")
    if r["ran_at"] is not None or r["state"]=="done" or r["ends"]<=datetime.now(timezone.utc):
        fail(409,"已完成或到期的租约无法取消")
    c.execute("UPDATE rentals SET state='cancelled' WHERE id=%s",(rid,))
    return {"state":"cancelled"}

@router.post("/{rid}/run")
def run(rid:int,user=Depends(member),c=Depends(db)):
    r=locked(c,rid,user["id"])
    if r["state"]=="done":
        return c.execute("SELECT amount FROM bills WHERE rental=%s",(rid,)).fetchone()
    now=datetime.now(timezone.utc)
    if r["state"]!="reserved" or r["starts"]>now or any(t and t<=now for t in (r["ends"],r["stop_at"],r["funded_until"])):
        fail(409,"请在有效租约时段内运行任务")
    if c.execute("SELECT device FROM gpu_nodes WHERE device=%s",(r["device"],)).fetchone():
        workspace=start_lab(r,c)
        try:
            result=int(local_gpu.docker("exec",local_gpu.container(rid),"/usr/local/bin/python","-I","-c",
                "import cupy as cp; a=cp.ones((1024,1024),dtype=cp.float32); print(int((a@a).sum().item()))",timeout=45))
            if result!=1073741824:
                fail(502,"GPU 结果校验失败")
            c.execute("UPDATE rentals SET result=%s WHERE id=%s",(result,rid))
            local_gpu.sample_device(c,r["device"],workspace["uuid"])
            return {"result":result}
        except Exception:
            if not workspace["existing"]:local_gpu.remove(rid)
            raise
    started=perf_counter()
    # Fixed integer dot product, executed locally and repeatable.
    result=sum((i%97)*(i%89) for i in range(800000))
    elapsed=perf_counter()-started
    c.execute("UPDATE rentals SET result=%s,seconds=coalesce(seconds,0)+%s,ran_at=coalesce(ran_at,%s) WHERE id=%s",
        (result,elapsed,now,rid))
    capacity=c.execute("SELECT vram*gpu_count AS vram,memory FROM devices WHERE id=%s",(r["device"],)).fetchone()
    record_samples(c,rid,now,now+timedelta(seconds=elapsed),**capacity)
    return {"result":result}

def start_lab(r,c,saved_volume=None):
    now=datetime.now(timezone.utc)
    if r["state"]!="reserved" or r["starts"]>now or any(t and t<=now for t in (r["ends"],r["stop_at"],r["funded_until"])):
        fail(409,"请在有效租约内启动实例")
    node=c.execute("""SELECT n.uuid,n.seen>now()-interval '20 seconds' AS online,d.memory,d.cores
        FROM gpu_nodes n JOIN devices d ON d.id=n.device WHERE device=%s""",(r["device"],)).fetchone()
    if not node or not node["online"]:fail(409,"真实 GPU 实例离线")
    rid=r["id"]
    row=c.execute("SELECT port,token FROM gpu_workspaces WHERE rental=%s",(rid,)).fetchone()
    if row:
        try:
            if local_gpu.docker("inspect","--format","{{.State.Running}}",local_gpu.container(rid))=="true":
                return {**row,"uuid":node["uuid"],"existing":True}
        except (RuntimeError,OSError):
            pass
    token=secrets.token_urlsafe(32)
    try:
        local_gpu.remove(rid)
        volume=saved_volume or local_gpu.workspace_volume(c,r)
        port=local_gpu.launch(r,node["uuid"],token,volume,node["memory"],node["cores"])
        if any(t and t<=datetime.now(timezone.utc) for t in (r["ends"],r["stop_at"],r["funded_until"])):
            raise RuntimeError("租期已结束")
        c.execute("""INSERT INTO gpu_workspaces(rental,port,token) VALUES(%s,%s,%s)
            ON CONFLICT(rental) DO UPDATE SET port=excluded.port,token=excluded.token""",(rid,port,token))
        c.execute("""UPDATE gpu_storage SET expires_at=NULL,saved_at=clock_timestamp(),
            measured_at=NULL WHERE volume=%s""",(volume,))
        c.execute("UPDATE rentals SET ran_at=coalesce(ran_at,clock_timestamp()) WHERE id=%s",(rid,))
        local_gpu.sample_device(c,r["device"],node["uuid"])
    except Exception:
        local_gpu.remove(rid)
        fail(503,"GPU 实例启动失败，请检查 Docker 和可用租期")
    return {"port":port,"token":token,"uuid":node["uuid"],"existing":False}

@router.post("/{rid}/lab")
def open_lab(rid:int,user=Depends(member),c=Depends(db)):
    w=start_lab(locked(c,rid,user["id"]),c)
    return {"url":f"http://127.0.0.1:{w['port']}/lab?token={w['token']}"}

@router.post("/{rid}/stop")
def stop_lab(rid:int,user=Depends(member),c=Depends(db)):
    r=locked(c,rid,user["id"])
    if r["state"]=="done":return {"state":"done","stop_reason":r["stop_reason"]}
    if r["state"]!="reserved" or r["starts"]>datetime.now(timezone.utc):
        fail(409,"当前租约无法停止")
    local_gpu.settle(c,r,datetime.now(timezone.utc),manual=True)
    return c.execute("SELECT state,stop_reason FROM rentals WHERE id=%s",(rid,)).fetchone()

@router.patch("/{rid}/stop-time")
def set_stop_time(rid:int,data:StopTime,user=Depends(member),c=Depends(db)):
    r=locked(c,rid,user["id"])
    now=datetime.now(timezone.utc)
    if r["state"]!="reserved" or r["ends"] is not None or any(t and t<=now for t in (r["stop_at"],r["funded_until"])):
        fail(409,"租约已结束")
    if data.stop_at and data.stop_at<=now:
        fail(422,"请选择未来的时间")
    c.execute("UPDATE rentals SET stop_at=%s WHERE id=%s",(data.stop_at,rid))
    return {"stop_at":data.stop_at}
