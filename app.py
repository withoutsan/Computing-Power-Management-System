from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal
import hashlib
import secrets
from uuid import UUID, uuid4
import finance
import local_gpu

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime, BaseModel, Field
from db import ROOT, connect, matches, password_hash

from contextlib import asynccontextmanager
from threading import Event,Thread

@asynccontextmanager
async def lifespan(app):
    stop=Event()
    threads=[Thread(target=local_gpu.monitor,args=(stop,job,delay),daemon=True)
             for job,delay in ((local_gpu.process_due,1),(local_gpu.sample_nodes,3),(local_gpu.cleanup_storage,60))]
    for thread in threads:
        thread.start()
    try:
        yield
    finally:
        stop.set()
        for thread in threads:
            thread.join(timeout=6)

app = FastAPI(lifespan=lifespan,title="算力市场", version="1.0")
WEB = ROOT / "web"

STYLES = ("style.css", "market.css", "console.css", "provider.css")
MODULES = ("market.js", "console.js", "provider.js")


def asset_url(name):
    digest = hashlib.sha256((WEB / name).read_bytes())
    if name == "ui.js":
        for dependency in MODULES + STYLES:
            digest.update((WEB / dependency).read_bytes())
    return f"/static/{name}?v={digest.hexdigest()[:16]}"


@app.get("/", include_in_schema=False)
@app.get("/static/index.html", include_in_schema=False)
def index():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    for name in (*STYLES, "ui.js"):
        html = html.replace(f'"/static/{name}"', f'"{asset_url(name)}"')
    return HTMLResponse(html, headers={"Cache-Control":"no-store"})


@app.get("/static/ui.js", include_in_schema=False)
def ui_module(request: Request):
    if request.url.query == asset_url("ui.js").partition("?")[2]:
        script=(WEB / "ui.js").read_text(encoding="utf-8")
        for name in MODULES:
            script=script.replace(f'"./{name}"',f'"{asset_url(name)}"')
    else:
        # Also refresh old HTML pages whose stylesheets were cached separately.
        script = f"""document.querySelectorAll('link[rel="stylesheet"]').forEach(el=>el.remove());
        for (const href of {[asset_url(name) for name in STYLES]}) {{
            const link=document.createElement("link");
            link.rel="stylesheet";
            link.href=href;
            document.head.append(link);
        }}
        await import("{asset_url('ui.js')}");"""
    return Response(script, media_type="text/javascript", headers={"Cache-Control":"no-store"})


app.mount("/static", StaticFiles(directory=WEB), name="static")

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

@app.get("/api/account")
def account(summary:bool=False,user=Depends(member),c=Depends(db)):
    if summary:
        return c.execute("SELECT balance FROM wallet_accounts WHERE user_id=%s",(user["id"],)).fetchone()
    return finance.account(c, user["id"])


class TopUp(BaseModel):
    model_config = {"extra": "forbid"}
    amount: Decimal = Field(gt=0, decimal_places=2, max_digits=14, allow_inf_nan=False)
    request_id: UUID = Field(default_factory=uuid4)


@app.post("/api/account/topups")
def topup(data: TopUp, user=Depends(member), c=Depends(db)):
    uid = user["id"]
    # A deposit after the deadline must not revive an already unfunded lease.
    local_gpu.process_due(uid)
    try:
        balance = finance.post(c, uid, "topup", data.amount, "模拟充值", f"topup:{uid}:{data.request_id}")
    except ValueError as exc:
        fail(409, str(exc))
    except psycopg.errors.NumericValueOutOfRange:
        fail(422, "充值后余额超出可记录范围")
    return {"balance": balance}


class Credentials(BaseModel):
    name: str = Field(min_length=1,max_length=40,pattern=r"^[\w.-]+$")
    password: str = Field(min_length=1,max_length=128)

class Registration(Credentials):
    password: str = Field(min_length=8,max_length=128)

def session(c,user,response):
    key = secrets.token_urlsafe(32)
    c.execute("INSERT INTO sessions VALUES(%s,%s,now()+interval '7 days')",(token_key(key),user["id"]))
    response.set_cookie("session",key,httponly=True,samesite="strict",max_age=604800)
    return {k:user[k] for k in ("id","name","admin")}

@app.post("/api/register",status_code=201)
def register(data:Registration,response:Response,c=Depends(db)):
    try:
        user=c.execute("INSERT INTO users(name,password) VALUES(%s,%s) RETURNING id,name,admin",
            (data.name,password_hash(data.password))).fetchone()
    except psycopg.errors.UniqueViolation:
        fail(409,"账号名已被使用")
    finance.ensure_account(c, user["id"])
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
    gpu_count: int = Field(default=1,ge=1,le=16)
    cpu_model: str = Field(min_length=1,max_length=80,pattern=r".*\S.*")
    kind: Literal["GPU"] = "GPU"
    cores: int = Field(ge=1,le=4096)
    memory: int = Field(ge=1,le=65536)
    vram: int = Field(ge=1,le=4096)
    price: Decimal = Field(gt=0,le=100000,decimal_places=2)
    opens: AwareDatetime
    closes: AwareDatetime

@app.post("/api/devices",status_code=201)
def publish(d:Device,user=Depends(member),c=Depends(db)):
    if d.opens>=d.closes or d.closes<=datetime.now(timezone.utc):
        fail(422,"开放结束时间须晚于开始时间和当前时间")
    return c.execute("""INSERT INTO devices(owner,model,kind,cores,memory,vram,price,opens,closes,gpu_count,cpu_model)
        VALUES(%s,%s,'GPU',%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (user["id"],d.model.strip(),d.cores,d.memory,d.vram,d.price,d.opens,d.closes,d.gpu_count,d.cpu_model)).fetchone()

@app.get("/api/devices")
def market(kind:Literal["GPU","CPU"]|None=None,q:str="",cards:int=0,vram:int=0,max_price:float|None=None,
           inventory:bool=False,c=Depends(db)):
    where=["d.listed","d.gpu_count>0","(%s=0 OR d.gpu_count=%s)","d.closes>now()","d.vram >= %s","strpos(lower(concat_ws(' ',d.model,d.cpu_model)),lower(%s))>0"]
    args=[cards,cards,vram,q]
    if kind:
        where.append("d.kind=%s")
        args.append(kind)
    if max_price is not None:
        where.append("d.price<=%s")
        args.append(max_price)
    rows=c.execute("""SELECT d.*,u.admin AS stable,n.device IS NOT NULL AS hardware,
        ((n.device IS NULL OR coalesce(n.seen>now()-interval '20 seconds',false))
        AND d.opens<=now() AND NOT EXISTS (SELECT 1 FROM gpu_workspaces w
            JOIN rentals r ON w.rental=r.id WHERE r.device=d.id)
        AND NOT EXISTS (SELECT 1 FROM rentals r WHERE r.device=d.id
            AND r.state='reserved' AND (r.ends IS NULL OR r.ends>now()))) AS available
        FROM devices d JOIN users u ON u.id=d.owner LEFT JOIN gpu_nodes n ON n.device=d.id WHERE """
        +" AND ".join(where)+" ORDER BY available DESC,(n.device IS NOT NULL) DESC,u.admin DESC,d.id",args).fetchall()
    return rows

@app.get("/api/devices/{device}/schedule")
def schedule(device:int,c=Depends(db)):
    return c.execute("""SELECT starts,ends FROM rentals WHERE device=%s AND state='reserved'
        AND (ends IS NULL OR ends>now()) ORDER BY starts""",(device,)).fetchall()

class Terms(BaseModel):
    price: Decimal = Field(gt=0,le=100000,decimal_places=2)
    closes: AwareDatetime


@app.patch("/api/devices/{device}/terms")
def terms(device:int, data:Terms, user=Depends(member), c=Depends(db)):
    d=c.execute("""SELECT opens FROM devices WHERE id=%s AND (owner=%s OR %s)
                   AND NOT archived FOR UPDATE""",(device,user["id"],user["admin"])).fetchone()
    if not d:
        fail(404,"设备不存在或无权修改")
    if data.closes<=max(d["opens"],datetime.now(timezone.utc)):
        fail(422,"开放结束时间须晚于开始时间和当前时间")
    return c.execute("""UPDATE devices SET price=%s,closes=%s WHERE id=%s RETURNING id,price,closes""",
        (data.price,data.closes,device)).fetchone()


class Listing(BaseModel):
    listed:bool

@app.patch("/api/devices/{device}")
def listing(device:int,data:Listing,user=Depends(member),c=Depends(db)):
    row=c.execute("UPDATE devices SET listed=%s WHERE id=%s AND (owner=%s OR %s) AND (NOT archived OR NOT %s) AND (gpu_count>0 OR NOT %s) RETURNING id,listed",
        (data.listed,device,user["id"],user["admin"],data.listed,data.listed)).fetchone()
    return row or fail(404,"设备不存在或无权限")

from rentals import router as rentals_router
from analytics import router as analytics_router
app.include_router(rentals_router)
app.include_router(analytics_router)
