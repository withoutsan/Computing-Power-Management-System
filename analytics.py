from typing import Literal
from fastapi import APIRouter,Depends,Query
from app import db,member,fail

router=APIRouter(prefix="/api",tags=["看板"])

@router.get("/stats")
def stats(scope:Literal["mine","all"]="mine",days:int=Query(7,ge=1,le=90),user=Depends(member),c=Depends(db)):
    if scope=="all" and not user["admin"]:
        fail(403,"需要管理员权限")
    devices=c.execute("""WITH win AS (SELECT now()-make_interval(days=>%s) AS a,now() AS b),
        period AS (SELECT d.*,greatest(d.opens,w.a) AS a,least(d.closes,w.b) AS b FROM devices d CROSS JOIN win w
                   WHERE %s OR d.owner=%s)
        SELECT p.id,p.model,p.kind,p.listed,p.vram,p.price,
        greatest(0,extract(epoch FROM p.b-p.a))/3600 AS available_hours,
        coalesce(sum(extract(epoch FROM least(r.ends,p.b)-greatest(r.starts,p.a))/3600),0) AS rented_hours,
        coalesce(sum(r.seconds) FILTER(WHERE r.ran_at BETWEEN p.a AND p.b),0)/3600 AS run_hours,
        coalesce(sum(b.amount) FILTER(WHERE b.created BETWEEN p.a AND p.b),0) AS revenue,
        count(r.id) FILTER(WHERE r.starts>=p.a) AS orders,
        array_remove(array_agg(DISTINCT r.renter) FILTER(WHERE r.starts>=p.a),NULL) AS renters
        FROM period p LEFT JOIN rentals r ON r.device=p.id AND r.state<>'cancelled' AND r.starts<p.b AND r.ends>p.a
        LEFT JOIN bills b ON b.rental=r.id GROUP BY p.id,p.model,p.kind,p.listed,p.vram,p.price,p.a,p.b ORDER BY p.id""",
        (days,scope=="all",user["id"])).fetchall()
    ranking={}
    for d in devices:
        name=d["model"]
        group=ranking.setdefault(name,dict(model=name,orders=0,renters=set(),rented_hours=0,available_hours=0))
        group["orders"]+=d["orders"]
        group["renters"].update(d.pop("renters") or [])
        for k in ("rented_hours","available_hours"):
            group[k]+=d[k]
    for group in ranking.values():
        group["renters"]=len(group["renters"])
    return {"devices":devices,"ranking":sorted(ranking.values(),key=lambda g:(-g["orders"],g["model"]))}

@router.get("/devices/{device}/usage")
def usage(device:int,days:int=Query(7,ge=1,le=90),user=Depends(member),c=Depends(db)):
    if not c.execute("SELECT id FROM devices WHERE id=%s AND (owner=%s OR %s)",(device,user["id"],user["admin"])).fetchone():
        fail(404,"设备不存在或无权限")
    return c.execute("""SELECT r.id,r.starts,r.ends,r.state,r.seconds,b.amount,
        coalesce((SELECT json_agg(json_build_object('at',s.at,'cpu',s.cpu,'gpu',s.gpu,'vram',s.vram)
        ORDER BY s.at) FROM samples s WHERE s.rental=r.id),'[]') AS samples
        FROM rentals r LEFT JOIN bills b ON b.rental=r.id WHERE r.device=%s AND r.ends>now()-make_interval(days=>%s)
        ORDER BY r.starts DESC""",(device,days)).fetchall()
