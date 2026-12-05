import os,sys,uuid
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone,timedelta
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import httpx
from db import connect
from playwright.sync_api import sync_playwright
url="http://127.0.0.1:8765"
a=httpx.Client(base_url=url+"/api/")
b=httpx.Client(base_url=url+"/api/")
for client,name,key in [(a,"admin","ADMIN_PASSWORD"),(b,"member","MEMBER_PASSWORD")]:
    resp=client.post("login",json={"name":name,"password":os.environ[key]})
    assert resp.status_code==200,resp.text
assert b.get("stats?scope=all").status_code==403
start=datetime.now(timezone.utc)-timedelta(seconds=2)
end=start+timedelta(hours=1)
device=a.post("devices",json=dict(model="QA-"+uuid.uuid4().hex[:8],kind="GPU",cores=8,memory=32,vram=8,price=4,opens=(start-timedelta(days=1)).isoformat(),closes=(end+timedelta(days=2)).isoformat())).json()["id"]
try:
    payload=dict(device=device,starts=start.isoformat(),ends=end.isoformat())
    with ThreadPoolExecutor(2) as pool:
        res=list(pool.map(lambda _:b.post("rentals",json=payload),range(2)))
    assert sorted(r.status_code for r in res)==[201,409],[r.text for r in res]
    rid=next(r.json()["id"] for r in res if r.status_code==201)
    for _ in range(2):
        receipt=b.post(f"rentals/{rid}/run")
        assert receipt.is_success and float(receipt.json()["amount"])==4,receipt.text
    row=a.get(f"devices/{device}/usage").json()[0]
    assert len(row["samples"])==12 and float(row["amount"])==4
    adj=b.post("rentals",json={**payload,"starts":end.isoformat(),"ends":(end+timedelta(hours=1)).isoformat()})
    assert adj.status_code==201,adj.text
    assert b.post(f"rentals/{adj.json()['id']}/cancel").is_success
    stats=a.get("stats?scope=all")
    assert stats.is_success,stats.text
    print("PASS overlap, adjacency, cancellation, authorization, idempotent billing, telemetry and statistics")
    with sync_playwright() as p:
        browser=p.chromium.launch(channel="msedge",headless=True)
        page=browser.new_page(viewport={"width":1280,"height":820})
        errors=[]
        page.on("pageerror",lambda e:errors.append(str(e)))
        page.goto(url);page.locator("[data-book]").first.wait_for()
        page.get_by_role("button",name="CPU",exact=True).click()
        page.get_by_text("AMD EPYC",exact=False).first.wait_for()
        page.get_by_role("button",name="全部",exact=True).click()
        page.get_by_role("button",name="登录",exact=True).click()
        page.get_by_label("账号",exact=True).fill("admin")
        page.get_by_label("密码",exact=True).fill(os.environ["ADMIN_PASSWORD"])
        page.locator("dialog").get_by_role("button",name="登录",exact=True).click()
        page.get_by_role("link",name="管理",exact=True).click()
        page.get_by_text("热门型号",exact=True).wait_for()
        page.locator("[data-usage]").first.click()
        page.get_by_role("heading",name="GPU 利用率").wait_for()
        page.locator("#close").click()
        page.get_by_role("link",name="市场",exact=True).click()
        page.locator("[data-book]").first.wait_for()
        Path(".local").mkdir(exist_ok=True)
        page.screenshot(path=".local/market.png")
        page.set_viewport_size({"width":390,"height":844})
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.screenshot(path=".local/mobile.png")
        assert not errors,errors
        print("PASS desktop/mobile market, login, admin ranking and rental plots")
        browser.close()
finally:
    with connect() as c:
        for table in ["samples","bills"]:
            c.execute("DELETE FROM "+table+" WHERE rental IN (SELECT id FROM rentals WHERE device=%s)",(device,))
        c.execute("DELETE FROM rentals WHERE device=%s",(device,))
        c.execute("DELETE FROM devices WHERE id=%s",(device,))
    for client in (a,b):
        client.post("logout");client.close()
