"""Integration checks running on a disposable Postgres schema and a private loopback port."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from decimal import Decimal
import os
from pathlib import Path
import socket
import sys
from threading import Thread
import time
import uuid

import httpx
import psycopg
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import db
from db import connect


@contextmanager
def isolated_server():
    # The application, its worker, and the tests must all see only this schema.
    schema = "compute_qa_" + uuid.uuid4().hex
    previous = os.environ.get("PGOPTIONS")
    with connect() as c:
        c.execute("CREATE SCHEMA " + schema)
    os.environ["PGOPTIONS"] = "-c search_path=" + schema
    try:
        with connect() as c:
            assert c.execute("SELECT current_schema() AS name").fetchone()["name"] == schema
            assert c.execute("SELECT to_regclass('users') AS id").fetchone()["id"] is None
            db.initialize(c)
            verify_migration(c)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            url = f"http://127.0.0.1:{sock.getsockname()[1]}"
            server = uvicorn.Server(uvicorn.Config("app:app", log_level="warning"))
            worker = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
            worker.start()
            try:
                wait_for(lambda: server.started, "test server")
                yield url
            finally:
                server.should_exit = True
                worker.join(15)
                assert not worker.is_alive(), "test server did not exit"
    finally:
        if previous is not None:
            os.environ["PGOPTIONS"] = previous
        else:
            os.environ.pop("PGOPTIONS", None)
        with connect() as c:
            c.execute("DROP SCHEMA " + schema + " CASCADE")


def wait_for(predicate, description):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.25)
    raise AssertionError(f"Timeout waiting for {description}")


def verify_migration(c):
    def balances():
        return c.execute("""SELECT user_id, balance, sum(t.amount) AS net, count(*) AS entries
            FROM wallet_accounts a JOIN wallet_transactions t USING(user_id)
            GROUP BY user_id ORDER BY user_id""").fetchall()

    before = balances()
    deposits = c.execute("""SELECT u.name,count(*) AS n,sum(amount) AS total
        FROM wallet_transactions t JOIN users u ON u.id=t.user_id
        WHERE t.category='topup' GROUP BY u.name ORDER BY u.name""").fetchall()
    assert [row["name"] for row in deposits] == ["member", "studio"]
    assert all(row["n"] == 1 and row["total"] >= 1000 for row in deposits)
    assert len(before) == 3 and all(row["balance"] == row["net"] >= 0 for row in before)
    assert c.execute("""SELECT count(*) AS n FROM bills""").fetchone()["n"] > 300
    long_rents=c.execute("""SELECT count(*) AS n,count(*) FILTER (WHERE seconds>=86400) AS over_day,
            max(seconds)/3600 AS longest,count(DISTINCT d.model) AS models,count(DISTINCT d.id) AS devices,
            count(DISTINCT date_trunc('week',r.ends AT TIME ZONE 'Asia/Shanghai')) AS weeks
        FROM rentals r JOIN devices d ON d.id=r.device
        JOIN wallet_transactions t ON t.rental=r.id AND t.description='租用支出 · 模拟长租'
        WHERE r.state='done' AND r.ran_at IS NOT NULL""").fetchone()
    assert long_rents["n"]==long_rents["over_day"]>0, long_rents
    assert 24<=long_rents["longest"]<=84 and long_rents["models"]>=3, long_rents
    assert long_rents["devices"]>=3 and 2<=long_rents["weeks"]<=7, long_rents
    weekly_demo=c.execute("""SELECT date_trunc('week',r.ends AT TIME ZONE 'Asia/Shanghai') AS week,
            count(*) AS n,round(sum(r.seconds*d.gpu_count)/3600,2) AS card_hours
        FROM rentals r JOIN devices d ON d.id=r.device
        JOIN wallet_transactions t ON t.rental=r.id AND t.description='租用支出 · 模拟长租'
        GROUP BY 1 ORDER BY 1""").fetchall()
    assert all(row["n"] in (3,6,9,12) and 0<row["card_hours"]<1700 for row in weekly_demo),weekly_demo
    assert not c.execute("""SELECT r.id FROM rentals r JOIN devices d ON d.id=r.device
        JOIN bills b ON b.rental=r.id
        JOIN wallet_transactions t ON t.rental=r.id AND t.description='租用支出 · 模拟长租'
        WHERE r.starts<d.opens OR r.ends>d.closes OR r.ends>now() OR r.renter=d.owner
        OR b.amount<>round(r.seconds*r.rate/3600,2)
        OR EXISTS(SELECT 1 FROM rentals other WHERE other.device=r.device AND other.id<>r.id
              AND other.state<>'cancelled' AND tstzrange(other.starts,other.ends) && tstzrange(r.starts,r.ends))
        OR EXISTS(SELECT 1 FROM gpu_nodes n WHERE n.device=r.device)""").fetchall()
    assert not c.execute("""SELECT user_id FROM wallet_transactions
        WHERE description IN ('租用支出 · 模拟长租','出租收入 · 模拟长租')
        GROUP BY user_id HAVING sum(amount)<>0""").fetchall()
    # Simulate a pre-capacity sample from a multi-card device. Other readings must not change.
    sample=c.execute("""SELECT s.*,d.vram*d.gpu_count AS expected FROM samples s
        JOIN rentals r ON r.id=s.rental JOIN devices d ON r.device=d.id
        WHERE d.gpu_count>1 AND s.vram>0 AND r.result=42 LIMIT 1""").fetchone()
    key=(sample["rental"],sample["at"])
    assert sample.pop("expected")==sample["vram_total"] and sample["memory_source"]=="simulated"
    c.execute("UPDATE samples SET vram_total=NULL WHERE rental=%s AND at=%s",key)
    db.backfill_sample_capacity(c)
    assert c.execute("SELECT * FROM samples WHERE rental=%s AND at=%s",key).fetchone()==sample
    with c.transaction(force_rollback=True):
        c.execute("UPDATE samples SET vram_total=12.5,memory_total=NULL WHERE rental=%s AND at=%s",key)
        db.backfill_sample_capacity(c)
        assert c.execute("SELECT * FROM samples WHERE rental=%s AND at=%s",key).fetchone()==dict(sample,vram_total=Decimal("12.5"))
    with c.transaction(force_rollback=True):
        def read_memory():
            return c.execute("""SELECT memory,memory_total,memory_source FROM samples
                WHERE rental=%s AND at=%s""",key).fetchone()
        def clear_memory():
            c.execute("""UPDATE samples SET memory=NULL,memory_total=NULL,memory_source=NULL
                WHERE rental=%s AND at=%s""",key)
        clear_memory()
        db.backfill_sample_capacity(c)
        restored=read_memory()
        assert restored["memory_source"]=="simulated" and 0<restored["memory"]<restored["memory_total"]==sample["memory_total"]
        clear_memory()
        db.backfill_sample_capacity(c)
        assert read_memory()==restored
        # Even a device with the same legacy result marker must not get synthetic RAM if it is hardware.
        c.execute("INSERT INTO gpu_nodes(device,uuid) SELECT device,'qa-ram' FROM rentals WHERE id=%s",(key[0],))
        clear_memory()
        db.backfill_sample_capacity(c)
        assert read_memory()==dict(memory=None,memory_total=None,memory_source="unavailable")
        c.execute("""UPDATE samples SET memory=6.25,memory_total=16,memory_source=NULL
            WHERE rental=%s AND at=%s""",key)
        db.backfill_sample_capacity(c)
        assert read_memory()==dict(memory=Decimal("6.25"),memory_total=16,memory_source="host")
    print("PASS weekly demo distribution, no overlapping leases, balanced transfers and historical RAM/VRAM")
    assert not c.execute("""SELECT b.rental FROM bills b
        JOIN rentals r ON r.id=b.rental JOIN devices d ON d.id=r.device
        LEFT JOIN wallet_transactions o ON o.rental=b.rental AND o.category='income'
        LEFT JOIN wallet_transactions t ON t.rental=b.rental AND t.category='expense'
        WHERE o.user_id IS DISTINCT FROM d.owner OR t.user_id IS DISTINCT FROM r.renter
            OR o.amount IS DISTINCT FROM b.amount OR t.amount IS DISTINCT FROM -b.amount""").fetchall()
    db.initialize(c)
    assert balances() == before
    try:
        with c.transaction():
            c.execute("UPDATE wallet_accounts SET balance=-0.01")
    except psycopg.errors.CheckViolation:
        pass
    else:
        raise AssertionError("database accepted negative balance")
    print("PASS historical import, rerun and database balance constraint")


def wallet(client):
    response = client.get("account")
    response.raise_for_status()
    data = response.json()
    movements = data["transactions"]
    assert sum(Decimal(str(t["amount"])) for t in movements) == Decimal(str(data["balance"])) >= 0
    assert all(t["balance_after"] is None or float(t["balance_after"]) >= 0 for t in movements)
    for key in ("balance", "income", "spending", "topups", "prepaid"):
        data[key] = Decimal(str(data[key]))
    return data


def publish(client, price, model):
    now = datetime.now(timezone.utc)
    device = client.post("devices", json=dict(
        model=model, gpu_count=2, cpu_model="QA CPU", cores=8, memory=32, vram=8,
        price=price, opens=(now - timedelta(days=30)).isoformat(),
        closes=(now + timedelta(days=2)).isoformat()))
    device.raise_for_status()
    return device.json()["id"]


def lease(rid):
    with connect() as c:
        return c.execute("""SELECT r.*,b.amount FROM rentals r
            LEFT JOIN bills b ON b.rental=r.id WHERE r.id=%s""", (rid,)).fetchone()


def elapse(rid, minutes, stop_after=None):
    """Advance a test lease's clock, preserving the duration of its funded interval."""
    with connect() as c:
        c.execute("""UPDATE rentals SET starts=starts-make_interval(mins=>%s),
            funded_until=funded_until-make_interval(mins=>%s),
            stop_at=starts-make_interval(mins=>%s)+make_interval(mins=>%s)
            WHERE id=%s""", (minutes, minutes, minutes, stop_after, rid))


def verify_live_samples(client, rid, hardware=False):
    """Both idle simulations and real leases must sample before starting any jobs."""
    endpoint = f"rentals/{rid}/samples"

    def samples():
        response = client.get(endpoint, params={"minutes": 1, "live": True})
        response.raise_for_status()
        return response.json()

    def check_point(s):
        for key in ("cpu", "gpu"):
            assert 0 <= float(s[key]) <= 100, s
        for key in ("memory", "vram"):
            total = float(s[key + "_total"])
            assert total > 0 and 0 <= float(s[key]) <= total, s
        if not hardware:
            # Published QA instance has two 8 GiB GPUs and 32 GiB of system memory.
            assert float(s["vram_total"]) == 16 and float(s["memory_total"]) == 32

    wait_for(lambda: len(samples()) >= 2, "consecutive idle samples")
    points = samples()
    times = [datetime.fromisoformat(s["at"]) for s in points]
    assert all(a < b for a, b in zip(times, times[1:])), times
    assert times[-1] - times[0] >= timedelta(seconds=1)
    for point in points:
        check_point(point)
    row = next(r for r in client.get("rentals?current=true").json() if r["id"] == rid)
    assert row["hardware"] is hardware and row["ran_at"] is None and not row["lab_open"]
    check_point(row["latest_sample"])
    assert datetime.fromisoformat(row["latest_sample"]["at"]) >= times[-1]
    for invalid in (0, 1441):
        assert client.get(endpoint, params={"minutes": invalid}).status_code == 422
    if not hardware:
        elapse(rid, 3)
        with connect() as c:
            c.execute("""INSERT INTO samples(rental,at,cpu,gpu,memory,vram,memory_total,vram_total)
                VALUES(%s,now()-interval '2 minutes',10,20,8,4,32,16)""", (rid,))
        ten = client.get(endpoint, params={"minutes": 10, "live": True}).json()
        assert datetime.fromisoformat(ten[0]["at"]) < datetime.fromisoformat(samples()[0]["at"])
    print("PASS idle CPU, GPU, VRAM and memory sampling, ordered timestamps and live time windows")
    return times[-1]


def verify_monitor_dialog(page, rid):
    """The active-rental card opens a live chart and switches its time window."""
    card = page.locator(f'[data-monitor="{rid}"]')
    assert "模拟采样" in card.inner_text()
    values = card.locator("[data-reading] b").all_inner_texts()
    assert len(values) == 4 and all(v.endswith("%") for v in values), values
    page.locator(f'[data-samples="{rid}"]').click()
    assert "实时监控" in page.locator("#dialogTitle").inner_text()
    page.locator("#monitorPlots .monitorPlot").first.wait_for()
    assert page.locator("#monitorPlots .monitorPlot svg").count() == 4
    assert page.locator("#monitorPlots").inner_text().count("GiB") == 2
    stamp = page.locator("#sampleState").inner_text()
    page.wait_for_function("value => document.querySelector('#sampleState').textContent !== value",
                           arg=stamp, timeout=12000)
    assert "更新于" in page.locator("#sampleState").inner_text()
    for minutes in (60, 1440, 10):
        button = page.locator(f'[data-minutes="{minutes}"]')
        with page.expect_response(lambda r: f"/{rid}/samples?minutes={minutes}&live=true" in r.url) as req:
            button.click()
        assert req.value.ok and button.get_attribute("aria-pressed") == "true"
        page.locator("#monitorPlots svg").nth(3).wait_for()
    page.locator("#close").click()
    assert not page.locator("dialog").is_visible()
    print("PASS live card, four auto-refreshing charts and 10m/1h/24h windows")


def verify_weekly_charts(page, admin, model):
    """Weekly hours and share stacks retain totals while highlighting a model."""
    def check(count):
        rows = admin.get(f"stats/weekly?weeks={count}").json()
        weeks = sorted({row["week"] for row in rows})
        assert len(weeks) == count
        for chart in ("#weeklyPlot", "#weeklyShare"):
            page.wait_for_function(
                "args => document.querySelectorAll(args[0]+' .weekColumn').length === args[1]",
                arg=[chart, count])
            dates=page.locator(chart+" .weekDate").evaluate_all("""labels => labels.map(label=>{
                const rect=label.getBoundingClientRect(), plot=label.closest('.weekPlot').getBoundingClientRect();
                const axis=label.closest('.weekCanvas').getBoundingClientRect().bottom;
                return {date:label.innerText,left:rect.left,right:rect.right,
                  visible:rect.width>0 && rect.height>0 && rect.top>axis && rect.bottom<=plot.bottom
                    && rect.left>=plot.left && rect.right<=plot.right && rect.left>=0 && rect.right<=innerWidth};
            })""")
            assert [d["date"] for d in dates]==[w[5:].replace("-","/") for w in weeks], dates
            assert all(d["visible"] for d in dates),dates
            assert all(a["right"]<=b["left"] for a,b in zip(dates,dates[1:])),dates
            columns = page.locator(chart + " .weekColumn").evaluate_all("""nodes => nodes.map(n => ({
                total: Number(n.dataset.total),
                segments: Array.from(n.querySelectorAll('.weekSegment'), e => ({...e.dataset}))
            }))""")
            for week, column in zip(weeks, columns):
                hours = {r["model"]: float(r["card_hours"]) for r in rows
                         if r["week"] == week and float(r["card_hours"]) > 0}
                total = sum(hours.values())
                assert abs(column["total"] - total) < .01, (chart, week, column, total)
                segments = column["segments"]
                assert len(segments) == len(hours)
                assert {s["model"] for s in segments} == set(hours)
                for segment in segments:
                    used = hours[segment["model"]]
                    assert abs(float(segment["hours"]) - used) < .01
                    assert abs(float(segment["percent"]) - 100 * used / total) < .01

    check(8)
    page.locator("#weeklyModel").select_option(model)
    check(8)
    for count in (4, 12, 8):
        page.locator(f'[data-weeks="{count}"]').click()
        check(count)
    page.locator("#weeklyModel").select_option("")
    Path(".local").mkdir(exist_ok=True)
    page.screenshot(path=str(ROOT/".local"/"weekly-1280.png"),full_page=True)
    page.set_viewport_size({"width":390,"height":844})
    for count in (4,12,8):
        page.locator(f'[data-weeks="{count}"]').click()
        check(count)
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.screenshot(path=str(ROOT/".local"/"weekly-390.png"),full_page=True)
    page.set_viewport_size({"width":1280,"height":820})
    print("PASS 4/8/12-week stacked charts, hours, full-week denominators and model highlight")


def verify_wallet(url, admin):
    with httpx.Client(base_url=url + "/api/") as user:
        assert user.get("account").status_code == 401
        assert user.post("account/topups", json={"amount": 1}).status_code == 401
        user.post("register", json={"name": "test_user", "password": "valid-test"}).raise_for_status()
        assert wallet(user)["balance"] == 100
        for invalid in (0, -1, "2.001", "NaN", "invalid", True):
            res = user.post("account/topups", json={"amount": invalid})
            assert res.status_code == 422, (invalid, res.status_code)
        body = {"amount": "1.23", "request_id": str(uuid.uuid4())}
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda _: user.post("account/topups", json=body), range(2)))
        assert all(r.is_success for r in responses)
        assert user.post("account/topups", json={**body, "amount": "5"}).status_code == 409
        account = wallet(user)
        assert account["balance"] == Decimal("101.23") and account["topups"] == Decimal("1.23")
        assert len(account["transactions"]) == 2
        devices = [publish(admin, 60, "Concurrency GPU") for _ in range(2)]
        income = wallet(admin)["income"]
        # Both devices are available, but the wallet can only pay for one.
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda d: user.post("rentals", json={"device": d}), devices))
        assert sorted(r.status_code for r in responses) == [201, 402], [r.text for r in responses]
        rid = next(r.json()["id"] for r in responses if r.is_success)
        paid = lease(rid)
        assert paid["funded_until"] == paid["starts"] + timedelta(hours=1)
        assert wallet(user)["balance"] == Decimal("41.23")
        assert len(user.get("rentals").json()) == 1
        assert admin.get(f"rentals/{rid}/samples").status_code in (403, 404)
        assert admin.get(f"rentals/{rid}/samples?live=true").status_code in (403, 404)
        assert admin.post(f"rentals/{rid}/stop").status_code in (403, 404)
        elapse(rid, 65)
        wait_for(lambda: lease(rid)["state"] == "done", "insufficient funds shutdown")
        stopped = lease(rid)
        assert stopped["ends"] == stopped["funded_until"]
        assert stopped["amount"] == 60 and stopped["stop_reason"] == "insufficient_balance"
        assert user.get(f"rentals/{rid}/samples?live=true").status_code == 409
        assert user.get("rentals?current=true").json() == []
        assert all(d["available"] for d in user.get("devices").json() if d["id"] in devices)
        assert user.post(f"rentals/{rid}/stop").is_success
        assert wallet(admin)["income"] == income + 60
        assert wallet(user)["spending"] == 60
        assert user.post("rentals", json={"device": devices[0]}).status_code == 402

        # Deposit just enough for three hours. Simulate two missed renewals.
        user.post("account/topups", json={"amount": "138.77"}).raise_for_status()
        rid = user.post("rentals", json={"device": devices[0]}).json()["id"]
        elapse(rid, 135)
        wait_for(lambda: lease(rid)["prepaid"] == 180, "two missed hourly debits")
        assert wallet(user)["balance"] == 0
        # Schedule an exact half-hour refund despite the delayed sweep.
        elapse(rid, 20, stop_after=150)
        wait_for(lambda: lease(rid)["state"] == "done", "scheduled half-hour refund")
        ended = lease(rid)
        assert ended["amount"] == 150 and ended["stop_reason"] == "scheduled"
        account = wallet(user)
        assert account["balance"] == 30 and account["spending"] == 210 and account["prepaid"] == 0
        changes = [Decimal(str(t["amount"])) for t in account["transactions"] if t["rental"] == rid]
        assert changes == [30, -60, -60, -60]
        assert wallet(admin)["income"] == income + 210
        assert set(t["id"] for t in account["transactions"]).isdisjoint(
            t["id"] for t in wallet(admin)["transactions"])
        # A scheduled deadline exactly at the prepaid boundary wins over renewal.
        user.post("account/topups", json={"amount": 30}).raise_for_status()
        rid = user.post("rentals", json={"device": devices[0]}).json()["id"]
        elapse(rid, 61, stop_after=60)
        wait_for(lambda: lease(rid)["state"] == "done", "exact-boundary stop")
        assert lease(rid)["stop_reason"] == "scheduled"
        assert wallet(user)["balance"] == 0 and wallet(user)["spending"] == 270
        # A top-up made after funds ran out must not restart a lapsed rental.
        user.post("account/topups", json={"amount": 60}).raise_for_status()
        rid = user.post("rentals", json={"device": devices[0]}).json()["id"]
        elapse(rid, 62)
        user.post("account/topups", json={"amount": 60}).raise_for_status()
        assert lease(rid)["stop_reason"] == "insufficient_balance"
        assert wallet(user)["balance"] == 60
        print("PASS top-up validation and de-duplication, concurrent leases, automatic shutdown, "
              "catch-up, scheduled refunds, exact-boundary stop and account isolation")


def verify_rentals(url, a, b, browser):
    assert b.get("stats?scope=all").status_code == 403
    assert b.get("stats/weekly").status_code == 403
    model = "QA-" + uuid.uuid4().hex[:8]
    device = publish(a, 2.18, model)
    idle = next(d for d in a.get("stats?scope=all").json()["devices"] if d["id"] == device)
    assert float(idle["available_hours"]) > 0 and float(idle["rented_hours"]) == 0
    # Two GPU-hours on either side of a Monday midnight in Beijing.
    with connect() as c:
        hist=c.execute("""WITH t AS (SELECT date_trunc('week',now() AT TIME ZONE 'Asia/Shanghai')
                AT TIME ZONE 'Asia/Shanghai'-interval '1 week' AS boundary)
            INSERT INTO rentals(device,renter,starts,ends,rate,state,ran_at,seconds)
            SELECT %s,(SELECT id FROM users WHERE name='member'),boundary-interval '1 hour',
                boundary+interval '1 hour',2.18,'done',boundary-interval '1 hour',7200 FROM t RETURNING id""",
            (device,)).fetchone()
    totals=[float(row["card_hours"]) for row in a.get("stats/weekly").json() if row["model"]==model]
    assert len(totals)==8 and sorted(totals)==[0]*6+[2,2],totals
    b.post("account/topups", json={"amount": 12}).raise_for_status()
    before = [wallet(client)["balance"] for client in (a,b)]
    payload = dict(device=device)
    assert b.post("rentals",json={**payload,"expected_rate":2.17}).status_code == 409
    assert wallet(b)["balance"] == before[1]
    with ThreadPoolExecutor(2) as pool:
        res=list(pool.map(lambda _:b.post("rentals",json=payload),range(2)))
    assert sorted(r.status_code for r in res)==[201,409],[r.text for r in res]
    rid=next(r.json()["id"] for r in res if r.status_code==201)
    def current_ids():
        return {r["id"] for r in b.get("rentals?current=true").json()}
    assert rid in current_ids() and hist["id"] not in current_ids()
    edited = dict(price=3.8, closes=(datetime.now(timezone.utc)+timedelta(days=4)).isoformat())
    assert b.patch(f"devices/{device}/terms",json=edited).status_code==404
    assert a.patch(f"devices/{device}/terms",json=edited).is_success
    assert lease(rid)["rate"]==Decimal("2.18")
    assert a.patch(f"devices/{device}/terms",json={**edited,"price":2.18}).is_success
    assert wallet(b)["balance"] == before[1] - Decimal("2.18")
    assert b.post(f"rentals/{rid}/run").is_success
    assert b.get(f"rentals/{rid}/samples").json()
    assert b.get(f"rentals/{rid}/samples?history=true").status_code==409
    assert rid in current_ids()
    assert b.post("rentals",json=payload).status_code==409
    assert b.post(f"rentals/{rid}/cancel").status_code==409
    end = datetime.now(timezone.utc)+timedelta(hours=1)
    assert b.patch(f"rentals/{rid}/stop-time",json={"stop_at":end.isoformat()}).is_success
    assert b.patch(f"rentals/{rid}/stop-time",json={"stop_at":None}).is_success
    elapse(rid, 30)
    with ThreadPoolExecutor(2) as pool:
        res = list(pool.map(lambda _: b.post(f"rentals/{rid}/stop"),range(2)))
    assert all(r.is_success for r in res)
    assert lease(rid)["stop_reason"] == "manual"
    assert b.get(f"rentals/{rid}/samples?live=true").status_code == 409
    assert b.get(f"rentals/{rid}/samples").json()
    past=next(r for r in b.get("rentals").json() if r["has_history"] and r["gpu_count"]>1
              and datetime.fromisoformat(r["ends"])<datetime.now(timezone.utc)-timedelta(days=2))
    history=f'rentals/{past["id"]}/samples?history=true'
    assert a.get(history).status_code==404
    readings=b.get(history).json()
    assert readings and all(float(s["vram_total"])==past["vram"]*past["gpu_count"] for s in readings)
    after = [wallet(client)["balance"] for client in (a,b)]
    assert after==[before[0]+Decimal("1.09"),before[1]-Decimal("1.09")], (before,after)
    assert rid not in current_ids()
    assert next(d["available"] for d in b.get("devices").json() if d["id"]==device)
    scheduled=(datetime.now(timezone.utc)+timedelta(seconds=2)).isoformat()
    timed=b.post("rentals",json={**payload,"stop_at":scheduled}).json()["id"]
    wait_for(lambda: lease(timed)["state"] == "done", "real-time scheduled stop")
    assert lease(timed)["ends"] == datetime.fromisoformat(scheduled)
    renewed=b.post("rentals",json=payload)
    assert renewed.status_code==201,renewed.text
    verify_live_samples(b, renewed.json()["id"])
    availability=[d["available"] for d in b.get("devices").json()]
    assert availability==sorted(availability,reverse=True)
    stats=a.get("stats?scope=all")
    assert stats.is_success,stats.text
    print("PASS overlap, adjacency, cancellation, authorization, idempotent billing, telemetry and statistics")
    if not browser:
        return
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser=p.chromium.launch(channel="msedge",headless=True)
        page=browser.new_page(viewport={"width":1280,"height":820})
        page.set_default_timeout(8000)
        errors=[]
        page.on("pageerror",lambda e:errors.append(str(e)))
        page.context.add_cookies([dict(name="session",value=b.cookies["session"],url=url)])
        page.goto(url+"/#rentals")
        page.get_by_role("heading",name="我的租用").wait_for()
        page.locator(f'[data-stop="{renewed.json()["id"]}"]').wait_for()
        verify_monitor_dialog(page, renewed.json()["id"])
        page.get_by_role("button",name="用户：member",exact=True).click()
        page.get_by_role("heading",name="租用明细").wait_for()
        page.locator(f'[data-history="{past["id"]}"]').click()
        page.locator('#dayCharts svg[aria-label^="显存占用率"]').wait_for()
        assert page.locator("#sampleDay").input_value()==datetime.fromisoformat(readings[0]["at"]).astimezone(
            timezone(timedelta(hours=8))).date().isoformat()
        page.locator("#close").click()
        print("PASS renter's historical usage, dates, multi-card capacity and account isolation")
        page.locator(f'[data-bill="{rid}"]').click()
        assert "1.09" in page.locator("dialog").inner_text()
        page.locator("#close").click()
        page.locator("#topup").click()
        page.locator("#detail input[name=amount]").fill("5.43")
        page.locator("#detail form button.primary").click()
        page.locator("dialog").wait_for(state="hidden")
        page.locator("#transactionType").select_option("topup")
        page.locator("#transactions").get_by_text("5.43", exact=False).first.wait_for()
        with page.expect_download() as download:
            page.locator("#exportLedger").click()
        csv = download.value.path().read_text("utf-8-sig")
        assert "5.43" in csv and "充值" in csv and "预扣" not in csv
        page.get_by_role("button",name="退出登录").click()
        page.get_by_role("button",name="登录",exact=True).wait_for()
        # Reproduce a cached document that still references an obsolete CSS file.
        old_html=(Path(__file__).resolve().parents[1]/"web/index.html").read_text("utf-8")
        old_html=old_html.replace('/static/style.css','data:text/css,body%7Bmargin:0%7D')
        page.route("**/legacy-market-test",lambda route:route.fulfill(content_type="text/html",body=old_html))
        page.goto(url+"/legacy-market-test")
        page.locator("[data-book]").first.wait_for()
        assert page.locator(".marketLayout").evaluate("(el) => getComputedStyle(el).display")=="grid"
        page.goto(url+"/static/index.html")
        page.locator("[data-book]").first.wait_for()
        assert page.locator(".marketLayout").evaluate("(el) => getComputedStyle(el).display")=="grid"
        response=page.goto(url+"/?v=market-20261206-2")
        assert response.headers["cache-control"]=="no-store"
        page.locator("[data-book]").first.wait_for()
        sidebar=page.locator(".marketFilters").bounding_box()
        listing=page.locator(".instanceList").bounding_box()
        assert sidebar["x"]+sidebar["width"] < listing["x"]
        first,second=[page.locator("#models button").nth(i).bounding_box() for i in range(2)]
        assert second["y"]-first["y"]-first["height"] >= 8
        page.locator('#models [data-value^="QA-"]').first.click()
        assert page.locator('#models [aria-pressed="true"] small').inner_text()=="0 / 1"
        assert page.locator('#cards [data-value="2"] small').inner_text()=="0 / 1"
        page.locator('#onlyFree').check()
        assert page.locator("[data-book]").count()==0
        page.locator('#onlyFree').uncheck()
        page.locator('#models [data-value=""]').click()
        page.locator('#cards [data-value="2"]').click()
        page.wait_for_function("document.querySelectorAll('[data-book]').length>0 && [...document.querySelectorAll('.hardware strong')].every(e=>e.textContent.endsWith('× 2'))")
        page.locator('#cards [data-value=""]').click()
        page.locator("[data-compare]").nth(0).check()
        page.locator("[data-compare]").nth(1).check()
        page.locator("[data-compare-open]").click()
        assert "小时价格" in page.locator("dialog").inner_text()
        page.locator("#close").click()
        page.locator("[data-compare-clear]").click()
        page.locator("[data-favorite]").first.click()
        page.locator("#favoritesOnly").check()
        assert page.locator("[data-book]").count()==1
        page.locator("#favoritesOnly").uncheck()
        page.get_by_role("button",name="登录",exact=True).click()
        page.get_by_label("账号",exact=True).fill("admin")
        page.get_by_label("密码",exact=True).fill("admin")
        page.locator("dialog").get_by_role("button",name="登录",exact=True).click()
        page.get_by_role("link",name="管理",exact=True).click()
        page.get_by_text("热门型号",exact=True).wait_for()
        assert page.locator("[data-rank]").count()<=10
        assert page.locator("#rankChart").bounding_box()["y"] < page.locator("#statsRows").bounding_box()["y"]
        page.get_by_role("link",name="型号周热度",exact=True).click()
        verify_weekly_charts(page, a, model)
        page.get_by_role("link",name="返回管理").click()
        page.locator(f'[data-usage="{device}"]').click()
        page.locator("#lease").select_option(str(rid))
        page.get_by_role("heading",name="GPU 利用率").wait_for()
        assert any("内存占用率" in name for name in page.locator("#dayCharts h3").all_inner_texts())
        assert any("显存占用率" in name for name in page.locator("#dayCharts h3").all_inner_texts())
        page.locator("#dayCharts details summary").click()
        assert "内存" in page.locator("#dayCharts").inner_text()
        vram=page.locator('#dayCharts svg[aria-label^="显存占用率"] circle title').all_text_contents()
        cells=page.locator('#dayCharts tbody td[data-metric="显存"]').evaluate_all(
            """cells=>cells.map(td=>[td.querySelector('small').textContent,td.querySelector('b').textContent])""")
        assert len(vram)==len(cells)>0
        for title,(cell,pct) in zip(vram,cells):
            used,capacity=cell.split(" GiB")[0].split(" / ")
            expected=100*float(used)/float(capacity)
            assert abs(float(title.split(" · ")[1].strip(" %"))-expected)<.1,(title,cell)
            assert abs(float(pct.strip("%"))-expected)<.1,cell
        assert page.locator("#dayCharts svg").first.get_by_text("24:00").count()==1
        page.locator("#close").click()
        page.get_by_role("link",name="市场",exact=True).click()
        page.locator("[data-book]").first.wait_for()
        Path(".local").mkdir(exist_ok=True)
        page.screenshot(path=".local/market-test.png")
        page.set_viewport_size({"width":390,"height":844})
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.screenshot(path=".local/mobile-test.png")
        for width in (390, 768, 1280):
            page.set_viewport_size({"width":width,"height":820})
            page.reload()
            page.locator("[data-book]").first.wait_for()
            checkbox=page.get_by_role("checkbox",name="仅看可用")
            label=page.locator(".availabilityFilter[for=onlyFree] span")
            box=checkbox.bounding_box()
            caption=label.bounding_box()
            assert box["x"]+box["width"] <= caption["x"]
            assert abs(box["y"]+box["height"]/2-caption["y"]-caption["height"]/2)<=1
            label.click()
            assert checkbox.is_checked()
            checkbox.focus()
            page.keyboard.press("Space")
            assert not checkbox.is_checked()
            if width<=800:
                page.locator(".marketFilters > summary").click()
                assert page.locator("#models").is_visible()
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        print("PASS checkbox alignment, label click and keyboard at 390/768/1280 px")
        assert not errors,errors
        print("PASS desktop/mobile market, login, admin ranking and rental plots")
        verify_browser_payment(url, browser, a)
        browser.close()


def verify_browser_payment(url, browser, admin):
    """A new account gets a small shortfall, pays, rents, then runs out at renewal."""
    device = publish(admin, 101, "Budget GPU")
    with httpx.Client(base_url=url + "/api/") as user:
        user.post("register", json={"name": "budget", "password": "billing-test"}).raise_for_status()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.set_default_timeout(8000)
        page.context.add_cookies([dict(name="session", value=user.cookies["session"], url=url)])
        page.goto(url)
        page.locator(f'[data-book="{device}"]').click()
        page.get_by_role("button", name="去充值").click()
        page.locator("#detail input[name=amount]").fill("1.00")
        page.get_by_role("button", name="确认充值").click()
        page.get_by_role("button", name="确认租用").click()
        try:
            page.locator(".fundingWarning").wait_for(timeout=15000)
        except Exception:
            active=user.get("rentals?current=true").json()
            print("funding warning debug",page.url,"active",len(active),
                  "balance",user.get("account?summary=true").json(),
                  "visible leases",page.locator(".consoleLease").count(),
                  "main",page.locator("main").inner_text()[:700])
            raise
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        rid = user.get("rentals?current=true").json()[0]["id"]
        assert wallet(user)["balance"] == 0
        page.locator(f'[data-samples="{rid}"]').click()
        page.locator("#monitorPlots svg").nth(3).wait_for()
        assert page.locator("dialog").evaluate("d=>d.scrollWidth<=d.clientWidth")
        elapse(rid, 61)
        wait_for(lambda: lease(rid)["state"] == "done", "budget GPU shutdown")
        page.wait_for_function("document.querySelector('#sampleState')?.textContent.includes('租约已结束')")
        page.locator("#close").click()
        page.get_by_role("button", name="用户：budget", exact=True).click()
        page.locator("#rentalHistory").get_by_text("余额不足自动停机").wait_for()
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.locator("#transactionType").select_option("charge")
        assert "101.00" in page.locator("#transactions").inner_text()
        page.close()
        print("PASS mobile top-up, booking, low funds warning, stop reason and ledger")


if __name__ == "__main__":
    with isolated_server() as url, httpx.Client(base_url=url + "/api/") as a, httpx.Client(base_url=url + "/api/") as b:
        for client,name in [(a,"admin"),(b,"member")]:
            client.post("login",json={"name":name,"password":name}).raise_for_status()
        verify_wallet(url, a)
        verify_rentals(url, a, b, "--api-only" not in sys.argv)
