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
        SELECT p.archived,p.id,p.opens,p.closes,
        EXISTS(SELECT 1 FROM gpu_nodes WHERE device=p.id) AS hardware,
        coalesce((SELECT seen>now()-interval '20 seconds' FROM gpu_nodes WHERE device=p.id),false) AS online,
        (SELECT count(*) FROM rentals WHERE device=p.id AND state='reserved' AND starts<=now()
            AND (ends IS NULL OR ends>now())) AS active_rentals,p.model,p.kind,p.gpu_count,p.cores,p.memory,p.cpu_model,p.listed,p.vram,p.price,
        greatest(0,extract(epoch FROM p.b-p.a))/3600 AS available_hours,
        coalesce(sum(greatest(0,extract(epoch FROM least(r.ends,p.b,
            CASE WHEN r.state='done' AND NOT r.on_demand THEN r.ran_at+r.seconds*interval '1 second' END)
            -greatest(r.starts,p.a)))/3600) FILTER(WHERE r.id IS NOT NULL AND p.a<p.b),0) AS rented_hours,
        coalesce(sum(greatest(0,extract(epoch FROM least(r.ran_at+r.seconds*interval '1 second',p.b)-greatest(r.ran_at,p.a)))) FILTER(WHERE r.ran_at IS NOT NULL AND r.seconds>0),0)/3600 AS run_hours,
        coalesce(sum(b.amount) FILTER(WHERE b.created BETWEEN p.a AND p.b AND r.currency='CNY'),0) AS revenue,
        count(r.id) FILTER(WHERE r.starts>=p.a) AS orders,
        array_remove(array_agg(DISTINCT r.renter) FILTER(WHERE r.starts>=p.a),NULL) AS renters
        FROM period p LEFT JOIN rentals r ON r.device=p.id AND r.state<>'cancelled' AND r.starts<p.b AND (r.ends IS NULL OR r.ends>p.a)
        LEFT JOIN bills b ON b.rental=r.id GROUP BY p.archived,p.id,p.opens,p.closes,p.model,p.kind,p.gpu_count,p.cores,p.memory,p.cpu_model,p.listed,p.vram,p.price,p.a,p.b ORDER BY p.id""",
        (days,scope=="all",user["id"])).fetchall()
    ranking={}
    for d in devices:
        renters=d.pop("renters") or []
        if not d["gpu_count"]:
            continue
        name=d["model"]
        group=ranking.setdefault(name,dict(model=name,card_hours=0,orders=0,renters=set(),rented_hours=0,available_hours=0))
        group["orders"]+=d["orders"]
        group["renters"].update(renters)
        group["card_hours"]+=d["run_hours"]*d["gpu_count"]
        for k in ("rented_hours","available_hours"):
            group[k]+=d[k]
    for group in ranking.values():
        group["renters"]=len(group["renters"])
    return {"devices":devices,"ranking":sorted((g for g in ranking.values() if g["card_hours"]>0),key=lambda g:(-g["card_hours"],g["model"]))[:10]}

@router.get("/stats/weekly")
def weekly(weeks:int=Query(8,ge=2,le=26),user=Depends(member),c=Depends(db)):
    if not user["admin"]:
        fail(403,"需要管理员权限")
    return c.execute("""WITH calendar AS (
        SELECT day::date AS week, day AT TIME ZONE 'Asia/Shanghai' AS a,
               least((day+interval '7 days') AT TIME ZONE 'Asia/Shanghai', now()) AS b
        FROM generate_series(date_trunc('week',now() AT TIME ZONE 'Asia/Shanghai')
               - (%s-1)*interval '1 week',date_trunc('week',now() AT TIME ZONE 'Asia/Shanghai'),
               interval '1 week') AS day
    ), runs AS (
        SELECT d.model,d.gpu_count,r.ran_at AS starts,r.ran_at+r.seconds*interval '1 second' AS ends
        FROM rentals r JOIN devices d ON d.id=r.device
        WHERE r.state='done' AND r.ran_at IS NOT NULL AND r.seconds>0 AND d.gpu_count>0
    )
    SELECT w.week,m.model,coalesce(sum(extract(epoch FROM least(w.b,r.ends)-greatest(w.a,r.starts))
           *r.gpu_count/3600) FILTER(WHERE r.starts IS NOT NULL),0) AS card_hours
    FROM calendar w CROSS JOIN (SELECT DISTINCT model FROM devices WHERE gpu_count>0) m
    LEFT JOIN runs r ON r.model=m.model AND r.starts<w.b AND r.ends>w.a
    GROUP BY w.week,m.model ORDER BY w.week,m.model""",(weeks,)).fetchall()

@router.get("/devices/{device}/usage")
def usage(device:int,days:int=Query(7,ge=1,le=90),user=Depends(member),c=Depends(db)):
    if not c.execute("SELECT id FROM devices WHERE id=%s AND (owner=%s OR %s)",(device,user["id"],user["admin"])).fetchone():
        fail(404,"设备不存在或无权限")
    return c.execute("""SELECT r.id,r.starts,r.ends,r.state,r.seconds,b.amount,EXISTS(SELECT 1 FROM gpu_nodes n WHERE n.device=r.device) AS hardware,
        coalesce((SELECT json_agg(json_build_object('at',s.at,'cpu',s.cpu,'gpu',s.gpu,'vram',s.vram,
            'memory',s.memory,'memory_total',s.memory_total,'memory_source',s.memory_source,'vram_total',s.vram_total)
        ORDER BY s.at) FROM samples s WHERE s.rental=r.id),'[]') AS samples
        FROM rentals r LEFT JOIN bills b ON b.rental=r.id WHERE r.device=%s AND (r.ends IS NULL OR r.ends>now()-make_interval(days=>%s))
        ORDER BY r.starts DESC""",(device,days)).fetchall()
