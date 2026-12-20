export function createConsole({
 $, main, detail, dialog, api, modal, form, submit, notify, btn, head, empty, table, esc, money, stamp,
 gpuSpec, status, stopField, local, iso, route, getUser, isCurrent, logout, drawSampleHistory, booking
}) {
 const categories = {
  topup:"充值", charge:"租用预扣", refund:"租用退款", income:"出租收入",
  expense:"历史消费", opening:"初始余额", adjustment:"历史余额补正"
 };
 const stopReasons = {manual:"手动停止",scheduled:"定时停止",insufficient_balance:"余额不足自动停机"};
 const price = amount => "¥" + money(amount);
 const cents = amount => Math.round(Number(amount)*100);
 const formatTime = value => new Date(value).toLocaleString("zh-CN",{hour12:false});
 const duration = ms => {
  const seconds = Math.floor(Math.max(0,ms)/1000);
  return [Math.floor(seconds/3600),Math.floor(seconds/60)%60,seconds%60].map(n=>String(n).padStart(2,"0")).join(":");
 };
 const plus = `<svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>`;
 const external = `<svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M7 17 17 7M7 7h10v10"/></svg>`;
 const rechargeButton = btn("充值",'class="primary" id="topup"');
 const group = entries => `<dl class="consoleFacts">${entries.map(([name,value])=>`<div><dt>${name}</dt><dd>${value}</dd></div>`).join("")}</dl>`;
 const isRenewing = r => r.funded_until && (!r.stop_at || Date.parse(r.stop_at)>Date.parse(r.funded_until));

 function topup(after=route) {
  modal("模拟充值",form("确认充值",
   `<label class="wide">充值金额（元）<input name="amount" type="number" min="0.01" max="999999999999.99" step="0.01" inputmode="decimal" placeholder="0.00" required></label>
    <p class="wide consoleNote">仅增加演示账户余额，不会产生真实扣款。</p>`));
  const input = detail.querySelector("input");
  input.parentElement.insertAdjacentHTML("afterend",`<div class="wide topupPresets">${[10,50,100,200].map(n=>btn("¥"+n,`type="button" data-preset="${n}"`)).join("")}</div>`);
  detail.querySelectorAll("[data-preset]").forEach(b => b.onclick=()=>{input.value=b.dataset.preset;input.focus()});
  input.focus();
  const submitButton = detail.querySelector(".primary");
  let pending=false, lastAmount, requestId;
  submit(async data=>{
   if(pending)return;
   const amount=Number(data.amount);
   if(lastAmount!==amount)requestId=crypto.randomUUID?.();
   lastAmount=amount;
   pending=submitButton.disabled=true;
   try {
    const result=await api("account/topups","POST",{amount,request_id:requestId});
    if(!submitButton.isConnected)return;
    const confirm=submitButton.closest("form");
    await (typeof after==="function"?after:route)();
    if(confirm.isConnected)dialog.close();
    notify(`已充值 ${price(amount)}，余额 ${price(result.balance)}`);
   } finally {
    pending=submitButton.disabled=false;
   }
  });
 }

 function leaseCard(r) {
  const renewing=isRenewing(r);
  const nextTime=renewing?r.funded_until:r.stop_at||r.ends;
  const started=Date.parse(r.starts);
  const fields=[
   ["已租时长",`<span data-started="${started}">${duration(Date.now()-started)}</span>`],
   ["每小时",price(r.rate)],
   ["累计预扣",price(r.prepaid || 0)],
   [renewing?"下次续费":"定时停止",nextTime?stamp(nextTime):"—"]
  ];
  const actions=[
   r.hardware?btn(r.lab_open?"进入工作区":r.workspace?"恢复工作区":"启动 JupyterLab",`class="primary" data-lab="${r.id}"`):"",
   btn(r.hardware?"GPU 测试":"模拟测试",`data-run="${r.id}"`),
   btn("使用率",`data-samples="${r.id}"`),
   btn(r.stop_at?"修改定时":"定时停止",`data-time="${r.id}"`),
   btn("停止租用",`class="stopLease" data-stop="${r.id}"`)
  ].join("");
  return `<article class="consoleLease">
   <div class="leaseHeading"><h2>${gpuSpec(r)}</h2><span>${r.lab_open?"工作区运行中":"租用中"}</span></div>
   <div class="leaseSpecs">实例 #${r.device} · ${r.hardware?"本机 GPU":"模拟实例"} · 单卡 ${r.vram} GiB<br>${esc(r.cpu_model)} · ${r.cores} 核 CPU · ${r.memory} GiB 内存</div>
   ${group(fields)}
   <div data-monitor="${r.id}">${compactMonitor(r)}</div>
   ${r.stop_at && renewing ? `<p class="consoleNote">${stamp(r.stop_at)} 定时停止</p>`:""}
   <div class="consoleActions">${actions}</div>
  </article>`;
 }

 function diskUsage(workspace) {
  if(workspace?.used_bytes==null)return "—";
  const bytes=Number(workspace.used_bytes);
  const unit=bytes>=2**30?3:bytes>=2**20?2:bytes>=1024?1:0;
  const size=sampleAmount(bytes/1024**unit)+" "+["B","KiB","MiB","GiB"][unit];
  return workspace.limit_bytes?size+" / "+sampleAmount(workspace.limit_bytes/2**30)+" GiB":size;
 }

 function savedWorkspaces(items) {
  if(!items.length)return "";
  return `<section class="savedWorkspaces" aria-labelledby="savedTitle">
   <h2 id="savedTitle">已保存的工作区</h2>
   ${items.map(w=>`<article>
    <div><h3>${esc(w.model)}</h3><small>实例 #${w.device} · ${stamp(w.saved_at)} 已保存</small></div>
    <div><small>磁盘已用</small><b>${diskUsage(w)}</b></div>
    <div><small>自动释放</small><b>${stamp(w.expires_at)}</b></div>
    <div class="savedActions">
     ${btn("再次租用",`data-resume="${w.device}"`)}
     ${btn("释放实例",`data-release="${w.device}"`)}
    </div>
   </article>`).join("")}
  </section>`;
 }

 function confirmRelease(workspace) {
  const {device,model,saved_at}=workspace;
  modal(`释放实例 #${device}？`,`<form class="releaseWorkspace">
   <h3>${esc(model)}</h3>
   <p>将永久删除此实例上保存的代码、环境和文件，无法恢复。租用记录和账单会保留。</p>
   <div class="actions">
    <button type="button" id="cancelRelease" autofocus>取消</button>
    <button type="submit" class="primary">确认释放</button>
   </div></form>`);
  $("#cancelRelease").onclick=()=>dialog.close();
  submit(async()=>{
   await api(`rentals/workspaces/${device}?saved_at=${encodeURIComponent(saved_at)}`,"DELETE");
   dialog.close();
   notify(`实例 #${device} 的工作区已释放`);
   await route();
  });
 }

 async function rentals(version) {
  const [rows,wallet,saved] = await Promise.all([
   api("rentals?current=true"),api("account?summary=true"),api("rentals/workspaces").catch(()=>null)
  ]);
  if(!isCurrent(version))return;
  const upcoming=rows.filter(isRenewing);
  const needed=upcoming.reduce((total,r)=>total+cents(r.rate),0);
  const shortfall=needed-cents(wallet.balance);
  const activeRate=rows.reduce((total,r)=>total+cents(r.rate),0);
  const warning=shortfall>0
   ? `<p class="fundingWarning" role="status">下一轮续费还差 ${price(shortfall/100)}。余额不足的实例将在已付时段结束时自动停机。</p>`:"";
  main.innerHTML=head("我的租用",`<a href="#market" class="primary primaryLink">${plus}租用算力</a>`)+`
   <section class="leaseOverview">
    <div><span>账户余额</span><b>${price(wallet.balance)}</b>${rechargeButton}</div>
    ${rows.length?`<div><span>${rows.length} 台实例</span><b>${price(activeRate/100)} / 小时</b></div>`:""}
    <a href="#profile">租用明细</a>
   </section>${warning}`+
   (rows.length?`<div class="consoleLeaseGrid">${rows.map(leaseCard).join("")}</div>`:empty("当前没有正在租用的算力"))+
   (saved?savedWorkspaces(saved):empty("暂时无法读取已保存的工作区"));
  main.querySelectorAll("[data-release]").forEach(b=>b.onclick=()=>{
   confirmRelease(saved.find(w=>w.device===Number(b.dataset.release)));
  });
  main.querySelectorAll("[data-resume]").forEach(b=>b.onclick=async()=>{
   b.disabled=true;
   try {
    const id=Number(b.dataset.resume);
    const [devices,workspaces]=await Promise.all([api("devices"),api("rentals/workspaces")]);
    if(!isCurrent(version))return;
    if(!workspaces.some(w=>w.device===id)){
     notify("工作区状态已更改");
     await route();
     return;
    }
    const device=devices.find(d=>d.id===id&&d.hardware);
    if(!device?.available){notify("原实例暂不可租用");return}
    const workspace=workspaces.find(w=>w.device===id);
    await booking(device,workspace);
   } finally {
    b.disabled=false;
   }
  });
  $("#topup").onclick=()=>topup();
  bindRentalActions(rows);
  const clocks=main.querySelectorAll("[data-started]");
  if(clocks.length){
   watchCards(rows,version);
   const timer=setInterval(()=>{
    if(!clocks[0].isConnected){clearInterval(timer);return}
    if(!document.hidden)clocks.forEach(clock=>clock.textContent=duration(Date.now()-Number(clock.dataset.started)));
   },1000);
  }
 }

 function ledgerTable(items) {
  const row=t=>{
   const positive=Number(t.amount)>0;
   const signed=(positive?"+":Number(t.amount)<0?"−":"")+price(Math.abs(t.amount));
   const label=categories[t.category]||t.category;
   return `<tr>
    <td><b>${esc(label)}</b><small>${formatTime(t.created)}</small></td>
    <td data-entry-rental="${t.rental||""}">${t.rental?`${esc(t.model)} · 实例 #${t.device}<small>租约 #${t.rental}${t.category==="charge"?" · "+esc(t.description):""}</small>`:esc(t.description)}</td>
    <td class="${positive?"credit":""}">${signed}</td>
    <td>${t.balance_after==null?"—":price(t.balance_after)}</td>
   </tr>`;
  };
  return items.length?table(["类型与时间","说明","变动金额","账户余额"],items.map(row).join(""),"ledgerTable"):empty("暂无符合条件的资金记录");
 }

 function rentalTable(rows) {
  const row=r=>{
   const message=stopReasons[r.stop_reason];
   let action="";
   if(r.amount!=null)action=btn("账单",`data-bill="${r.id}"`);
   else if(status(r)==="待开始")action=btn("取消预约",`data-cancel="${r.id}"`);
   else if(r.state==="reserved")action='<a href="#rentals">管理实例</a>';
   if(r.has_history)action=btn("使用率",`data-history="${r.id}"`)+action;
   return `<tr>
    <td><b>${gpuSpec(r)}</b><small>实例 #${r.device} · 租约 #${r.id}</small></td>
    <td>${formatTime(r.starts)}<small>${r.ends?formatTime(r.ends):r.state==="reserved"?"租用中":"—"}</small></td>
    <td>${r.state==="reserved"&&!r.ends?"租用中":esc(status(r))}${message?`<small>${message}</small>`:""}</td>
    <td>${r.amount==null?"—":price(r.amount)}</td>
    <td>${action}</td>
   </tr>`;
  };
  return rows.length?table(["实例","租用时段","状态","结算金额","操作"],rows.map(row).join(""),"rentalHistoryTable"):empty("暂无租用记录");
 }

 function showBill(row) {
  const costs=[
   ["开始时间",formatTime(row.starts)],["结束时间",formatTime(row.ends)],
   ["租用时长",duration(Date.parse(row.ends)-Date.parse(row.starts))],
   ["租用单价",money(row.rate)+" 元/小时"]
  ];
  if(stopReasons[row.stop_reason])costs.push(["停止原因",stopReasons[row.stop_reason]]);
  if(row.seconds!=null)costs.push(["任务运行",Number(row.seconds).toLocaleString("zh-CN")+" 秒"]);
  if(row.result!=null)costs.push(["计算结果",esc(row.result)]);
  if(Number(row.prepaid)>0){
   costs.push(["累计预扣",price(row.prepaid)]);
   costs.push(["未用时长退款",price(Math.max(0,cents(row.prepaid)-cents(row.amount))/100)]);
  }
  costs.push(["合计",`<b>${money(row.amount)} 元</b>`]);
  modal("租约账单",`<h3>${gpuSpec(row)} · #${row.id}</h3>${group(costs)}`);
 }

 async function profile(version) {
  const [wallet,rows]=await Promise.all([api("account"),api("rentals")]);
  if(!isCurrent(version))return;
  const transactions=wallet.transactions||[];
  const bills=new Map(rows.filter(r=>r.amount!=null).map(r=>[r.id,r]));
  const totals=[["累计充值",wallet.topups],["租用支出",wallet.spending],["出租收入",wallet.income]];
  const options=Object.entries(categories).map(([key,label])=>`<option value="${key}">${label}</option>`).join("");
  main.innerHTML=head("个人中心",btn("退出登录",'id="signout"'))+`
   <section class="walletOverview" aria-label="账户资金">
    <div class="walletBalance"><div><span>账户余额</span><strong>${price(wallet.balance)}</strong></div>${rechargeButton}</div>
    ${totals.map(([name,value])=>`<div><span>${name}</span><strong>${price(value||0)}</strong></div>`).join("")}
   </section>
   ${Number(wallet.prepaid)>0?`<a class="walletActive" href="#rentals">租用中已预扣 ${price(wallet.prepaid)}，停止时按实际时长结算</a>`:""}
   <section class="consoleSection">
    <div class="sectionHead">
     <h2>资金流水</h2>
     <div class="ledgerFilters">
      <select id="transactionType" aria-label="流水类型"><option value="">全部类型</option><option value="consumption">全部租用消费</option>${options}</select>
      <select id="transactionPeriod" aria-label="流水时间"><option value="">全部时间</option><option value="7">近 7 天</option><option value="30">近 30 天</option><option value="90">近 90 天</option></select>
      ${btn("导出 CSV",'id="exportLedger"')}
     </div>
    </div>
    <div id="transactions"></div>
    <div class="ledgerPages">
     <span id="ledgerCount" role="status"></span>
     ${btn("上一页",'id="ledgerPrev"')}${btn("下一页",'id="ledgerNext"')}
    </div>
   </section>
   <section class="consoleSection">
    <div class="sectionHead">
     <h2>租用明细</h2>
     <div class="ledgerFilters">
      <select id="rentalStatus" aria-label="租用状态">
       <option value="">全部状态</option><option value="reserved">租用中</option><option value="done">已结算</option>
       <option value="insufficient_balance">余额不足停机</option><option value="manual">手动停止</option>
       <option value="scheduled">定时停止</option><option value="cancelled">已取消</option>
      </select>
      <input type="search" placeholder="搜索型号、实例或租约" aria-label="搜索租用明细" id="rentalQuery">
     </div>
    </div>
    <div id="rentalHistory">${rentalTable(rows)}</div>
   </section>`;
  $("#signout").onclick=logout;
  $("#topup").onclick=()=>topup();
  $("#rentalQuery").oninput=$("#rentalStatus").onchange=()=>{
   const search=$("#rentalQuery").value.trim().toLowerCase();
   const state=$("#rentalStatus").value;
   const matches=rows.filter(r=>(!state||r.state===state||r.stop_reason===state)
    &&[r.model,"#"+r.device,"#"+r.id].join(" ").toLowerCase().includes(search));
   $("#rentalHistory").innerHTML=rentalTable(matches);
   bindRentalActions(matches);
  };
  let offset=0, selected=transactions;
  const pageSize=6;
  const draw=()=>{
   $("#transactions").innerHTML=ledgerTable(selected.slice(offset,offset+pageSize));
   $("#transactions").querySelectorAll("[data-entry-rental]").forEach(cell=>{
    const row=bills.get(Number(cell.dataset.entryRental));
    if(!row)return;
    const button=document.createElement("button");
    button.type="button";
    button.className="ledgerBill";
    button.textContent="账单";
    button.onclick=()=>showBill(row);
    cell.append(" ",button);
   });
   $("#ledgerCount").textContent=selected.length?`${offset+1} – ${Math.min(selected.length,offset+pageSize)} / ${selected.length} 笔`:"0 笔";
   $("#ledgerPrev").disabled=offset===0;
   $("#ledgerNext").disabled=offset+pageSize>=selected.length;
   $("#exportLedger").disabled=!selected.length;
  };
  $("#transactionType").onchange=$("#transactionPeriod").onchange=()=>{
   const type=$("#transactionType").value, period=Number($("#transactionPeriod").value);
   const since=Date.now()-period*86400000;
   selected=transactions.filter(t=>{
    const match = !type || t.category===type ||
     (type==="consumption" && ["charge","refund","expense"].includes(t.category));
    return match && (!period||Date.parse(t.created)>=since);
   });
   offset=0;
   draw();
  };
  $("#ledgerPrev").onclick=()=>{offset-=pageSize;draw()};
  $("#ledgerNext").onclick=()=>{offset+=pageSize;draw()};
  $("#exportLedger").onclick=()=>exportLedger(selected);
  draw();
  bindRentalActions(rows);
 }

 function exportLedger(items) {
  const safe = value => {
   const text=String(value??"");
   return '"'+(/^[\s]*[=@+\-]/.test(text)&&typeof value!=="number"?"'":"")+text.replaceAll('"','""')+'"';
  };
  const rows=[["流水号","时间","类型","说明","变动金额","账户余额","型号","实例号","租约号"],...items.map(t=>[
   t.id,formatTime(t.created),categories[t.category]||t.category,t.description,Number(t.amount),
   t.balance_after==null?"":Number(t.balance_after),t.model,t.device,t.rental
  ])];
  const csv=rows.map(row=>row.map(safe).join(",")).join("\r\n");
  const url=URL.createObjectURL(new Blob(["\uFEFF",csv],{type:"text/csv;charset=utf-8"}));
  const link=document.createElement("a");
  link.download=`${getUser().name}-资金流水-${local(Date.now()).slice(0,10)}.csv`;
  link.href=url;
  link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
 }

 const readings=[
  ["gpu","GPU","#277457"],["cpu","CPU","#3967a5"],
  ["vram","显存","#8056a1"],["memory","内存","#ab6536"]
 ];
 const sampleTime=value=>new Date(value).toLocaleTimeString("zh-CN",{hour12:false});
 const sampleAmount=value=>Number(value.toFixed(2)).toString();
 const source=r=>r.hardware?"实例内存 · 整机 CPU、GPU 和显存":"模拟采样";
 const fresh=sample=>sample && Date.now()-Date.parse(sample.at)<15000;
 const caption=sample=>!sample?"等待采样":(fresh(sample)?"更新于 ":"采样中断 · ")+sampleTime(sample.at);

 function reading(sample,key) {
  if(key==="memory"&&["host","unavailable"].includes(sample?.memory_source))return null;
  const isCapacity=key==="vram"||key==="memory";
  const max=isCapacity?Number(sample?.[key+"_total"]):100;
  const used=Number(sample?.[key]);
  if(sample?.[key]==null||!Number.isFinite(used)||!Number.isFinite(max)||max<=0)return null;
  const percent=Math.min(100,Math.max(0,100*used/max));
  return {
   percent,label:Math.round(percent)+"%",
   capacity:isCapacity?`${sampleAmount(used)} / ${sampleAmount(max)} GiB`:""
  };
 }

 function compactMonitor(r,failed=false) {
  const sample=r.latest_sample;
  const current=!failed&&fresh(sample);
  const workspace=r.workspace;
  const retention=workspace?.expires_at?`请在 ${stamp(workspace.expires_at)} 前启动恢复`:"停机后保留 10 天";
  return `<div class="meterHead"><span>${source(r)}</span><span>${failed?"连接中断，正在重试":caption(sample)}</span></div>
   <div class="meterSet">${readings.map(([key,name,color])=>{
    const value=current&&reading(sample,key);
    const limit=key==="memory"?r.memory:key==="vram"?r.vram*r.gpu_count:null;
    return `<div data-reading="${key}" title="${value?.capacity||name}">
     <span>${key==="memory"&&r.hardware?"实例内存":name}</span><b>${value?.label||"—"}</b>
     <div class="meterTrack"><i style="width:${value?.percent||0}%;background:${color}"></i></div>
     ${limit?`<small>${value?.capacity||"— / "+limit+" GiB"}</small>`:""}
    </div>`;
   }).join("")}</div>
   ${r.hardware?`<div class="workspaceInfo"><span>工作区 · ${retention}</span>
    ${workspace?`<span>磁盘已用 ${diskUsage(workspace)}</span>`:""}</div>`:""}`;
 }

 function watchCards(rows,version) {
  const cards=new Map(rows.map(r=>[r.id,$(`[data-monitor="${r.id}"]`)]));
  let busy=false;
  const visible=()=>isCurrent(version)&&!dialog.open&&!document.hidden;
  const timer=setInterval(async()=>{
   if(!isCurrent(version)){clearInterval(timer);return}
   if(!visible()||busy)return;
   busy=true;
   try {
    const current=await api("rentals?current=true");
    if(!visible())return;
    if(current.length!==cards.size||current.some(r=>!cards.has(r.id))){
     if(!main.querySelector("button:disabled"))await route();
     return;
    }
    for(const r of current){
     const card=cards.get(r.id);
     if(card)card.innerHTML=compactMonitor(r);
    }
   } catch {
    if(visible())for(const r of rows)cards.get(r.id).innerHTML=compactMonitor(r,true);
   } finally {
    busy=false;
   }
  },3000);
 }

 // Preserve peaks and gaps while keeping 24-hour plots small enough for mobile.
 function plotMonitor(samples,key,label,color,start,now) {
  const length=now-start, y=value=>Math.round(118-value);
  const x=at=>Math.round(35+(at-start)*300/length);
  const axes=[0,25,50,75,100].map(value=>
   `<path d="M35 ${y(value)}H335"/><text x="28" y="${y(value)+4}" text-anchor="end">${value}</text>`).join("");
  const ticks=[0,.25,.5,.75,1].map(t=>
   `<text x="${35+300*t}" y="139" text-anchor="middle">${local(start+length*t).slice(11)}</text>`).join("");
  let path="", dots="", lastTime, bucket, low, high, first=true;
  function flush() {
   if(bucket==null)return;
   path+=`${first?"M":"L"}${bucket} ${low}`;
   if(high!==low)path+=`V${high}`;
   if(first)dots+=`<circle cx="${bucket}" cy="${low}" r="1.9"/>`;
   first=false;
  }
  for(const s of samples){
   const value=reading(s,key);
   if(!value)continue;
   const time=Date.parse(s.at);
   if(time<start||time>now)continue;
   const px=x(time), py=y(value.percent);
   // A full day is returned in 48-second bins. Allow one partial bin.
   const gap=time-lastTime>Math.max(15000,length/900);
   if(px!==bucket||gap){
    flush();
    if(gap)first=true;
    bucket=px;
    low=high=py;
   }else{
    low=Math.min(low,py);
    high=Math.max(high,py);
   }
   lastTime=time;
  }
  flush();
  const value=fresh(samples.at(-1))?reading(samples.at(-1),key):null;
  const heading=label==="内存"||label==="显存"?label+"占用率":label+" 利用率";
  return `<section class="monitorPlot">
   <div><h3>${heading}</h3><small>${value?.capacity||""}</small><b>${value?.label||"—"}</b></div>
   <svg viewBox="0 0 360 148" role="img" aria-label="${heading}（%）">
    <g class="meterGrid">${axes}${ticks}<path d="M35 18V118H335"/></g>
    <path d="${path}" stroke="${color}" stroke-width="1.8" stroke-linejoin="round" fill="none"/>
    <g fill="${color}">${dots}</g>
    ${!path?'<text x="186" y="62" text-anchor="middle">暂无采样</text>':""}
   </svg>
  </section>`;
 }

 function showSamples(r) {
  const spans=[[10,"10 分钟"],[60,"1 小时"],[1440,"24 小时"]];
  modal(`实例 #${r.device} · 实时监控`,`
   <div class="leaseMonitor">
    <div class="monitorTools"><div><h3>${gpuSpec(r)}</h3><p>${source(r)} · <span id="sampleState">正在读取采样…</span></p></div>
     <div class="group" role="group" aria-label="监控时段">${spans.map(([n,text])=>btn(text,`data-minutes="${n}" aria-pressed="${n===10}"`)).join("")}</div>
    </div>
    <div id="monitorPlots"></div>
   </div>`);
  const plots=$("#monitorPlots"), state=$("#sampleState");
  let minutes=10, samples=[], timer, generation=0, ended=false, lastRead=0;
  const active=()=>dialog.open&&plots.isConnected;
  const draw=()=>{
   const now=Date.now(),start=now-minutes*60000;
   plots.innerHTML=readings.map(([key,name,color])=>plotMonitor(samples,key,name,color,start,now)).join("");
  };
  async function update(full=false) {
   const version=generation;
   if(!active()||ended)return;
   if(document.hidden){timer=setTimeout(update,3000);return}
   const fetchMinutes=full||!lastRead?minutes:Math.min(minutes,Math.max(1,Math.ceil((Date.now()-lastRead+6000)/60000)));
   try {
    const next=await api(`rentals/${r.id}/samples?minutes=${fetchMinutes}&live=true`);
    if(version!==generation||!active())return;
    const cutoff=Date.now()-minutes*60000;
    const latest=Date.parse(samples.at(-1)?.at)||0;
    samples=samples.filter(s=>Date.parse(s.at)>=cutoff).concat(next.filter(s=>Date.parse(s.at)>latest));
    lastRead=Date.now();
    state.textContent=caption(samples.at(-1));
    draw();
   } catch(error) {
    if(version!==generation||!active())return;
    ended=[401,403,404,409].includes(error.status)||/租约已结束|找不到这笔租约|请先登录/.test(error.message);
    if(ended){
     state.textContent=error.status===401?"请重新登录":"租约已结束";
     plots.querySelectorAll("b,small").forEach(value=>value.replaceChildren());
     detail.querySelectorAll("[data-minutes]").forEach(b=>b.disabled=true);
     if(location.hash==="#rentals")await route();
    }else{
     state.textContent="连接中断，正在重试";
     draw();
    }
   }
   if(active()&&!ended&&version===generation)timer=setTimeout(update,3000);
  }
  dialog.addEventListener("close",()=>{generation++;clearTimeout(timer)},{once:true});
  detail.querySelectorAll("[data-minutes]").forEach(button=>button.onclick=()=>{
   if(minutes===Number(button.dataset.minutes))return;
   minutes=Number(button.dataset.minutes);
   detail.querySelectorAll("[data-minutes]").forEach(b=>b.setAttribute("aria-pressed",b===button));
   clearTimeout(timer);
   generation++;
   lastRead=0;
   samples=[];
   plots.replaceChildren();
   state.textContent="正在读取采样…";
   update(true);
  });
  update(true);
 }

 function bindRentalActions(rows) {
  const lookup=new Map(rows.map(r=>[r.id,r]));
  const bind=(action,fn)=>main.querySelectorAll(`[data-${action}]`).forEach(button=>{
   button.onclick=()=>fn(lookup.get(Number(button.dataset[action])),button);
  });
  bind("bill",showBill);
  bind("history",async r=>{
   modal(`租约 #${r.id} · ${r.model}`,'<div id="plots"></div>');
   const plots=$("#plots");
   const samples=await api(`rentals/${r.id}/samples?history=true`);
   if(dialog.open&&plots.isConnected)drawSampleHistory(r,samples);
  });
  bind("samples",showSamples);
  bind("time",r=>{
   modal("定时停止",form("保存",stopField(r.stop_at?local(Date.parse(r.stop_at)):""))+
    (r.stop_at?btn("取消定时停止",'id="clearStop"'):""));
   const save=async time=>{
    await api(`rentals/${r.id}/stop-time`,"PATCH",{stop_at:time});
    dialog.close();
    await route();
   };
   submit(data=>save(data.stop_at?iso(data.stop_at):null));
   if($("#clearStop"))$("#clearStop").onclick=()=>save(null);
  });
  bind("cancel",r=>{
   modal("取消预约",form("确认取消",`<p class="wide">租约 #${r.id}</p>`));
   submit(async()=>{
    await api(`rentals/${r.id}/cancel`,"POST");
    dialog.close();
    await route();
   });
  });
  bind("lab",async (r,b)=>{
   const label=b.textContent;
   const popup=window.open("about:blank","_blank");
   if(popup){popup.opener=null;popup.document.title="正在连接 JupyterLab"}
   b.disabled=true;
   b.textContent="连接中…";
   try {
    const {url}=await api(`rentals/${r.id}/lab`,"POST");
    if(!b.isConnected){popup?.close();return}
    if(popup)popup.location.replace(url);
    else modal("JupyterLab",`<a class="primary primaryLink" target="_blank" rel="noopener noreferrer" href="${esc(url)}">进入工作区${external}</a>
     <p class="facts">工作区自动恢复，代码和环境保存在 /workspace。</p>`);
    await route();
   } catch(error) {
    popup?.close();
    throw error;
   } finally {
    b.textContent=label;
    b.disabled=false;
   }
  });
  bind("stop",r=>{
   modal("停止租用",form("停止并结算",
    `<div class="wide"><h3>${gpuSpec(r)} · 实例 #${r.device}</h3>
     <p class="facts">按实际租用时长结算，未使用的预扣金额退回余额。</p>
     ${r.lab_open?'<p class="facts">请先保存文件。停机后工作区保留 10 天，可在「已保存的工作区」提前释放。</p>':
       r.workspace?.expires_at?`<p class="facts">工作区仍将于 ${stamp(r.workspace.expires_at)} 自动释放。</p>`:""}</div>`));
   submit(async()=>{
    const result=await api(`rentals/${r.id}/stop`,"POST");
    dialog.close();
    notify(stopReasons[result.stop_reason]||"已停止租用并结算");
    await route();
   });
  });
  bind("run",async (r,b)=>{
   const label=b.textContent;
   b.disabled=true;
   b.textContent="测试中…";
   try {
    const result=await api(`rentals/${r.id}/run`,"POST");
    if(!b.isConnected)return;
    notify(result.result==null?"租用已结束":`测试完成，计算结果 ${result.result}，租用继续`);
    await route();
   } finally {
    b.disabled=false;
    b.textContent=label;
   }
  });
 }
 return {rentals,profile,topup};
}
