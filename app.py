from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal
import hashlib
import secrets

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime, BaseModel, Field
from db import ROOT, connect, matches, password_hash

app = FastAPI(title="算力市场", version="1.0")
app.mount("/static", StaticFiles(directory=ROOT/"web"), name="static")

@app.get("/", include_in_schema=False)
def index():
    return FileResponse(ROOT/"web/index.html")

def db():
    with connect() as c:
        yield c

def fail(code, message):
    raise HTTPException(code,message)

def token_key(token):
    return hashlib.sha256(token.encode()).hexdigest()

def identity(request: Request,c=Depends(db)):
    return c.execute("""SELECT u.id,u.name,u.admin FROM sessions s JOIN users u ON u.id=s.user_id
        WHERE token=%s AND expires>now()""",(token_key(request.cookies.get("session","")),)).fetchone()

def member(user=Depends(identity)):
    return user or fail(401,"请先登录")

@app.get("/api/me")
def me(user=Depends(identity)):
    return user

class Credentials(BaseModel):
    name: str = Field(min_length=1,max_length=40,pattern=r"^[\w.-]+$")
    password: str = Field(min_length=8,max_length=128)

def session(c,user,response):
    key = secrets.token_urlsafe(32)
    c.execute("INSERT INTO sessions VALUES(%s,%s,now()+interval '7 days')",(token_key(key),user["id"]))
    response.set_cookie("session",key,httponly=True,samesite="strict",max_age=604800)
    return {k:user[k] for k in ("id","name","admin")}

@app.post("/api/register",status_code=201)
def register(data:Credentials,response:Response,c=Depends(db)):
    try:
        user=c.execute("INSERT INTO users(name,password) VALUES(%s,%s) RETURNING id,name,admin",
            (data.name,password_hash(data.password))).fetchone()
    except psycopg.errors.UniqueViolation:
        fail(409,"账号名已被使用")
    return session(c,user,response)

@app.post("/api/login")
def login(data:Credentials,response:Response,c=Depends(db)):
    user=c.execute("SELECT * FROM users WHERE name=%s",(data.name,)).fetchone()
    if not user or not matches(data.password,user["password"]):
        fail(401,"账号或密码有误")
    return session(c,user,response)

@app.post("/api/logout")
def logout(request:Request,response:Response,c=Depends(db)):
    c.execute("DELETE FROM sessions WHERE token=%s",(token_key(request.cookies.get("session","")),))
    response.delete_cookie("session")
    return {"ok":True}

class Device(BaseModel):
    model: str = Field(min_length=1,max_length=80,pattern=r".*\S.*")
    kind: Literal["GPU","CPU"]
    cores: int = Field(ge=1,le=4096)
    memory: int = Field(ge=1,le=65536)
    vram: int = Field(ge=0,le=4096)
    price: Decimal = Field(gt=0,le=100000,decimal_places=2)
    opens: AwareDatetime
    closes: AwareDatetime

@app.post("/api/devices",status_code=201)
def publish(d:Device,user=Depends(member),c=Depends(db)):
    if d.opens>=d.closes or d.closes<=datetime.now(timezone.utc):
        fail(422,"开放结束时间须晚于开始时间和当前时间")
    if (d.kind=="GPU") != (d.vram>0):
        fail(422,"GPU 需要填写显存，CPU 的显存为 0")
    return c.execute("""INSERT INTO devices(owner,model,kind,cores,memory,vram,price,opens,closes)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (user["id"],d.model.strip(),d.kind,d.cores,d.memory,d.vram,d.price,d.opens,d.closes)).fetchone()

@app.get("/api/devices")
def market(kind:Literal["GPU","CPU"]|None=None,q:str="",vram:int=0,max_price:float|None=None,
           starts:AwareDatetime|None=None,ends:AwareDatetime|None=None,c=Depends(db)):
    if bool(starts)!=bool(ends) or starts and starts>=ends:
        fail(422,"请选择完整且有效的时段")
    where=["d.listed","d.closes>now()","d.vram >= %s","strpos(lower(d.model),lower(%s))>0"]
    args=[vram,q]
    if kind:
        where.append("d.kind=%s")
        args.append(kind)
    if max_price is not None:
        where.append("d.price<=%s")
        args.append(max_price)
    if starts:
        where.extend(["d.opens<=%s","d.closes>=%s","NOT EXISTS (SELECT 1 FROM rentals r WHERE r.device=d.id AND r.state<>'cancelled' AND tstzrange(r.starts,r.ends,'[)') && tstzrange(%s,%s,'[)'))"])
        args.extend([starts,ends,starts,ends])
    return c.execute("""SELECT d.*,u.admin AS stable FROM devices d JOIN users u ON u.id=d.owner WHERE """
                     +" AND ".join(where)+" ORDER BY u.admin DESC,d.id",args).fetchall()

@app.get("/api/devices/{device}/schedule")
def schedule(device:int,c=Depends(db)):
    return c.execute("""SELECT starts,ends FROM rentals WHERE device=%s AND state<>'cancelled'
        AND ends>now() ORDER BY starts""",(device,)).fetchall()

class Listing(BaseModel):
    listed:bool

@app.patch("/api/devices/{device}")
def listing(device:int,data:Listing,user=Depends(member),c=Depends(db)):
    row=c.execute("UPDATE devices SET listed=%s WHERE id=%s AND (owner=%s OR %s) RETURNING id,listed",
        (data.listed,device,user["id"],user["admin"])).fetchone()
    return row or fail(404,"设备不存在或无权限")

from rentals import router as rentals_router
from analytics import router as analytics_router
app.include_router(rentals_router)
app.include_router(analytics_router)
