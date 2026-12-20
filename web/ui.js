import {createMarket} from "./market.js";
import {createConsole} from "./console.js";
import {setupProvider} from "./provider.js";

const $=s=>document.querySelector(s);
const main=$("#main"), dialog=$("dialog"), detail=$("#detail");
let user, view, routeVersion=0, timer;
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const money=n=>Number(n).toFixed(2);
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
 if(!res.ok)throw Object.assign(Error(typeof obj.detail==="string"?obj.detail:"请检查填写的数值、账号格式和时间"),{status:res.status});
 return obj;
}
function modal(title,body){$("#dialogTitle").textContent=title;detail.innerHTML=body;$("#error").textContent="";if(!dialog.open)dialog.showModal()}
$("#close").onclick=()=>dialog.close();
function form(button,content){return `<form><div class="fields">${content}</div><div class="actions">${btn(button,'class="primary"')}</div></form>`}
function submit(fn){
 detail.querySelector("form").onsubmit=async e=>{
  e.preventDefault();const f=e.currentTarget,b=f.querySelector("button.primary");b.disabled=true;$("#error").textContent="";
  try{await fn(Object.fromEntries(new FormData(f)))}catch(err){$("#error").textContent=err.message}finally{b.disabled=false}
 };
}
function login(register=false,after=route){
 modal(register?"注册":"登录",form(register?"创建账号":"登录",field("账号","name","text",'maxlength="40" autocomplete="username"')+field("密码","password","password",`minlength="${register?8:1}" maxlength="128" autocomplete="${register?"new":"current"}-password"`))+btn(register?"已有账号，登录":"注册账号",'id="authMode"'));
 $("#authMode").onclick=()=>login(!register,after);
 submit(async d=>{user=await api(register?"register":"login","POST",d);dialog.close();account();await after()});
}
function account(){
 $("#account").textContent=user?`用户：${user.name}`:"登录";$("#adminLink").hidden=!user?.admin;
 $("#account").onclick=()=>user?location.hash="profile":login();
}
function gate(fn){return user?fn():login(false,fn)}
function gpuSpec(d){return d.gpu_count ? esc(d.model)+" × "+d.gpu_count : esc(d.model)}
function allocation(d){return d.cores+" 核 CPU · "+d.memory+" GB 内存"}
function stopField(value=""){
 return `<label class="wide">定时停止（可选）<input type="datetime-local" name="stop_at" value="${value}" min="${local(Date.now()+60000)}"></label>`;
}
async function booking(d,workspace=null){
 if(d.owner===user.id){notify("这是你发布的设备");await refreshMarket();return}
 const {balance}=await api("account?summary=true");
 if(!user||!["market","rentals"].includes(view))return;
 const shortfall=Math.round(Number(d.price)*100)-Math.round(Number(balance)*100);
 modal("租用实例 #"+d.id,form(shortfall>0?"去充值":"确认租用",`
  <div class="wide bookingIntro">
   <h3>${gpuSpec(d)}</h3><p>${esc(d.cpu_model)} · ${allocation(d)}</p>
   <dl><div><dt>首小时预扣</dt><dd>¥${money(d.price)}</dd></div><div><dt>可用余额</dt><dd>¥${money(balance)}</dd></div></dl>
   ${shortfall>0?`<p class="error">还需充值 ¥${money(shortfall/100)} 才能租用。</p>`:
   "<p>每小时自动续费，余额不足时停机。提前停止按实际时长退款。</p>"}
  </div>`+(shortfall>0?"":stopField())));
 submit(async data=>{
  if(shortfall>0)return topup(()=>booking(d));
  const rental=await api("rentals","POST",{device:d.id,stop_at:data.stop_at?iso(data.stop_at):null,
   expected_rate:d.price,saved_at:workspace?.saved_at||null});
  dialog.close();
  if(location.hash==="#rentals")await route();
  else location.hash="rentals";
 });
}
function publish(){
 const now=Date.now();modal("发布实例",form("发布",field("GPU 型号","model","text",'maxlength="80"')+field("GPU 卡数","gpu_count","number",'min="1" max="16" value="1"')+field("CPU 型号","cpu_model","text",'maxlength="80"')+field("CPU 核数","cores","number",'min="1" max="4096"')+field("内存（GB）","memory","number",'min="1" max="65536"')+field("单卡显存（GB）","vram","number",'min="1" max="4096"')+field("单价（元/小时）","price","number",'min="0.01" step="0.01" max="100000"')+dateField("开放开始","opens",local(now))+dateField("开放结束","closes",local(now+30*86400000))));
 submit(async d=>{await api("devices","POST",{...d,opens:iso(d.opens),closes:iso(d.closes)});dialog.close();notify("设备已发布");location.hash="provider";await route()});
}
function status(r){
 if(r.state==="done")return "已结算";
 if(r.state==="cancelled")return "已取消";
 if(r.ends&&Date.now()>=Date.parse(r.ends))return "已到期";
 if(Date.now()<Date.parse(r.starts))return "待开始";
 return r.lab_open?"运行中":"可运行";
}
function lineChart(series,xTicks,maxY,unit,title){
 const W=600,H=205,left=52,right=28,top=20,bottom=37;
 const x=v=>left+v*(W-left-right),y=v=>H-bottom-v/maxY*(H-bottom-top);
 const grid=[0,.25,.5,.75,1].map(t=>`<line x1="${left}" x2="${W-right}" y1="${y(t*maxY)}" y2="${y(t*maxY)}" stroke="#dde3df"/><text x="${left-8}" y="${y(t*maxY)+4}" text-anchor="end">${fmt(t*maxY)}</text>`).join("");
 const ticks=xTicks.map(t=>`<text x="${x(t.x)}" y="${H-12}" text-anchor="middle">${esc(t.label)}</text>`).join("");
 const curves=series.map(s=>`<polyline points="${s.points.map(p=>`${x(p.x)},${y(p.y)}`).join(" ")}" fill="none" stroke="${s.color}" stroke-width="2"/>`+s.points.map(p=>`<circle cx="${x(p.x)}" cy="${y(p.y)}" r="2.7" fill="${s.color}"><title>${esc(p.label)} · ${fmt(p.y)} ${unit}</title></circle>`).join("")).join("");
 return `<svg class="axisChart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(title)}（${unit}）">${grid}<path d="M${left} ${top} V${H-bottom} H${W-right}" fill="none" stroke="#718078"/>${ticks}${curves}</svg>`;
}
const common={$,main,detail,dialog,api,modal,form,submit,notify,btn,head,empty,table,esc,fmt,money,stamp,
 gpuSpec,allocation,status,stopField,local,iso,lineChart,route,publish,gate,booking,
 getUser:()=>user,isCurrent:version=>version===routeVersion};
const {market,refreshMarket}=createMarket(common);
const {dashboard,weeklyView,drawSampleHistory}=setupProvider({...common,ratio,bar,pct});
const {rentals,profile,topup}=createConsole({...common,drawSampleHistory,logout:async()=>{
 await api("logout","POST");user=null;account();location.hash="market";
}});

async function route(){
 const version=++routeVersion;view=location.hash.slice(1)||"market";
 if(!["market","rentals","provider","admin","weekly","profile"].includes(view))view="market";
 document.querySelectorAll("nav a").forEach(a=>{if(a.hash==="#"+(view==="weekly"?"admin":view))a.setAttribute("aria-current","page");else a.removeAttribute("aria-current")});
 try{
 if(!user&&view!=="market"){main.innerHTML=head(view==="rentals"?"我的租用":view==="profile"?"个人中心":view==="admin"?"管理":"我的出租")+btn("登录",'id="enter" class="primary"');$("#enter").onclick=()=>login();return}
 if(["admin","weekly"].includes(view)&&!user.admin){location.hash="market";return}
 if(view==="market")await market();else if(view==="rentals")await rentals(version);else if(view==="profile")await profile(version);else if(view==="weekly")await weeklyView(version);else await dashboard(version,view==="admin");
 }catch(err){if(version===routeVersion)main.textContent=err.message}
}
window.addEventListener("unhandledrejection",e=>{if(dialog.open)$("#error").textContent=e.reason.message;else notify(e.reason.message)});
window.addEventListener("hashchange",route);
function updateVisibleMarket(){if(!document.hidden&&!dialog.open&&$("#marketRows"))refreshMarket()}
window.addEventListener("focus",updateVisibleMarket);
function refreshInstances(){
 if(user&&view==="rentals"&&!document.hidden&&!dialog.open&&!main.querySelector("button:disabled"))route();
}
window.addEventListener("focus",refreshInstances);
setInterval(()=>{updateVisibleMarket();refreshInstances()},30000);
async function start(){user=await api("me");account();await route()}
start();
