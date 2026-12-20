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
    seed_market(c)
    upgrade_hourly_market(c)
    convert_legacy_bills(c)
    from finance import initialize_wallets
    initialize_wallets(c)
    seed_long_rentals(c)
    backfill_sample_capacity(c)


def seed_market(c):
    batch = c.execute("""INSERT INTO demo_batches VALUES ('instance-market-v1')
        ON CONFLICT DO NOTHING RETURNING name""").fetchone()
    if not batch:
        return

    if not c.execute("SELECT 1 FROM devices LIMIT 1").fetchone():
        c.execute("SELECT setval(pg_get_serial_sequence('devices','id'),7,false)")
    accounts = []
    for name,admin in [("admin",True),("member",False),("studio",False)]:
        existing = c.execute("SELECT id FROM users WHERE name=%s",(name,)).fetchone()
        if not existing:
            existing = c.execute("INSERT INTO users(name,password,admin) VALUES(%s,%s,%s) RETURNING id",
                (name,password_hash(name),admin)).fetchone()
        accounts.append(existing["id"])

    # Each row is an independently reservable fixed allocation. VRAM is per card.
    families = [
        ("GeForce RTX 4090",24,16,64,"AMD EPYC 7543",12),
        ("GeForce RTX 4080",16,12,48,"Intel Xeon Gold 6330",8),
        ("NVIDIA A100",80,24,128,"AMD EPYC 7V13",26),
        ("GeForce RTX 3090",24,12,64,"Intel Xeon Gold 6248R",7),
        ("NVIDIA L40S",48,16,96,"AMD EPYC 7543",18),
        ("NVIDIA H100",80,24,128,"Intel Xeon Platinum 8480+",38),
        ("RTX A6000",48,16,96,"AMD EPYC 7763",15),
        ("GeForce RTX 5090",32,16,64,"AMD EPYC 9354",17),
    ]
    now = datetime.now(timezone.utc).replace(second=0,microsecond=0)
    for index in range(24):
        model,vram,cores,memory,cpu,rate = families[index % len(families)]
        cards = (1,2,4)[index // len(families)]
        owner = accounts[index % len(accounts)]
        price = rate * cards
        device = c.execute("""INSERT INTO devices(owner,model,kind,gpu_count,vram,cpu_model,cores,memory,price,opens,closes)
            VALUES(%s,%s,'GPU',%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (owner,model,cards,vram,cpu,cores*cards,memory*cards,price,
             now-timedelta(days=31),now+timedelta(days=90))).fetchone()["id"]
        renters = [uid for uid in accounts if uid != owner]
        for day in range(index % 3,30,1+index%4):
            end = now-timedelta(days=day,hours=1+index%8)
            hours = 1+(index*3+day)%9
            start = end-timedelta(hours=hours)
            renter = renters[(index+day//(1+index%4)) % len(renters)]
            rid = c.execute("""INSERT INTO rentals(device,renter,starts,ends,rate,state,ran_at,seconds,result)
                VALUES(%s,%s,%s,%s,%s,'done',%s,%s,42) RETURNING id""",
                (device,renter,start,end,price,start,hours*3600)).fetchone()["id"]
            c.execute("INSERT INTO bills VALUES(%s,%s,%s)",(rid,price*hours,end))
            record_samples(c,rid,start,end,vram*cards,memory*cards)

def record_samples(c,rid,start,end,vram,memory):
    import random
    rng = random.Random(rid)
    points = []
    count = min(384, max(12, int((end-start).total_seconds()/1800)+1))
    for i in range(count):
        gpu = rng.randint(52,96) if vram else None
        points.append((rid,start+(end-start)*(i/(count-1)),rng.randint(19,77),gpu,
                       round(vram*gpu/110,2) if gpu else None,
                       round(memory*rng.uniform(.3,.75),2),memory,vram))
    with c.cursor() as cur:
        cur.executemany("""INSERT INTO samples(rental,at,cpu,gpu,vram,memory,memory_total,vram_total,memory_source)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'simulated')""",points)

def convert_legacy_bills(c):
    if not c.execute("""INSERT INTO demo_batches VALUES ('legacy-bills-cny-v1')
            ON CONFLICT DO NOTHING RETURNING name""").fetchone():
        return
    c.execute("LOCK TABLE devices, rentals, bills IN SHARE ROW EXCLUSIVE MODE")
    # Archived GPUs keep their original configuration; match a current single-card tariff.
    c.execute("""UPDATE devices old SET price=t.price*old.gpu_count
        FROM (SELECT model,vram,min(price) AS price FROM devices
              WHERE NOT archived AND gpu_count=1 GROUP BY model,vram) t
        WHERE old.archived AND old.model=t.model AND old.vram=t.vram AND old.gpu_count>0""")
    c.execute("UPDATE devices SET price=0.80 WHERE archived AND kind='CPU' AND cores=64")
    c.execute("""WITH converted AS (
        UPDATE rentals r SET rate=d.price,currency='CNY'
        FROM devices d WHERE r.device=d.id AND r.currency='points'
        RETURNING r.id,r.rate,r.starts,r.ends)
        UPDATE bills b SET amount=round(c.rate*extract(epoch FROM c.ends-c.starts)/3600,2)
        FROM converted c WHERE b.rental=c.id""")


def upgrade_hourly_market(c):
    batch = c.execute("""INSERT INTO demo_batches VALUES ('hourly-cny-v1')
        ON CONFLICT DO NOTHING RETURNING name""").fetchone()
    if not batch:
        return
    c.execute("LOCK TABLE devices, rentals IN SHARE ROW EXCLUSIVE MODE")
    c.execute("""ALTER TABLE rentals ADD COLUMN currency text NOT NULL DEFAULT 'points'
        CHECK(currency IN ('points','CNY'))""")
    c.execute("ALTER TABLE rentals ALTER COLUMN currency SET DEFAULT 'CNY'")
    # Move old records together with their rental references before reusing display IDs.
    old = c.execute("SELECT * FROM devices WHERE id BETWEEN 1 AND 6 ORDER BY id").fetchall()
    for d in old:
        legacy = not d["cpu_model"]
        moved = c.execute("""INSERT INTO devices(owner,model,kind,cores,memory,vram,price,opens,closes,listed,
            gpu_count,cpu_model,archived) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (d["owner"],d["model"],d["kind"],d["cores"],d["memory"],d["vram"],d["price"],d["opens"],
             d["closes"],d["listed"] and not legacy,d["gpu_count"],d["cpu_model"],legacy)).fetchone()["id"]
        c.execute("UPDATE rentals SET device=%s WHERE device=%s",(moved,d["id"]))
        c.execute("DELETE FROM devices WHERE id=%s",(d["id"],))

    # CNY per GPU-hour for course simulations. The listed price covers the entire instance.
    rates = {"GeForce RTX 3090":"1.28","GeForce RTX 4080":"1.58","GeForce RTX 4090":"2.18",
             "GeForce RTX 5090":"3.98","NVIDIA A100":"6.80","NVIDIA L40S":"3.68",
             "NVIDIA H100":"13.80","RTX A6000":"2.88"}
    for model,rate in rates.items():
        c.execute("UPDATE devices SET price=%s::numeric*gpu_count WHERE model=%s AND NOT archived",(rate,model))
    specs = [
        ("NVIDIA L40S",1,48,"AMD EPYC 9354",20,96,"admin"),
        ("GeForce RTX 3090",2,24,"Intel Xeon Gold 6338",24,128,"studio"),
        ("GeForce RTX 5090",1,32,"AMD EPYC 9554",16,96,"admin"),
        ("RTX A6000",2,48,"Intel Xeon Gold 6430",32,192,"member"),
        ("GeForce RTX 4090",1,24,"AMD EPYC 7543",16,64,"studio"),
        ("NVIDIA A100",2,80,"Intel Xeon Platinum 8358",48,256,"member"),
    ]
    users = {u["name"]:u["id"] for u in c.execute("SELECT name,id FROM users")}
    for i,(model,cards,vram,cpu,cores,memory,owner) in enumerate(specs,1):
        c.execute("""INSERT INTO devices(id,owner,model,kind,gpu_count,vram,cpu_model,cores,memory,price,opens,closes)
            VALUES(%s,%s,%s,'GPU',%s,%s,%s,%s,%s,%s::numeric*%s,now(),now()+interval '90 days')""",
            (i,users[owner],model,cards,vram,cpu,cores,memory,rates[model],cards))

def remove_old_demo_leases(c, users):
    """Only replace settled demos whose paired entries net to zero for each wallet."""
    if not c.execute("SELECT 1 FROM demo_batches WHERE name='long-rentals-v1'").fetchone():
        return
    ids=[row["id"] for row in c.execute("""SELECT r.id FROM rentals r
        JOIN devices d ON d.id=r.device JOIN bills b ON b.rental=r.id
        JOIN wallet_transactions e ON e.rental=r.id AND e.event_key='expense:'||r.id
        JOIN wallet_transactions i ON i.rental=r.id AND i.event_key='income:'||r.id
        WHERE e.description='租用支出 · 模拟长租' AND i.description='出租收入 · 模拟长租'
          AND e.category='expense' AND i.category='income' AND e.amount=-b.amount AND i.amount=b.amount
          AND r.renter=e.user_id AND d.owner=i.user_id AND r.renter=ANY(%s) AND d.owner=ANY(%s)
          AND r.state='done' AND r.on_demand AND r.stop_reason='scheduled'
          AND NOT EXISTS (SELECT 1 FROM gpu_nodes n WHERE n.device=d.id)""",(users,users))]
    if not ids:
        return
    entries=c.execute("""SELECT user_id,count(*) AS n,sum(amount) AS net FROM wallet_transactions
        WHERE rental=ANY(%s) GROUP BY user_id""",(ids,)).fetchall()
    if sum(row["n"] for row in entries)!=2*len(ids) or any(row["net"] for row in entries):
        raise ValueError("模拟长租流水不匹配，已取消更新")
    c.execute("DELETE FROM wallet_transactions WHERE rental=ANY(%s)",(ids,))
    c.execute("DELETE FROM samples WHERE rental=ANY(%s)",(ids,))
    c.execute("DELETE FROM bills WHERE rental=ANY(%s)",(ids,))
    c.execute("DELETE FROM rentals WHERE id=ANY(%s)",(ids,))


def seed_long_rentals(c):
    """Fill gaps in recent demo weeks without changing the weekly analytics or wallet balances."""
    from decimal import Decimal
    from itertools import product
    if not c.execute("""INSERT INTO demo_batches VALUES ('long-rentals-v2')
            ON CONFLICT DO NOTHING RETURNING name""").fetchone():
        return
    users=[r["id"] for r in c.execute(
        "SELECT id FROM users WHERE name IN ('admin','member','studio') ORDER BY name")]
    if len(users)!=3:
        return
    c.execute("LOCK TABLE devices,rentals IN SHARE ROW EXCLUSIVE MODE")
    devices=c.execute("""SELECT d.* FROM devices d LEFT JOIN gpu_nodes n ON n.device=d.id
        WHERE d.id BETWEEN 1 AND 32 AND d.owner=ANY(%s) AND d.gpu_count>0 AND d.listed
          AND NOT d.archived AND n.device IS NULL ORDER BY d.id""",(users,)).fetchall()
    if {d["owner"] for d in devices}!=set(users):
        return
    remove_old_demo_leases(c,users)
    now=c.execute("SELECT now() AS t").fetchone()["t"]
    local_now=now.astimezone(timezone(timedelta(hours=8)))
    week_start=local_now.replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=local_now.weekday())
    earliest=week_start-timedelta(weeks=6)
    busy={d["id"]:[] for d in devices}
    for rental in c.execute("""SELECT device,starts,coalesce(ends,now()) AS ends FROM rentals
            WHERE state<>'cancelled' AND device=ANY(%s) AND starts<now() AND (ends IS NULL OR ends>%s)""",
            (list(busy),earliest.astimezone(timezone.utc))):
        busy[rental["device"]].append((rental["starts"],rental["ends"]))

    counts=dict.fromkeys(busy,0)

    def choose_group(week, target, index):
        best=None
        # Spread each week's groups across separate days, allowing for existing rentals.
        for day in ((index+shift)%6+1 for shift in (1,3,0,2,4,5)):
            end=week+timedelta(days=day,hours=12+index*2)
            if end>local_now:
                continue
            for amount in (96,120,144,180,216,240,275,300,360,420,480,540,630,720):
                choices=[]
                for uid in users:
                    valid=[]
                    for device in devices:
                        if device["owner"]!=uid:
                            continue
                        hours=Decimal(amount)/device["price"]
                        if not Decimal(24)<=hours<=Decimal(84):
                            continue
                        start=end-timedelta(seconds=float(hours*3600))
                        if start<max(week,device["opens"]) or end>device["closes"]:
                            continue
                        if any(start<b and end>a for a,b in busy[device["id"]]):
                            continue
                        valid.append((device,hours))
                    choices.append(valid)
                if not all(choices):
                    continue
                for selection in product(*choices):
                    volume=sum(hours*d["gpu_count"] for d,hours in selection)
                    load=sum(counts[d["id"]] for d,hours in selection)
                    distance=sum(abs(hours-48) for d,hours in selection)
                    score=abs(volume-target)+load*15+distance/3
                    if best is None or score<best[0]:
                        best=(score,amount,selection,end)
        return best

    # Three equal bills per group keep the net movement of every demo wallet at zero.
    def insert_group(group, direction):
        _,amount,selection,end=group
        for index,(device,hours) in enumerate(selection):
            renter=users[(index+direction)%3]
            start=end-timedelta(seconds=float(hours*3600))
            seconds=Decimal(str((end-start).total_seconds()))
            price=(device["price"]*seconds/3600).quantize(Decimal("0.01"))
            if price!=amount:
                raise ValueError("演示账单金额不一致")
            rid=c.execute("""INSERT INTO rentals(device,renter,starts,ends,rate,state,ran_at,seconds,
                on_demand,stop_at,stop_reason)
                VALUES(%s,%s,%s,%s,%s,'done',%s,%s,true,%s,'scheduled') RETURNING id""",
                (device["id"],renter,start,end,device["price"],start,seconds,end)).fetchone()["id"]
            c.execute("INSERT INTO bills(rental,amount,created) VALUES(%s,%s,%s)",(rid,price,end))
            c.execute("""INSERT INTO wallet_transactions(user_id,rental,category,amount,description,event_key,created)
                VALUES(%s,%s,'expense',%s,'租用支出 · 模拟长租',%s,%s),
                      (%s,%s,'income',%s,'出租收入 · 模拟长租',%s,%s)""",
                (renter,rid,-price,f"expense:{rid}",end,device["owner"],rid,price,f"income:{rid}",end))
            record_samples(c,rid,start,end,device["vram"]*device["gpu_count"],device["memory"])
            busy[device["id"]].append((start,end))
            counts[device["id"]]+=1
        return sum(hours*d["gpu_count"] for d,hours in selection)

    # Subtract existing card-hours, splitting any cross-week runs at Monday midnight.
    for offset,goal in enumerate((1300,1370,1260,1350,1220,1150,900)):
        week=week_start-timedelta(weeks=offset)
        until=min(week+timedelta(days=7),local_now)
        if until<=min(d["opens"] for d in devices):
            continue
        existing=c.execute("""SELECT coalesce(sum(extract(epoch FROM
            least(%s,r.ran_at+r.seconds*interval '1 second')-greatest(%s,r.ran_at))
            *d.gpu_count/3600),0) AS hours FROM rentals r JOIN devices d ON d.id=r.device
            WHERE r.state='done' AND r.seconds>0 AND r.ran_at<%s
              AND r.ran_at+r.seconds*interval '1 second'>%s""",(until,week,until,week)).fetchone()["hours"]
        gap=Decimal(goal)*int((until-week).total_seconds())/604800-existing
        groups=min(4,max(1,round(gap/320)))
        for index in range(groups):
            if gap<100:
                break
            group=choose_group(week,gap/(groups-index),index)
            if not group:
                break
            gap-=insert_group(group,1+(offset+index)%2)


def backfill_sample_capacity(c):
    # Older samples already contain the measured GiB. Preserve all existing readings.
    c.execute("""UPDATE samples s SET vram_total=d.vram*d.gpu_count
        FROM rentals r JOIN devices d ON d.id=r.device
        WHERE r.id=s.rental AND d.gpu_count>0 AND d.vram>0
          AND s.vram IS NOT NULL AND s.vram_total IS NULL""")
    # Only the original course fixtures used result=42. Give those demos a
    # repeatable baseline per rental plus variation with the simulated CPU load.
    c.execute("""UPDATE samples s SET memory_source='simulated',
            memory_total=coalesce(s.memory_total,d.memory),
            memory=round(coalesce(s.memory_total,d.memory) *
                (0.30 + mod(r.id,11)*0.01 + least(100,greatest(0,s.cpu))*0.0035),2)
        FROM rentals r JOIN devices d ON d.id=r.device
        WHERE s.rental=r.id AND r.state='done' AND NOT r.on_demand AND r.result=42
          AND s.memory IS NULL AND s.memory_source IS NULL
          AND NOT EXISTS (SELECT 1 FROM gpu_nodes n WHERE n.device=d.id)""")
    # Pre-container hardware readings describe host RAM, never the instance quota.
    # Leave missing measurements empty rather than inventing usage for real leases.
    c.execute("""UPDATE samples s SET memory_source=CASE
            WHEN s.memory IS NULL THEN 'unavailable'
            WHEN n.device IS NOT NULL THEN 'host'
            ELSE 'simulated' END
        FROM rentals r LEFT JOIN gpu_nodes n ON n.device=r.device
        WHERE s.rental=r.id AND s.memory_source IS NULL""")
    c.execute("""UPDATE samples s SET memory_total=d.memory
        FROM rentals r JOIN devices d ON d.id=r.device
        WHERE s.rental=r.id AND s.memory_source IN ('simulated','instance')
          AND s.memory IS NOT NULL AND s.memory_total IS NULL""")
