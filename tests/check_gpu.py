"""Optional hardware integration check. Requires the local lab image, NVIDIA and Docker."""
import httpx
from check import isolated_server, connect, elapse, wait_for, lease, verify_live_samples
from datetime import datetime,timedelta
from decimal import Decimal
from unittest.mock import patch
import local_gpu


def main():
    with connect() as c:
        assert not c.execute("""SELECT 1 FROM gpu_nodes n JOIN rentals r ON r.device=n.device
            WHERE r.state='reserved' OR EXISTS(SELECT 1 FROM gpu_workspaces WHERE rental=r.id)""").fetchone(), "GPU in use"
    assert not local_gpu.docker("ps","-aq","--filter","label=campus.gpu=local-v1"), "Lab already exists"
    with isolated_server() as url, httpx.Client(base_url=url+"/api/", timeout=100) as client, \
            httpx.Client(base_url=url+"/api/", timeout=100) as other:
        test_device = local_gpu.attach()
        with connect() as c:
            c.execute("SELECT setval(pg_get_serial_sequence('rentals','id'),1000000000)")
            c.execute("UPDATE devices SET price=100 WHERE id=%s",(test_device,))
        client.post("register",json={"name":"gpu_test","password":"temporary-gpu"}).raise_for_status()
        other.post("register",json={"name":"gpu_other","password":"other-gpu"}).raise_for_status()
        release_path=f"rentals/workspaces/{test_device}"
        wait_for(lambda:any(d["hardware"] and d["available"] for d in client.get("devices").json()),"GPU online")
        response=client.post("rentals",json={"device":test_device})
        response.raise_for_status()
        rid=response.json()["id"]
        assert rid>1000000000
        def inside(script):
            return local_gpu.docker("exec",local_gpu.container(rid),"python","-c",script)

        def rent_and_start(user, saved=None):
            nonlocal rid
            result=user.post("rentals",json={"device":test_device})
            result.raise_for_status()
            rid=result.json()["id"]
            active=user.get("rentals?current=true").json()
            assert len(active)==1 and active[0]["id"]==rid
            if saved:
                # Re-booking through the market restores the saved workspace too.
                assert active[0]["lab_open"] and active[0]["workspace"]["expires_at"] is None
                assert user.delete(release_path,params=saved).status_code==409
            else:
                assert not active[0]["lab_open"] and active[0]["workspace"] is None
            user.post(f"rentals/{rid}/lab").raise_for_status()

        def storage(name="gpu_test"):
            with connect() as c:
                return c.execute("""SELECT s.* FROM gpu_storage s JOIN users u ON u.id=s.renter
                    WHERE u.name=%s AND s.device=%s""",(name,test_device)).fetchone()

        def latest():
            return client.get(f"rentals/{rid}/samples?minutes=10&live=true").json()[-1]
        try:
            before_lab = verify_live_samples(client, rid, hardware=True)
            assert float(latest()["memory"])==0 and float(latest()["memory_total"])==2
            lab=client.post(f"rentals/{rid}/lab")
            lab.raise_for_status()
            assert httpx.get(lab.json()["url"],follow_redirects=True).status_code==200
            volume=storage()["volume"]
            assert storage()["expires_at"] is None
            assert inside("print(open('/sys/fs/cgroup/memory.max').read())")==str(2**31)
            assert inside("print(open('/sys/fs/cgroup/memory.swap.max').read())")=="0"
            assert latest()["memory_source"]=="instance" and 0<float(latest()["memory"])<2
            baseline=float(latest()["memory"])
            local_gpu.docker("exec","-d",local_gpu.container(rid),"python","-c",
                "import time; data=bytearray(96*1024**2); time.sleep(9)")
            wait_for(lambda: float(latest()["memory"] or 0)>baseline+.055,"container RAM rose under load")
            assert float(latest()["memory_total"])==2
            print("PASS measured container RAM under load, 2 GiB limit and no swap")
            inside("""import pathlib,site,venv
pathlib.Path("project.py").write_text("print('saved code')")
venv.create(".venv",with_pip=True)
p=pathlib.Path(site.getusersitepackages())
p.mkdir(parents=True,exist_ok=True)
(p / "workspace_check.py").write_text("value = 4242")
""")
            assert inside("import workspace_check; print(workspace_check.value)")=="4242"
            run=client.post(f"rentals/{rid}/run")
            run.raise_for_status()
            assert run.json()["result"]==1073741824
            readings=client.get(f"rentals/{rid}/samples?minutes=10&live=true").json()
            assert datetime.fromisoformat(readings[-1]["at"]) > before_lab
            assert all(readings[-1][key] is not None for key in ("cpu","gpu","memory","vram"))
            print("PASS JupyterLab, CUDA and GPU telemetry")
            elapse(rid,61)
            wait_for(lambda:lease(rid)["state"]=="done","shutdown")
            assert lease(rid)["stop_reason"]=="insufficient_balance"
            assert lease(rid)["amount"]==100
            assert client.get(f"rentals/{rid}/samples?live=true").status_code == 409
            assert not local_gpu.docker("ps","-aq","--filter","name="+local_gpu.container(rid))
            assert client.get("account").json()["balance"] in [0,"0.00"]
            assert next(d for d in client.get("devices").json() if d["id"]==test_device)["available"]
            print("PASS zero balance auto-stop and Docker release")
            saved=client.get("rentals/workspaces").json()
            assert len(saved)==1 and saved[0]["used_bytes"]>0 and "volume" not in saved[0]
            assert datetime.fromisoformat(saved[0]["expires_at"])-datetime.fromisoformat(saved[0]["saved_at"])==timedelta(days=10)
            assert other.get("rentals/workspaces").json()==[]
            original={"saved_at":saved[0]["saved_at"]}
            assert client.delete(release_path).status_code==422
            assert other.delete(release_path,params=original).status_code==404
            local_gpu.cleanup_storage()
            assert storage()["volume"]==volume
            rent_and_start(other)
            assert inside("from pathlib import Path; print(Path('project.py').exists())")=="False"
            assert inside("import importlib.util; print(importlib.util.find_spec('workspace_check'))")=="None"
            other.post(f"rentals/{rid}/stop").raise_for_status()
            other_rid=rid
            print("PASS workspace inaccessible to another renter on the same device")
            client.post("account/topups",json={"amount":200}).raise_for_status()
            rent_and_start(client,original)
            assert storage()["volume"]==volume and storage()["expires_at"] is None
            assert client.get("rentals/workspaces").json()==[]
            assert client.delete(release_path,params=original).status_code==409
            assert local_gpu.docker("exec",local_gpu.container(rid),".venv/bin/python","project.py")=="saved code"
            assert inside("import workspace_check; print(workspace_check.value)")=="4242"
            client.post(f"rentals/{rid}/stop").raise_for_status()
            assert storage()["expires_at"]>datetime.fromisoformat(saved[0]["expires_at"])
            # A confirmation from the first lease cannot delete its newer revision.
            assert client.delete(release_path,params=original).status_code==409
            assert storage()["volume"]==volume and volume in local_gpu.docker("volume","ls","-q").splitlines()
            print("PASS code, venv and user site packages restored after re-renting")

            # Confirming a saved workspace restores it before the user opens JupyterLab.
            current_save=client.get("rentals/workspaces").json()
            direct={"device":test_device,"saved_at":current_save[0]["saved_at"]}
            before=client.get("account").json()
            history=client.get("rentals").json()

            def check_rollback():
                assert client.get("account").json()==before
                assert client.get("rentals").json()==history
                assert client.get("rentals/workspaces").json()==current_save
                assert storage()["volume"]==volume
                assert next(d for d in client.get("devices").json() if d["id"]==test_device)["available"]

            assert client.post("rentals",json={**direct,**original}).status_code==409
            check_rollback()
            with patch.object(local_gpu,"launch",side_effect=RuntimeError("test launch failure")) as launch:
                assert client.post("rentals",json=direct).status_code==503
                assert launch.call_count==1
            check_rollback()
            print("PASS stale workspace and failed launch preserve files, leases and wallet")

            resumed=client.post("rentals",json=direct)
            assert resumed.status_code==201
            data=resumed.json()
            rid=data["id"]
            assert data["funded_until"] and Decimal(str(data["prepaid"]))==100
            assert "url" not in data and "token" not in data
            active=client.get("rentals?current=true").json()
            assert len(active)==1 and active[0]["id"]==rid and active[0]["lab_open"]
            assert active[0]["workspace"]["expires_at"] is None
            assert storage()["volume"]==volume and storage()["expires_at"] is None
            assert local_gpu.docker("exec",local_gpu.container(rid),".venv/bin/python","project.py")=="saved code"
            assert inside("import workspace_check; print(workspace_check.value)")=="4242"
            charged=client.get("account").json()
            assert Decimal(str(charged["balance"]))==Decimal(str(before["balance"]))-100
            assert len(charged["transactions"])==len(before["transactions"])+1
            with patch.object(local_gpu,"launch",side_effect=RuntimeError("unexpected relaunch")) as launch:
                opened=client.post(f"rentals/{rid}/lab")
                opened.raise_for_status()
                reopened=client.post(f"rentals/{rid}/lab")
                assert reopened.status_code==200 and reopened.json()["url"]==opened.json()["url"]
                assert launch.call_count==0
            with httpx.Client(follow_redirects=True) as browser:
                page=browser.get(opened.json()["url"])
                assert page.status_code==200 and page.url.path=="/lab"
                assert browser.get(page.url.copy_with(path="/api/status",query=None),
                                   follow_redirects=False).status_code==200
            assert client.get("account").json()==charged
            client.post(f"rentals/{rid}/stop").raise_for_status()
            print("PASS automatic restore, single charge and idempotent JupyterLab access")
            with connect() as c:
                c.execute("UPDATE gpu_storage SET expires_at=now()-interval '1 second' WHERE volume=%s",(volume,))
            assert client.get("rentals/workspaces").json()==[]
            local_gpu.cleanup_storage()
            assert not storage() and volume not in local_gpu.docker("volume","ls","-q").splitlines()
            remaining=other.get("rentals/workspaces").json()
            assert len(remaining)==1
            print("PASS expired storage released and unexpired workspace retained")
            other_volume=storage("gpu_other")["volume"]
            before=other.get("account").json()
            bill=lease(other_rid)
            assert bill["state"]=="done" and bill["amount"] is not None
            assert other.delete(release_path,params={"saved_at":remaining[0]["saved_at"]}).status_code==200
            assert other.get("rentals/workspaces").json()==[] and not storage("gpu_other")
            assert other_volume not in local_gpu.docker("volume","ls","-q").splitlines()
            assert lease(other_rid)==bill and other.get("account").json()==before
            print("PASS manual release, owner and revision checks, active lease protection and preserved billing")
        finally:
            for user in (client,other):
                for current in user.get("rentals?current=true").json():
                    user.post(f"rentals/{current['id']}/stop")
                    local_gpu.remove(current["id"])
            # Only volumes created inside this disposable test schema.
            with connect() as c:
                assert c.execute("SELECT current_schema() AS s").fetchone()["s"].startswith("compute_qa_")
                for s in c.execute("SELECT volume FROM gpu_storage").fetchall():
                    local_gpu.delete_volume(s["volume"])


if __name__=="__main__":
    main()
