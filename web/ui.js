const $=s=>document.querySelector(s);
const main=$("#main"), dialog=$("dialog"), detail=$("#detail");
let user, view, days=7, kind="", marketVersion=0, routeVersion=0, timer;
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fmt=n=>Number(n).toLocaleString("zh-CN",{maximumFractionDigits:2});
const stamp=s=>new Date(s).toLocaleString("zh-CN",{month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false});
const local=t=>new Date(t-new Date(t).getTimezoneOffset()*60000).toISOString().slice(0,16);
const iso=t=>new Date(t).toISOString();
const dateField=(label,name,value="")=>`<label>${label}<input type="datetime-local" name="${name}" value="${value}" required></label>`;
const field=(label,name,type,attr="")=>`<label>${label}<input name="${name}" type="${type}" ${attr} required></label>`;
const btn=(s,attr="")=>`<button ${attr}>${s}</button>`;
const empty=s=>`<p class="empty">${s}</p>`;
const head=(name,action="")=>`<div class="title"><h1>${name}</h1>${action}</div>`;
const table=(headers,rows,cls="")=>`<div class="tableWrap"><table class="${cls}"><thead><tr>${headers.map(h=>`<th scope="col">${h}</th>`).join("")}</tr></thead><tbody>${rows}</tbody></table></div>`;
const ratio=(part,total)=>Number(total)>0?100*Number(part)/Number(total):null;
const bar=n=>`<span class="barTrack" aria-hidden="true"><i style="width:${Math.min(100,Math.max(0,n||0))}%"></i></span>`;
const pct=n=>n===null?"未开放":fmt(n)+"%";
function notify(s){$("#notice").textContent=s;clearTimeout(timer);timer=setTimeout(()=>$("#notice").textContent="",3600)}
async function api(path,method="GET",data){
 const res=await fetch("/api/"+path,{method,headers:data?{"Content-Type":"application/json"}:{},body:data?JSON.stringify(data):undefined});
 const obj=await res.json();
 if(!res.ok)throw Error(typeof obj.detail==="string"?obj.detail:"请检查填写的数值、账号格式和时间");
 return obj;
}
function modal(title,body){$("#dialogTitle").textContent=title;detail.innerHTML=body;$("#error").textContent="";if(!dialog.open)dialog.showModal()}
$("#close").onclick=()=>dialog.close();
function form(button,content){return `<form><div class="fields">${content}</div><div class="actions">${btn(button,'class="primary"')}</div></form>`}
function submit(fn){
 detail.querySelector("form").onsubmit=async e=>{
  e.preventDefault();const f=e.currentTarget,b=f.querySelector("button");b.disabled=true;$("#error").textContent="";
  try{await fn(Object.fromEntries(new FormData(f)))}catch(err){$("#error").textContent=err.message}finally{b.disabled=false}
 };
}
function login(register=false,after=route){
 modal(register?"注册":"登录",form(register?"创建账号":"登录",field("账号","name","text",'maxlength="40" autocomplete="username"')+field("密码","password","password",`minlength="8" maxlength="128" autocomplete="${register?"new":"current"}-password"`))+btn(register?"已有账号，登录":"注册账号",'id="authMode"'));
 $("#authMode").onclick=()=>login(!register,after);
 submit(async d=>{user=await api(register?"register":"login","POST",d);dialog.close();account();await after()});
}
function account(){
 $("#account").textContent=user?user.name:"登录";$("#adminLink").hidden=!user?.admin;
 $("#account").onclick=()=>{if(!user)return login();modal(user.name,btn("退出登录",'id="signout"'));$("#signout").onclick=async()=>{await api("logout","POST");user=null;dialog.close();account();location.hash="market";await route()}};
}
function gate(fn){return user?fn():login(false,fn)}
let devices=[];
function market(){
 main.innerHTML=head("算力市场",btn("发布设备",'id="publish"'))+`<div class="filters"><div class="group" aria-label="设备类型">${["","GPU","CPU"].map(k=>btn(k||"全部",`data-kind="${k}" aria-pressed="${k===kind}"`)).join("")}</div><input type="search" id="search" aria-label="搜索型号" placeholder="搜索型号"><span class="count" id="count"></span></div>
 <details class="advanced"><summary>筛选条件</summary><div class="fields"><label>最低显存（GB）<input type="number" min="0" id="minRam"></label><label>最高单价（积分/时）<input type="number" min="0" id="maxPrice"></label><label>开始时间<input type="datetime-local" id="from"></label><label>结束时间<input type="datetime-local" id="to"></label></div></details><section id="marketRows"></section>`;
 $("#publish").onclick=()=>gate(publish);
 main.querySelectorAll("[data-kind]").forEach(b=>b.onclick=()=>{kind=b.dataset.kind;main.querySelectorAll("[data-kind]").forEach(x=>x.setAttribute("aria-pressed",x===b));refreshMarket()});
 main.querySelectorAll("input").forEach(el=>el.oninput=refreshMarket);
 return refreshMarket();
}
async function refreshMarket(){
 const version=++marketVersion,params=new URLSearchParams({q:$("#search").value});
 if(kind)params.set("kind",kind);
 for(const [id,key] of [["minRam","vram"],["maxPrice","max_price"],["from","starts"],["to","ends"]]){
  const v=$("#"+id).value;if(v)params.set(key,id==="from"||id==="to"?iso(v):v);
 }
 const section=$("#marketRows");
 try{
 const rows=await api("devices?"+params);if(version!==marketVersion||!section.isConnected)return;
 devices=rows;$("#count").textContent=rows.length+" 台设备";
 section.innerHTML=rows.length?table(["设备","配置","单价（积分/时）",""],rows.map(d=>`<tr><td><div class="hardware"><span class="chip ${d.kind.toLowerCase()}" aria-hidden="true"><span class="die"></span></span><div><strong>${esc(d.model)}</strong>${d.stable?'<span class="stable">稳定</span>':""}<small>${d.kind} · #${d.id}</small></div></div></td><td>${d.vram?d.vram+" GB 显存 · ":""}${d.cores} 核<br><small>${d.memory} GB 内存</small></td><td class="price">${fmt(d.price)}</td><td>${btn("预约",`data-book="${d.id}" ${d.owner===user?.id?'disabled title="自己的设备"':""}`)}</td></tr>`).join(""),"marketTable"):empty("没有符合条件的设备");
 section.querySelectorAll("[data-book]").forEach(b=>b.onclick=()=>gate(()=>booking(devices.find(d=>d.id===Number(b.dataset.book)))));
 }catch(e){if(version===marketVersion&&section.isConnected){section.textContent=e.message;$("#count").textContent=""}}
}
async function booking(d){
 const busy=await api(`devices/${d.id}/schedule`);
 const start=Math.max(Date.now(),new Date(d.opens).getTime());
 const a=$("#from")?.value||local(start),b=$("#to")?.value||local(Math.min(start+3600000,new Date(d.closes).getTime()));
 modal(d.model,`<p class="facts">开放 ${stamp(d.opens)} 至 ${stamp(d.closes)}<br>${fmt(d.price)} 积分/时</p>${busy.length?`<details><summary>已预约时段（${busy.length}）</summary><ul class="rows">${busy.map(x=>`<li>${stamp(x.starts)} 至 ${stamp(x.ends)}</li>`).join("")}</ul></details>`:""}${form("确认预约",dateField("开始","starts",a)+dateField("结束","ends",b)+'<output class="wide" id="quote"></output>')}`);
 const quote=()=>{$("#quote").textContent="预计费用　"+fmt(Math.max(0,(new Date(detail.querySelector("[name=ends]").value)-new Date(detail.querySelector("[name=starts]").value))/3600000*Number(d.price))||0)+" 积分"};detail.querySelector("form").oninput=quote;quote();
 submit(async data=>{await api("rentals","POST",{device:d.id,starts:iso(data.starts),ends:iso(data.ends)});dialog.close();notify("预约成功");location.hash="rentals"});
}
function publish(){
 const now=Date.now();modal("发布设备",form("发布",`<label>类型<select name="kind"><option>GPU</option><option>CPU</option></select></label>`+field("型号","model","text",'maxlength="80"')+field("CPU 核数","cores","number",'min="1" max="4096"')+field("内存（GB）","memory","number",'min="1" max="65536"')+field("显存（GB）","vram","number",'min="1" max="4096"')+field("单价（积分/时）","price","number",'min="0.01" step="0.01" max="100000"')+dateField("开放开始","opens",local(now))+dateField("开放结束","closes",local(now+30*86400000))));
 const type=detail.querySelector("[name=kind]"),ram=detail.querySelector("[name=vram]");
 type.onchange=()=>{ram.readOnly=type.value==="CPU";ram.min=ram.readOnly?"0":"1";ram.value=ram.readOnly?"0":""};
 submit(async d=>{await api("devices","POST",{...d,opens:iso(d.opens),closes:iso(d.closes)});dialog.close();notify("设备已发布");location.hash="provider";await route()});
}
function status(r){if(r.state==="done")return "已结算";if(r.state==="cancelled")return "已取消";const now=Date.now();return now>=Date.parse(r.ends)?"已到期":now<Date.parse(r.starts)?"待开始":"可运行"}
async function rentals(version){
 const rows=await api("rentals");if(version!==routeVersion)return;
 main.innerHTML=head("我的租用")+(rows.length?table(["设备","预约时段","状态","费用（积分）","操作"],rows.map(r=>{
 const state=status(r);return `<tr><td><b>${esc(r.model)}</b><small style="display:block">#${r.id}</small></td><td>${stamp(r.starts)}<br>${stamp(r.ends)}</td><td>${state}</td><td>${r.amount===null?"—":fmt(r.amount)}</td><td>${state==="可运行"?btn("运行任务",`data-run="${r.id}"`):""}${["待开始","可运行"].includes(state)?btn("取消",`data-cancel="${r.id}"`):""}${state==="已结算"?btn("账单",`data-bill="${r.id}"`):""}</td></tr>`}).join("")):empty("暂无租约"));
 main.querySelectorAll("[data-cancel]").forEach(b=>b.onclick=()=>{modal("取消预约",form("确认取消",`<p class="wide">租约 #${b.dataset.cancel}</p>`));submit(async()=>{await api(`rentals/${b.dataset.cancel}/cancel`,"POST");dialog.close();await route()})});
 main.querySelectorAll("[data-run]").forEach(b=>b.onclick=async()=>{b.disabled=true;b.textContent="运行中…";try{await api(`rentals/${b.dataset.run}/run`,"POST");notify("任务完成，账单已生成")}finally{await route()}});
 main.querySelectorAll("[data-bill]").forEach(b=>b.onclick=()=>{const r=rows.find(r=>r.id===+b.dataset.bill);modal("租约账单",`<h3>${esc(r.model)} · #${r.id}</h3><p class="facts">${stamp(r.starts)} 至 ${stamp(r.ends)}<br>预约单价　${fmt(r.rate)} 积分/时<br>任务运行　${fmt(r.seconds)} 秒<br>计算结果　${r.result}<br><b>合计　${fmt(r.amount)} 积分</b></p>`)});
}
async function dashboard(version){
 const admin=view==="admin",data=await api(`stats?scope=${admin?"all":"mine"}&days=${days}`);
 if(version!==routeVersion)return;
 const ds=data.devices,sum=k=>ds.reduce((a,d)=>a+Number(d[k]),0);
 main.innerHTML=head(admin?"管理":"我的出租",btn("发布设备",'id="publish"'))+`<div class="group">${[7,30].map(n=>btn("近 "+n+" 天",`data-days="${n}" aria-pressed="${n===days}"`)).join("")}</div><div class="metrics">${[["出租率",pct(ratio(sum("rented_hours"),sum("available_hours")))],["运行时长",fmt(sum("run_hours"))+" h"],["收益",fmt(sum("revenue"))+" 积分"]].map(([l,v])=>`<div><span>${l}</span><strong>${v}</strong></div>`).join("")}</div><div class="sectionHead"><h2>设备使用情况</h2></div><div id="statsRows"></div>`;
 $("#publish").onclick=publish;
 main.querySelectorAll("[data-days]").forEach(b=>b.onclick=()=>{days=+b.dataset.days;route()});
 function showDevices(list){
 $("#statsRows").innerHTML=list.length?table(["设备","出租率","已租时长","收益（积分）","操作"],list.map(d=>{const n=ratio(d.rented_hours,d.available_hours);return `<tr><td><b>${esc(d.model)}</b><br><small>#${d.id} · ${d.listed?"已上架":"已下架"}</small></td><td>${bar(n)}${pct(n)}</td><td>${fmt(d.rented_hours)} h</td><td>${fmt(d.revenue)}</td><td>${btn("查看",`data-usage="${d.id}"`)} ${btn(d.listed?"下架":"上架",`data-list="${d.id}"`)}</td></tr>`}).join("")):empty("暂无设备");
 main.querySelectorAll("[data-usage]").forEach(b=>b.onclick=()=>usage(ds.find(d=>d.id===+b.dataset.usage)));
 main.querySelectorAll("[data-list]").forEach(b=>b.onclick=()=>{const d=ds.find(d=>d.id===+b.dataset.list),action=d.listed?"下架":"上架";modal(action+"设备",form("确认"+action,`<p class="wide">${esc(d.model)} · #${d.id}</p>`));submit(async()=>{await api("devices/"+d.id,"PATCH",{listed:!d.listed});dialog.close();await route()})});
 }
 showDevices(ds);
 if(admin&&data.ranking.length){
 main.insertAdjacentHTML("beforeend",`<div class="sectionHead"><h2>热门型号</h2></div><div class="rank">${data.ranking.map((r,i)=>btn(`<span>${esc(r.model)}</span>${bar(ratio(r.orders,data.ranking[0].orders))}<span>${r.orders} 单</span>`,`data-rank="${i}"`)).join("")}</div>`);
 main.querySelectorAll("[data-rank]").forEach(b=>b.onclick=()=>{const r=data.ranking[+b.dataset.rank];modal(r.model,`<p class="facts">${r.orders} 笔订单 · ${r.renters} 位租用者 · ${fmt(r.rented_hours)} 小时<br>出租率　${pct(ratio(r.rented_hours,r.available_hours))}</p>`+ds.filter(d=>d.model===r.model).map(d=>btn("设备 #"+d.id,`data-node="${d.id}"`)).join(" "));detail.querySelectorAll("[data-node]").forEach(x=>x.onclick=()=>usage(ds.find(d=>d.id===+x.dataset.node)))});
 }
}
async function usage(d){
 const rows=await api(`devices/${d.id}/usage?days=${days}`);
 modal(d.model,rows.length?`<label>租约 <select id="lease">${rows.map(r=>`<option value="${r.id}">#${r.id} · ${stamp(r.starts)} · ${status(r)}</option>`).join("")}</select></label><div id="plots"></div>`:empty("所选期间暂无租约"));
 if(!rows.length)return;
 function draw(){
 const r=rows.find(r=>r.id===+$("#lease").value),s=r.samples;
 if(!s.length){$("#plots").innerHTML=empty("暂无运行采样");return}
 function plot(key,title,max,color,unit){
 if(s[0][key]===null)return "";
 const pts=s.map((p,i)=>`${100*i/(s.length-1)},${100-100*p[key]/max}`).join(" ");
 return `<h3>${title}</h3><div class="legend"><span>0–${max} ${unit}</span><span>峰值 ${fmt(Math.max(...s.map(p=>p[key])))} ${unit}</span></div><svg class="chart" role="img" aria-label="${title}趋势" viewBox="0 0 100 100" preserveAspectRatio="none"><polyline points="${pts}" fill="none" stroke="${color}" stroke-width="2" vector-effect="non-scaling-stroke"/></svg>`;
 }
 $("#plots").innerHTML=`<p class="facts">模拟采样 · ${stamp(s[0].at)} · ${s.length} 个采样点</p>`+plot("cpu","CPU 利用率",100,"#466d9c","%")+plot("gpu","GPU 利用率",100,"#377b59","%")+plot("vram","显存占用",d.vram,"#855d79","GB")+`<details><summary>采样明细</summary>${table(["时间","CPU","GPU","显存"],s.map(p=>`<tr><td>${new Date(p.at).toLocaleTimeString()}</td><td>${p.cpu}%</td><td>${p.gpu===null?"—":p.gpu+"%"}</td><td>${p.vram===null?"—":p.vram+" GB"}</td></tr>`).join(""))}</details>`;
 }
 $("#lease").onchange=draw;draw();
}
async function route(){
 const version=++routeVersion;view=location.hash.slice(1)||"market";
 if(!["market","rentals","provider","admin"].includes(view))view="market";
 document.querySelectorAll("nav a").forEach(a=>{if(a.hash==="#"+view)a.setAttribute("aria-current","page");else a.removeAttribute("aria-current")});
 try{
 if(!user&&view!=="market"){main.innerHTML=head(view==="rentals"?"我的租用":view==="admin"?"管理":"我的出租")+btn("登录",'id="enter" class="primary"');$("#enter").onclick=()=>login();return}
 if(view==="admin"&&!user.admin){location.hash="market";return}
 if(view==="market")await market();else if(view==="rentals")await rentals(version);else await dashboard(version);
 }catch(err){if(version===routeVersion)main.textContent=err.message}
}
window.addEventListener("unhandledrejection",e=>{if(dialog.open)$("#error").textContent=e.reason.message;else notify(e.reason.message)});
window.addEventListener("hashchange",route);
async function start(){user=await api("me");account();await route()}
start();
