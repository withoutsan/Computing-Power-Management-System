from datetime import datetime, timedelta, timezone
from time import perf_counter
import psycopg
from fastapi import APIRouter, Depends
from pydantic import BaseModel, AwareDatetime
from app import db, member, fail
from db import record_samples

router=APIRouter(prefix="/api/rentals",tags=["租用"])

class Reservation(BaseModel):
    device:int
    starts:AwareDatetime
    ends:AwareDatetime

@router.post("",status_code=201)
def reserve(data:Reservation,user=Depends(member),c=Depends(db)):
    now=datetime.now(timezone.utc)
    if data.starts < now-timedelta(minutes=1) or data.ends<=max(now,data.starts):
        fail(422,"请选择当前或未来的有效时段")
    d=c.execute("SELECT * FROM devices WHERE id=%s FOR UPDATE",(data.device,)).fetchone()
    if not d or not d["listed"]:
        fail(409,"设备已下架")
    if d["owner"]==user["id"]:
        fail(409,"这是你发布的设备")
    if data.starts<d["opens"] or data.ends>d["closes"]:
        fail(409,"预约超出设备开放时段")
    try:
        return c.execute("""INSERT INTO rentals(device,renter,starts,ends,rate)
            VALUES(%s,%s,%s,%s,%s) RETURNING id""",
            (data.device,user["id"],data.starts,data.ends,d["price"])).fetchone()
    except psycopg.errors.ExclusionViolation:
        fail(409,"该时段已被预约，请选择其他时段")

@router.get("")
def mine(user=Depends(member),c=Depends(db)):
    return c.execute("""SELECT r.*, d.model,b.amount FROM rentals r JOIN devices d ON r.device=d.id
        LEFT JOIN bills b ON b.rental=r.id WHERE r.renter=%s ORDER BY r.starts DESC,r.id DESC""",
        (user["id"],)).fetchall()

def locked(c,rid,uid):
    row=c.execute("SELECT * FROM rentals WHERE id=%s AND renter=%s FOR UPDATE",(rid,uid)).fetchone()
    return row or fail(404,"找不到这笔租约")

@router.post("/{rid}/cancel")
def cancel(rid:int,user=Depends(member),c=Depends(db)):
    r=locked(c,rid,user["id"])
    if r["state"]=="done" or r["ends"]<=datetime.now(timezone.utc):
        fail(409,"已完成或到期的租约无法取消")
    c.execute("UPDATE rentals SET state='cancelled' WHERE id=%s",(rid,))
    return {"state":"cancelled"}

@router.post("/{rid}/run")
def run(rid:int,user=Depends(member),c=Depends(db)):
    r=locked(c,rid,user["id"])
    if r["state"]=="done":
        return c.execute("SELECT amount FROM bills WHERE rental=%s",(rid,)).fetchone()
    now=datetime.now(timezone.utc)
    if r["state"]!="reserved" or not r["starts"]<=now<r["ends"]:
        fail(409,"请在有效租约时段内运行任务")
    started=perf_counter()
    # Fixed integer dot product, executed locally and repeatable.
    result=sum((i%97)*(i%89) for i in range(800000))
    elapsed=perf_counter()-started
    c.execute("UPDATE rentals SET state='done',result=%s,seconds=%s,ran_at=%s WHERE id=%s",
        (result,elapsed,now,rid))
    vram=c.execute("SELECT vram FROM devices WHERE id=%s",(r["device"],)).fetchone()["vram"]
    record_samples(c,rid,now,now+timedelta(seconds=elapsed),vram)
    return c.execute("""INSERT INTO bills(rental,amount) SELECT id,
        round(rate*extract(epoch FROM ends-starts)/3600,2) FROM rentals WHERE id=%s RETURNING amount""",(rid,)).fetchone()
