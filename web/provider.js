export function setupProvider(ctx){
 const {$,main,detail,dialog,api,modal,form,submit,notify,btn,head,empty,table,esc,fmt,money,stamp,
 gpuSpec,allocation,status,local,iso,lineChart,route,publish,isCurrent,ratio,bar,pct}=ctx;
 let days=30;
async function weeklyView(version){
 const rows=await api("stats/weekly?weeks=12");
 if(!isCurrent(version))return;
 const palette=["#246a58","#6499d8","#e7ae57","#a28bc9","#61b5a0","#d97969","#5067a1","#acb759","#a06d54","#5795a4"];
 const series=new Map(),calendar=new Map();
 for(const row of rows){
  if(!series.has(row.model))series.set(row.model,{model:row.model,total:0});
  if(!calendar.has(row.week))calendar.set(row.week,{week:row.week,total:0,values:new Map()});
  const amount=Number(row.card_hours),w=calendar.get(row.week);
  series.get(row.model).total+=amount;
  w.values.set(row.model,amount);
  w.total+=amount;
 }
 const models=[...series.values()].sort((a,b)=>b.total-a.total);
 models.forEach((m,i)=>m.color=palette[i]||`hsl(${(137*i)%360} 46% 51%)`);
 const number=n=>n>0&&n<.01?"<0.01":fmt(n);
 const share=(n,total)=>total?number(n*100/total)+"%":"—";
 const shortDate=w=>w.slice(5).replace("-","/");
 const back='<a class="weeklyBack" href="#admin"><svg aria-hidden="true" width="16" height="16" viewBox="0 0 16 16"><path d="M10 3 5 8l5 5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>返回管理</a>';
 main.innerHTML=`<div id="weeklyView">${back}
  <div class="weeklyHead"><h1>型号周热度</h1><div class="weeklyTools">
   <select id="weeklyModel" aria-label="高亮型号"><option value="">全部型号</option>${models.map(m=>`<option>${esc(m.model)}</option>`).join("")}</select>
   <div class="group" role="group" aria-label="统计范围">${[4,8,12].map(n=>btn(n+" 周",`data-weeks="${n}"`)).join("")}</div>
  </div></div>
  <div class="weeklyLayout">
   <div class="weeklyCharts"><section id="weeklyPlot"></section><section id="weeklyShare"></section></div>
   <aside id="weeklyDetail"></aside>
  </div><details id="weeklyData"><summary>每周明细</summary><div></div></details></div>`;
 let count=8,focus="",weeks=[],chosen;
 const select=$("#weeklyModel"),panel=$("#weeklyDetail");
 function chart(percent){
  const peak=Math.max(0,...weeks.map(w=>w.total)),unit=10**Math.floor(Math.log10((peak||4)/4));
  const max=percent?100:Math.ceil((peak||4)/4/unit)*unit*4;
  const grid=[0,1,2,3,4].map(step=>`<div class="weekTick" style="bottom:${step*25}%"><span>${number(step*max/4)}${percent?"%":""}</span></div>`).join("");
  const columns=weeks.map((w,i)=>{
   const pieces=models.map(({model,color})=>{
    const n=w.values.get(model)||0;
    if(!n)return "";
    const p=n*100/w.total;
    const text=`${model} · ${number(n)} 卡小时 · ${share(n,w.total)}`;
    return `<span class="weekSegment" data-model="${esc(model)}" data-hours="${n}" data-percent="${p}" title="${esc(text)}" style="height:${percent?p:n*100/max}%;background:${color}"></span>`;
   }).join("");
   const value=focus?w.values.get(focus)||0:w.total;
   const label=w.total?(percent?(focus?share(value,w.total):""):number(value)):"";
   const y=percent?(w.total?100:0):100*w.total/max;
   return `<button class="weekColumn" data-week="${i}" data-total="${w.total}" aria-label="${w.week} 起，${number(w.total)} 卡小时" aria-pressed="${i===chosen}">
    <span class="weekStack">${pieces}</span><b style="bottom:calc(${y}% + 5px)">${esc(label)}</b>
    <span class="weekDate">${shortDate(w.week)}</span></button>`;
  }).join("");
  return `<div class="weekHeading"><h2>${percent?"型号占比":"每周卡小时"}</h2><small>${percent?"占当周全部卡小时":"周一开始 · 北京时间"}</small></div>
   <div class="weekPlot" data-count="${weeks.length}"><div class="weekCanvas">${grid}${columns}</div></div>`;
 }
 function inspect(index){
  chosen=index;
  const w=weeks[index];
  main.querySelectorAll(".weekColumn").forEach(b=>b.setAttribute("aria-pressed",+b.dataset.week===chosen));
  const end=new Date(Date.parse(w.week)+6*86400000).toISOString().slice(0,10);
  $("#weeklyPeriod").textContent=shortDate(w.week)+" – "+shortDate(end)+(index===weeks.length-1?" · 本周":"");
  $("#weeklyTotal").textContent=number(w.total);
  panel.querySelectorAll("[data-series]").forEach(row=>{
   const n=w.values.get(models[+row.dataset.series].model)||0;
   row.querySelector("b").textContent=number(n);
   row.querySelector("small").textContent=share(n,w.total);
  });
 }
 function draw(){
  weeks=[...calendar.values()].slice(-count);
  main.querySelectorAll("[data-weeks]").forEach(b=>b.setAttribute("aria-pressed",+b.dataset.weeks===count));
  if(!weeks.length){$(".weeklyLayout").innerHTML=empty("暂无设备");$("#weeklyData").hidden=true;return}
  if(chosen==null)chosen=weeks.length-1;
  $("#weeklyPlot").innerHTML=chart(false);
  $("#weeklyShare").innerHTML=chart(true);
  panel.innerHTML=`<div class="periodInfo"><h2 id="weeklyPeriod"></h2><div><strong id="weeklyTotal"></strong> 卡小时</div></div>
   <div class="weeklyLegend"><div><span>型号</span><span>卡小时</span><span>占比</span></div>
   ${models.map(({model,color,total},i)=>total||focus===model?`<button data-series="${i}" aria-pressed="${model===focus}"><span><i style="background:${color}"></i>${esc(model)}</span><b></b><small></small></button>`:"").join("")}</div>`;
  inspect(chosen);
  main.querySelectorAll(".weekSegment").forEach(s=>s.classList.toggle("dim",!!focus&&s.dataset.model!==focus));
  main.querySelectorAll(".weekColumn").forEach(b=>{
   b.onpointerenter=e=>{if(e.pointerType==="mouse")inspect(+b.dataset.week)};
   b.onfocus=b.onclick=()=>inspect(+b.dataset.week);
  });
  panel.querySelectorAll("[data-series]").forEach(b=>b.onclick=()=>{
   const model=models[+b.dataset.series].model;
   select.value=focus===model?"":model;
   select.onchange();
   panel.querySelector(`[data-series="${b.dataset.series}"]`)?.focus({preventScroll:true});
  });
  $("#weeklyData div").innerHTML=table(["型号",...weeks.map(w=>w.week)],models.map(({model})=>
   `<tr><td>${esc(model)}</td>${weeks.map(w=>{const n=w.values.get(model)||0;return `<td>${esc(number(n))}<small>${esc(share(n,w.total))}</small></td>`}).join("")}</tr>`).join(""));
 }
 select.onchange=()=>{focus=select.value;draw()};
 main.querySelectorAll("[data-weeks]").forEach(b=>b.onclick=()=>{count=+b.dataset.weeks;chosen=null;draw()});
 draw();
}

const weeklyLink=`<a href="#weekly" class="weeklyEntry"><svg width="21" height="21" viewBox="0 0 24 24" fill="none" aria-hidden="true">
 <path d="M5 20v-9m7 9V4m7 16V8" stroke="currentColor" stroke-width="4" stroke-linecap="round"/>
 <path d="M3 15h4m3-4h4m3 3h4" stroke="white" stroke-width="1.5"/></svg>型号周热度</a>`;

async function dashboard(version,admin){
 const data=await api(`stats?scope=${admin?"all":"mine"}&days=${days}`);
 if(!isCurrent(version))return;
 const ds=data.devices,sum=k=>ds.reduce((a,d)=>a+Number(d[k]),0);
 main.innerHTML=head(admin?"管理":"我的出租",'<div class="dashboardTools">'+(admin?weeklyLink:"")+btn("发布实例",'id="publish" class="primary"')+"</div>")+`<div class="group">${[7,30,90].map(n=>btn("近 "+n+" 天",`data-days="${n}" aria-pressed="${n===days}"`)).join("")}</div><div class="metrics">${[["出租率",pct(ratio(sum("rented_hours"),sum("available_hours")))],["运行时长",fmt(sum("run_hours"))+" h"],["收益","¥"+money(sum("revenue"))]].map(([l,v])=>`<div><span>${l}</span><strong>${v}</strong></div>`).join("")}</div>${admin?'<section id="modelRank"><div class="sectionHead"><h2>热门型号</h2></div><div id="rankChart"></div></section>':""}<div class="sectionHead"><h2>设备使用情况</h2></div><div id="statsRows"></div>`;
 $("#publish").onclick=publish;
 main.querySelectorAll("[data-days]").forEach(b=>b.onclick=()=>{days=+b.dataset.days;route()});
 const labels={rented:"租用中",ready:"可租用",offline:"离线",unlisted:"已下架",closed:"未开放",archived:"已归档"};
 const state=d=>d.archived?"archived":d.active_rentals?"rented":!d.listed?"unlisted":
  d.hardware&&!d.online?"offline":Date.now()<Date.parse(d.opens)||Date.now()>=Date.parse(d.closes)?"closed":"ready";
 const controls=`<div class="providerFilters">
  <input id="providerSearch" type="search" placeholder="搜索型号或实例编号" aria-label="搜索设备">
  <select id="providerState" aria-label="设备状态"><option value="">全部状态</option>
  ${Object.entries(labels).map(([value,label])=>`<option value="${value}">${label}</option>`).join("")}</select></div>`;
 $("#statsRows").previousElementSibling.insertAdjacentHTML("beforeend",controls);
 function editTerms(d){
  modal("维护实例 #"+d.id,form("保存",`
   <div class="wide"><h3>${gpuSpec(d)}</h3><p class="facts">已开始的租约保留原价。</p></div>
   <label>单价（元/小时）<input name="price" type="number" min="0.01" step="0.01" max="100000" value="${money(d.price)}" required></label>
   <label>开放结束<input name="closes" type="datetime-local" value="${local(Date.parse(d.closes))}" required></label>`));
  submit(async data=>{
   await api("devices/"+d.id+"/terms","PATCH",{price:data.price,closes:iso(data.closes)});
   dialog.close();notify("已更新实例");await route();
  });
 }
 function showDevices(){
  const query=$("#providerSearch").value.trim().toLowerCase(),filter=$("#providerState").value;
  const list=ds.filter(d=>(!filter||filter===state(d))&&[d.model,d.cpu_model,"#"+d.id].join(" ").toLowerCase().includes(query));
  $("#statsRows").innerHTML=list.length?table(["设备","状态","单价 / 小时","出租率","已租时长","收益","操作"],list.map(d=>{
   const n=ratio(d.rented_hours,d.available_hours),key=state(d);
   return `<tr>
    <td><b>${gpuSpec(d)}</b><small>#${d.id} · ${allocation(d)}</small></td>
    <td><span class="providerState ${key}">${labels[key]}</span>${!d.listed&&key==="rented"?"<small>已下架</small>":""}</td>
    <td>¥${money(d.price)}</td><td>${bar(n)}${pct(n)}</td>
    <td>${fmt(d.rented_hours)} h</td><td>¥${money(d.revenue)}</td>
    <td><div class="providerActions">${btn("查看",`data-usage="${d.id}"`)}
     ${d.gpu_count&&!d.archived?btn("维护",`data-terms="${d.id}"`)+btn(d.listed?"下架":"上架",`data-list="${d.id}"`):""}
    </div></td></tr>`;
  }).join("")):empty("没有符合条件的设备");
 }
 $("#providerSearch").oninput=showDevices;
 $("#providerState").onchange=showDevices;
 $("#statsRows").onclick=event=>{
  const b=event.target.closest("button");
  if(!b)return;
  const d=ds.find(d=>d.id===Number(b.dataset.usage||b.dataset.terms||b.dataset.list));
  if(b.dataset.usage)return usage(d);
  if(b.dataset.terms)return editTerms(d);
  const action=d.listed?"下架":"上架";
  modal(action+"设备",form("确认"+action,`<p class="wide">${gpuSpec(d)} · #${d.id}${d.listed&&d.active_rentals?"<br>当前租约继续有效。":""}</p>`));
  submit(async()=>{await api("devices/"+d.id,"PATCH",{listed:!d.listed});dialog.close();await route()});
 };
 showDevices();
 if(admin){
 $("#rankChart").innerHTML=data.ranking.length?`<div class="columnScroll"><div class="columns" role="group" aria-label="热门型号，按 GPU 卡小时排序">${data.ranking.map((r,i)=>`<button data-rank="${i}" title="${esc(r.model)} · ${fmt(r.card_hours)} 卡小时"><span class="columnArea"><b>${fmt(r.card_hours)}</b><i style="height:${100*Number(r.card_hours)/Number(data.ranking[0].card_hours)}%"></i></span><span>${esc(r.model)}</span></button>`).join("")}</div></div><small>GPU 使用量（卡小时）</small>`:empty("所选期间暂无 GPU 运行记录");
 main.querySelectorAll("[data-rank]").forEach(b=>b.onclick=()=>{const r=data.ranking[+b.dataset.rank];modal(r.model,`<p class="facts">${fmt(r.card_hours)} 卡小时 · ${r.orders} 笔订单 · ${r.renters} 位租用者 · ${fmt(r.rented_hours)} 小时<br>出租率　${pct(ratio(r.rented_hours,r.available_hours))}</p>`+ds.filter(d=>d.model===r.model).map(d=>btn("设备 #"+d.id,`data-node="${d.id}"`)).join(" "));detail.querySelectorAll("[data-node]").forEach(x=>x.onclick=()=>usage(ds.find(d=>d.id===+x.dataset.node)))});
 }
}
async function usage(d){
 const rows=await api(`devices/${d.id}/usage?days=${days}`);
 modal(d.model,rows.length?`<label>租约 <select id="lease">${rows.map(r=>`<option value="${r.id}">#${r.id} · ${stamp(r.starts)} · ${status(r)}</option>`).join("")}</select></label><div id="plots"></div>`:empty("所选期间暂无租约"));
 if(!rows.length)return;

 $("#lease").onchange=()=>{
  const r=rows.find(r=>r.id===+$("#lease").value);
  drawSampleHistory(r,r.samples);
 };
 $("#lease").onchange();
}

function drawSampleHistory(r,s){
  if(!s.length){$("#plots").innerHTML=empty("暂无运行采样");return}
  const dateOf=at=>new Date(Date.parse(at)+8*3600000).toISOString().slice(0,10);
  const dates=[...new Set(s.map(p=>dateOf(p.at)))];
  $("#plots").innerHTML=`<div class="sectionHead"><label>采样日期 <select id="sampleDay">${dates.map(d=>`<option>${d}</option>`).join("")}</select></label><small>北京时间 · ${r.hardware?"整机 CPU、GPU 和显存":"模拟采样"}</small></div><div id="dayCharts"></div>`;
  function dayCharts(){
   const day=$("#sampleDay").value,start=Date.parse(day+"T00:00:00+08:00");
   const points=s.filter(p=>dateOf(p.at)===day);
   const ticks=[0,6,12,18,24].map(h=>({x:h/24,label:String(h).padStart(2,"0")+":00"}));
   const time=at=>new Date(at).toLocaleTimeString("zh-CN",{timeZone:"Asia/Shanghai",hour12:false});
   function percent(p,key){
    if(p[key]==null)return null;
    if(key==="gpu"||key==="cpu")return Number(p[key]);
    const total=Number(p[key+"_total"]);
    return total>0?100*Number(p[key])/total:null;
   }
   function plot(key,title,color,samples=points){
    const values=samples.map(p=>({x:(Date.parse(p.at)-start)/86400000,y:percent(p,key),label:time(p.at)}))
     .filter(p=>Number.isFinite(p.y));
    return values.length?`<h3>${title}（%）</h3>`+lineChart([{color,points:values}],ticks,100,"%",title):"";
   }
   function capacity(p,key){
    const rate=percent(p,key);
    return rate===null?"—":`<b>${rate.toFixed(1)}%</b><small>${fmt(p[key])} / ${fmt(p[key+"_total"])} GiB</small>`;
   }
   const ramSource=p=>p.memory_source||(r.hardware?"host":"simulated");
   const ramLabels={instance:"实例内存",host:"整机内存",simulated:"模拟内存"};
   const ramGroups=Object.entries(ramLabels).map(([source,label])=>({
    label,values:points.filter(p=>ramSource(p)===source&&percent(p,"memory")!==null)
   })).filter(group=>group.values.length);
   const ramCharts=ramGroups.map(group=>plot("memory",group.label+"占用率","#b56f39",group.values)).join("");
   const metrics=[["cpu","CPU"],["gpu","GPU"],["memory",ramGroups.length===1?ramGroups[0].label:"内存"],["vram","显存"]]
    .filter(([key])=>points.some(p=>percent(p,key)!==null));
   const rows=points.map(p=>`<tr><td>${time(p.at)}</td>${metrics.map(([key,name])=>{
    const value=key==="memory"||key==="vram"?capacity(p,key):p[key]==null?"—":p[key]+"%";
    const scope=key==="memory"&&ramGroups.length>1&&ramLabels[ramSource(p)];
    return `<td data-metric="${name}">${scope?`<small>${scope}</small>`:""}${value}</td>`;
   }).join("")}</tr>`).join("");
   $("#dayCharts").innerHTML=plot("cpu","CPU 利用率","#466d9c")+plot("gpu","GPU 利用率","#377b59")+
    (ramCharts||(r.hardware?'<p class="ramUnavailable">实例内存未采集</p>':""))+plot("vram","显存占用率","#855d79")+
    `<details><summary>采样明细</summary>${table(["北京时间",...metrics.map(([,name])=>name)],rows)}</details>`;
  }
  $("#sampleDay").onchange=dayCharts;dayCharts();
}

 return {dashboard,weeklyView,drawSampleHistory};
}
