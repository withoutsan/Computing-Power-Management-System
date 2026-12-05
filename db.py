from datetime import datetime, timedelta, timezone
from pathlib import Path
import hashlib
import hmac
import os
import secrets
import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parent
if (ROOT / ".env").exists():
    for line in (ROOT / ".env").read_text("utf-8").splitlines():
        key, value = line.split("=", 1)
        os.environ.setdefault(key, value)

def connect():
    return psycopg.connect(host="127.0.0.1", port=os.getenv("COMPUTE_DB_PORT", "55432"),
        dbname="compute", user="compute", password=os.environ["COMPUTE_DB_PASSWORD"], row_factory=dict_row)

def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=salt.encode(), n=16384, r=8, p=1).hex()
    return salt + "." + digest

def matches(password, stored):
    return hmac.compare_digest(password_hash(password, stored.split(".")[0]), stored)

def initialize(c):
    c.execute("SELECT pg_advisory_xact_lock(483915)")
    c.execute((ROOT / "schema.sql").read_text("utf-8"))
    if c.execute("SELECT 1 FROM users LIMIT 1").fetchone():
        return
    def account(name, key, admin=False):
        return c.execute("INSERT INTO users(name,password,admin) VALUES(%s,%s,%s) RETURNING id",
            (name,password_hash(os.environ[key]),admin)).fetchone()["id"]
    admin = account("admin","ADMIN_PASSWORD",True)
    member = account("member","MEMBER_PASSWORD")
    lab = account("studio","MEMBER_PASSWORD")
    epoch = datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    nodes = [(admin,"GeForce RTX 4090",16,64,24,12),(lab,"GeForce RTX 4080",12,64,16,8),
             (admin,"NVIDIA A100",32,128,80,26),(member,"GeForce RTX 3090",16,64,24,7),
             (lab,"AMD EPYC  Milan",64,256,0,5),(member,"GeForce RTX 4080",16,64,16,9)]
    for index,(owner,model,cores,mem,vram,price) in enumerate(nodes):
        device = c.execute("""INSERT INTO devices(owner,model,kind,cores,memory,vram,price,opens,closes)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (owner,model,"GPU" if vram else "CPU",cores,mem,vram,price,epoch-timedelta(days=31),epoch+timedelta(days=90))).fetchone()["id"]
        for day in range(1,29,1+index%3):
            start = epoch-timedelta(days=day)+timedelta(hours=8+index)
            hours = 1+(day+index)%6
            end = start+timedelta(hours=hours)
            rid = c.execute("""INSERT INTO rentals(device,renter,starts,ends,rate,state,ran_at,seconds,result)
                VALUES(%s,%s,%s,%s,%s,'done',%s,%s,42) RETURNING id""",
                (device, member if owner!=member else lab,start,end,price,start,hours*3600)).fetchone()["id"]
            c.execute("INSERT INTO bills VALUES(%s,%s,%s)",(rid,price*hours,end))
            record_samples(c,rid,start,end,vram)

def record_samples(c,rid,start,end,vram):
    import random
    rng = random.Random(rid)
    points = []
    for i in range(12):
        gpu = rng.randint(52,96) if vram else None
        points.append((rid,start+(end-start)*(i/11),rng.randint(19,77),gpu,
                       round(vram*gpu/110,2) if gpu else None))
    with c.cursor() as cur:
        cur.executemany("INSERT INTO samples VALUES(%s,%s,%s,%s,%s)",points)
