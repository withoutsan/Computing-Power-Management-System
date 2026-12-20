const compareLimit = 4;

export function createMarket({
 $, main, api, esc, money, btn, empty, head, table, modal, dialog, detail,
 notify, gate, booking, publish, getUser, gpuSpec, allocation
}) {
 let devices = [];
 let selectedModel = "";
 let selectedCards = "";
 let marketVersion = 0;
 let favorites = new Set();
 let favoritesUserId;
 let compared = new Set();
 const mobile=matchMedia("(max-width: 800px)");
 mobile.onchange=()=>{if($(".marketFilters"))$(".marketFilters").open=!mobile.matches};

 const currentUser = () => getUser();
 const canRent = device => Boolean(device.available && device.owner !== currentUser()?.id);
 const favoriteKey = () => "computing-power:favorites:" + (currentUser()?.id ?? "guest");

 function loadFavorites() {
  const userId = currentUser()?.id;
  if (userId === favoritesUserId) return;
  favoritesUserId = userId;
  compared.clear();
  try {
   favorites = new Set(JSON.parse(localStorage.getItem(favoriteKey()) || "[]").map(Number));
  } catch {
   favorites = new Set();
  }
 }

 function saveFavorites() {
  try {
   localStorage.setItem(favoriteKey(), JSON.stringify([...favorites]));
  } catch {
   notify("浏览器未保存收藏");
  }
 }

 function modelPicker() {
  const baseline = devices.filter(d => basicFilter(d) && (!$("#favoritesOnly").checked || favorites.has(d.id)));
  if (selectedModel && !baseline.some(d => d.model === selectedModel)) {
   selectedModel = ""; selectedCards = "";
  }
  const availableCount = group => group.filter(canRent).length;
  const models = ["", ...new Set(baseline.map(device => device.model))];
  $("#models").innerHTML = models.map(model => {
   const group = model ? baseline.filter(device => device.model === model) : baseline;
   const label = model || "全部型号";
   return btn(
    `<span>${esc(label)}</span><small>${availableCount(group)} / ${group.length}</small>`,
    `data-value="${esc(model)}" aria-label="${esc(label)}，可用 ${availableCount(group)}，共 ${group.length} 个实例" aria-pressed="${model === selectedModel}"`
   );
  }).join("");

  const scopedModels = selectedModel ? baseline.filter(d => d.model === selectedModel) : baseline;
  const cardCounts = ["", ...new Set(scopedModels.map(d => String(d.gpu_count)).sort((a, b) => Number(a) - Number(b)))];
  if (!cardCounts.includes(selectedCards)) selectedCards = "";
  $("#cards").innerHTML = cardCounts.map(cards => {
   const group = cards ? scopedModels.filter(d => String(d.gpu_count) === cards) : scopedModels;
   const label = cards ? cards + " 卡" : "全部";
   return btn(
    `<span>${label}</span><small>${availableCount(group)} / ${group.length}</small>`,
    `data-value="${cards}" aria-label="${label}，可用 ${availableCount(group)}，共 ${group.length} 个实例" aria-pressed="${cards === selectedCards}"`
   );
  }).join("");
 }

 function readNumber(id) {
  const value = $("#" + id).value.trim();
  return value === "" ? null : Number(value);
 }

 function basicFilter(device) {
  const term = $("#search").value.trim().toLocaleLowerCase();
  const queryMatches = !term || [device.model, device.cpu_model]
   .some(value => String(value || "").toLocaleLowerCase().includes(term));
  const minRam = readNumber("minRam");
  const maxRam = readNumber("maxRam");
  const minCores = readNumber("minCores");
  const minMemory = readNumber("minMemory");
  const maxPrice = readNumber("maxPrice");
  const physical = $("#physicalOnly").checked;
  const stable = $("#stableOnly").checked;
  return queryMatches
   && (minRam === null || Number(device.vram) >= minRam)
   && (maxRam === null || Number(device.vram) <= maxRam)
   && (minCores === null || Number(device.cores) >= minCores)
   && (minMemory === null || Number(device.memory) >= minMemory)
   && (maxPrice === null || Number(device.price) <= maxPrice)
   && (!physical || Boolean(device.hardware))
   && (!stable || Boolean(device.stable));
 }

 function visibleDevices() {
  const favoritesOnly = $("#favoritesOnly").checked;
  const availableOnly = $("#onlyFree").checked;
  const models = devices.filter(device => {
   if (selectedModel && device.model !== selectedModel) return false;
   if (selectedCards && String(device.gpu_count) !== selectedCards) return false;
   if (!basicFilter(device)) return false;
   if (availableOnly && !canRent(device)) return false;
   if (favoritesOnly && !favorites.has(device.id)) return false;
   return true;
  });

  const sort = $("#sortBy").value;
  const byPrice = (a, b) => Number(a.price) - Number(b.price);
  const bySpecs = (a, b) => Number(b.vram) - Number(a.vram) || Number(b.cores) - Number(a.cores);
  models.sort((a, b) => {
   const availability = Number(canRent(b)) - Number(canRent(a));
   if (availability) return availability;
   if (sort === "price-low") return byPrice(a, b) || a.id - b.id;
   if (sort === "price-high") return byPrice(b, a) || a.id - b.id;
   if (sort === "vram") return bySpecs(a, b) || byPrice(a, b) || a.id - b.id;
   if (sort === "cards") return Number(b.gpu_count) - Number(a.gpu_count) || byPrice(a, b) || a.id - b.id;
   return Number(b.stable) - Number(a.stable)
    || Number(b.hardware) - Number(a.hardware)
    || byPrice(a, b)
    || a.id - b.id;
  });
  return models;
 }

 function typeBadge(device) {
  if (device.hardware) return '<span class="marketTag marketTag--live"><i aria-hidden="true"></i>本机 GPU</span>';
  return '<span class="marketTag marketTag--sim">模拟</span>';
 }

 function modelPhoto() {
  return `<span class="marketModelMark" aria-hidden="true"><svg viewBox="0 0 36 36" fill="none"><rect x="6" y="8" width="24" height="20" rx="3" stroke="currentColor" stroke-width="1.5"/><rect x="10" y="12" width="11" height="11" rx="2" stroke="currentColor" stroke-width="1.5"/><circle cx="15.5" cy="17.5" r="2.2" fill="currentColor"/><path d="M25 13h2m-2 5h2m-2 5h2M9 5v3m6-3v3m6-3v3m6-3v3M9 28v3m6-3v3m6-3v3m6-3v3" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg></span>`;
 }

 function favoriteButton(device) {
  const saved = favorites.has(device.id);
  return btn(
   `<svg aria-hidden="true" viewBox="0 0 20 20" fill="${saved ? "currentColor" : "none"}"><path d="m10 2.8 2.1 4.25 4.7.69-3.4 3.31.8 4.68-4.2-2.22-4.2 2.22.8-4.68-3.4-3.31 4.7-.69L10 2.8Z" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/></svg>`,
   `class="marketIconButton" data-favorite="${device.id}" aria-label="${saved ? "取消收藏" : "收藏"} ${esc(device.model)}" aria-pressed="${saved}" title="${saved ? "取消收藏" : "收藏"}"`
  );
 }

 function compareButton(device) {
  const checked = compared.has(device.id);
  return `<label class="marketCompareCheck"><input type="checkbox" data-compare="${device.id}" ${checked ? "checked" : ""} aria-label="对比 ${esc(device.model)} 实例 ${device.id}"><span>对比</span></label>`;
 }

 function priceMarkup(device) {
  return `<span class="marketPrice">¥${money(device.price)}</span><span class="marketPriceUnit">/ 小时</span>`;
 }

 function marketRow(device) {
  const own = device.owner === currentUser()?.id;
  const rentable = canRent(device);
  const buttonLabel = own ? "我的设备" : rentable ? "立即租用" : "暂不可租";
  return `<article class="marketCard ${rentable ? "marketCard--available" : "marketCard--unavailable"}" data-instance="${device.id}">
   <div class="marketCard__model">
    ${modelPhoto()}
    <div class="marketCard__name"><div class="marketCard__nameLine"><h3 class="hardware"><strong>${gpuSpec(device)}</strong></h3>${device.stable ? '<span class="marketStable">稳定</span>' : ""}</div>
     <div class="marketTags">${typeBadge(device)}<span class="marketId">实例 #${device.id}</span></div>
    </div>
   </div>
   <div class="marketCard__specs">
    <span class="marketSpec"><b>${device.vram} GB</b><small>单卡显存</small></span>
    <span class="marketSpec"><b>${device.cores} 核</b><small>${esc(device.cpu_model || "CPU")}</small></span>
    <span class="marketSpec"><b>${device.memory} GB</b><small>内存</small></span>
    <button class="marketDetailLink" data-detail="${device.id}">设备详情</button>
   </div>
   <div class="marketCard__end">
    <div class="marketCard__price">${priceMarkup(device)}</div>
    <div class="marketCard__controls">${compareButton(device)}${favoriteButton(device)}${btn(buttonLabel, `class="marketRentButton ${rentable ? "marketRentButton--ready" : ""}" data-book="${device.id}" ${!rentable ? "disabled" : ""}`)}</div>
   </div>
  </article>`;
 }

 function updateCompareDock() {
  const ids = [...compared].filter(id => devices.some(device => device.id === id));
  compared = new Set(ids);
  let dock = $("#marketCompareDock");
  if (!dock) return;
  dock.hidden = ids.length === 0;
  if (!ids.length) return;
  dock.innerHTML = `<div class="marketCompareDock__summary"><strong>已选 ${ids.length} 台</strong></div>
   <div class="marketCompareDock__actions">${btn("清空", 'data-compare-clear class="marketCompareClear"')}${btn("开始对比", `data-compare-open class="marketRentButton marketRentButton--ready" ${ids.length < 2 ? "disabled" : ""}`)}</div>`;
 }

 function buildCompareTable() {
  const selected = [...compared].map(id => devices.find(device => device.id === id)).filter(Boolean);
  if (selected.length < 2) {
   notify("至少选择两台设备进行对比");
   return;
  }
  const rows = [
   ["GPU 型号", d => gpuSpec(d)],
   ["卡数", d => d.gpu_count + " 卡"],
   ["单卡显存", d => d.vram + " GB"],
   ["CPU", d => esc(d.cpu_model || "—") + " · " + d.cores + " 核"],
   ["内存", d => d.memory + " GB"],
   ["小时价格", d => "¥" + money(d.price) + " / 小时"],
   ["资源类型", d => d.hardware ? "本机 GPU" : "模拟资源"],
   ["供给", d => d.stable ? "稳定" : "用户提供"],
   ["状态", d => canRent(d) ? "可租用" : "暂不可租"]
  ];
  modal("算力对比", `<div class="marketCompareTableWrap">${table(["配置", ...selected.map(d => "实例 #" + d.id)], rows.map(([label, value]) => `<tr><th scope="row">${label}</th>${selected.map(device => `<td>${value(device)}</td>`).join("")}</tr>`).join(""), "marketCompareTable")}</div>`);
 }

 function showDetails(device) {
  const availability = canRent(device) ? "当前可租" : device.owner === currentUser()?.id ? "自己的实例" : "暂不可租";
  modal(device.model, `<section class="marketDetails">
   <div class="marketDetails__identity">${modelPhoto()}<div><h3>${gpuSpec(device)}</h3><div class="marketTags">${typeBadge(device)}${device.stable ? '<span class="marketStable">稳定</span>' : ""}</div></div></div>
   <div class="marketDetails__price">${priceMarkup(device)}<span class="marketDetails__availability ${canRent(device) ? "is-ready" : ""}">${availability}</span></div>
   <div class="marketDetails__grid">
    <div><span>GPU</span><strong>${device.gpu_count} 卡 · 单卡 ${device.vram} GB</strong></div>
    <div><span>CPU</span><strong>${esc(device.cpu_model || "—")}</strong></div>
    <div><span>CPU 核数</span><strong>${device.cores} 核</strong></div>
    <div><span>系统内存</span><strong>${device.memory} GB</strong></div>
    <div><span>资源来源</span><strong>${device.hardware ? "本机 NVIDIA GPU" : "模拟算力"}</strong></div>
    <div><span>供给方式</span><strong>${device.stable ? "稳定" : "社区提供"}</strong></div>
   </div>
   <div class="marketDetails__actions">${btn("关闭", 'data-detail-close')}${btn(device.owner === currentUser()?.id ? "我的设备" : canRent(device) ? "立即租用" : "暂不可租", `data-detail-rent="${device.id}" class="marketRentButton ${canRent(device) ? "marketRentButton--ready" : ""}" ${canRent(device) ? "" : "disabled"}`)}</div>
  </section>`);
  const close = detail.querySelector("[data-detail-close]");
  close.onclick = () => dialog.close();
  const rent = detail.querySelector("[data-detail-rent]");
  if (rent && !rent.disabled) rent.onclick = () => {
   dialog.close();
   gate(() => booking(device));
  };
 }

 function renderInventory() {
  loadFavorites();
  modelPicker();
  const baseDevices = devices.filter(d => basicFilter(d) && (!selectedModel || d.model === selectedModel) && (!selectedCards || String(d.gpu_count) === selectedCards) && (!$("#favoritesOnly").checked || favorites.has(d.id)));
  const availableDevices = baseDevices.filter(canRent);
  const rows = visibleDevices();
  const comparedCount = [...compared].filter(id => devices.some(d => d.id === id)).length;
  $("#count").textContent = `可用 ${availableDevices.length} · 共 ${baseDevices.length} 台${comparedCount ? " · 已选 " + comparedCount + "/" + compareLimit : ""}`;
  $("#marketRows").innerHTML = rows.length
   ? rows.map(marketRow).join("")
   : empty($("#favoritesOnly").checked ? "还没有收藏符合条件的设备" : "当前条件下没有可显示的实例");
  updateCompareDock();
 }

 function render() {
  main.innerHTML = head("算力市场", btn("发布实例", 'id="publish" class="marketPublishButton"')) + `
   <div class="marketToolbar">
    <label class="marketSearch"><svg aria-hidden="true" viewBox="0 0 20 20" fill="none"><circle cx="8.7" cy="8.7" r="5.2" stroke="currentColor" stroke-width="1.5"/><path d="m12.5 12.5 4 4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg><input type="search" id="search" aria-label="搜索 GPU 或 CPU 型号" placeholder="搜索 GPU 型号或 CPU"></label>
    <label class="marketSort">排序 <select id="sortBy"><option value="recommended">推荐</option><option value="price-low">价格从低到高</option><option value="price-high">价格从高到低</option><option value="vram">显存优先</option><option value="cards">多卡优先</option></select></label>
   </div>
   <div class="marketLayout">
    <details class="marketFilters" open>
     <summary>资源筛选</summary>
     <div class="filterBody">
      <div class="filterHeading"><h3>GPU 型号</h3><small>可用 / 总数</small></div>
      <div class="choices" role="group" aria-label="GPU 型号" id="models"></div>
      <div class="filterHeading"><h3>GPU 卡数</h3></div>
      <div class="choices" role="group" aria-label="GPU 卡数" id="cards"></div>
      <details class="advanced marketAdvanced"><summary>规格与资源</summary>
       <div class="marketAdvancedFields">
        <label>单卡显存至少<input type="number" min="0" id="minRam" placeholder="不限"><span>GB</span></label>
        <label>单卡显存至多<input type="number" min="0" id="maxRam" placeholder="不限"><span>GB</span></label>
        <label>CPU 核数至少<input type="number" min="0" id="minCores" placeholder="不限"><span>核</span></label>
        <label>内存至少<input type="number" min="0" id="minMemory" placeholder="不限"><span>GB</span></label>
        <label>每小时最高价<input type="number" min="0" step="0.01" id="maxPrice" placeholder="不限"><span>元</span></label>
        <label class="marketToggle"><input type="checkbox" id="physicalOnly"><span>只看本机 GPU</span></label>
        <label class="marketToggle"><input type="checkbox" id="stableOnly"><span>只看稳定供给</span></label>
       </div>
      </details>
     </div>
    </details>
    <section class="instanceList" aria-label="实例列表">
     <div class="stockSummary">
      <div><h2>实例列表</h2><span id="count" role="status"></span></div>
      <div class="marketQuickFilters">
       <label class="availabilityFilter" for="onlyFree"><input id="onlyFree" type="checkbox"><span>仅看可用</span></label>
       <label class="availabilityFilter marketFavoriteFilter" for="favoritesOnly"><input id="favoritesOnly" type="checkbox"><span>仅看收藏</span></label>
      </div>
     </div>
     <div id="marketRows"></div>
    </section>
   </div>
   <aside id="marketCompareDock" class="marketCompareDock" aria-live="polite" hidden></aside>`;
  if (mobile.matches) $(".marketFilters").open = false;
  $("#publish").onclick = () => gate(publish);
  $("#models").onclick = choose;
  $("#cards").onclick = choose;
  $("#onlyFree").onchange = renderInventory;
  $("#favoritesOnly").onchange = renderInventory;
  $("#sortBy").onchange = renderInventory;
  main.querySelectorAll(".marketSearch input, .marketAdvancedFields input")
   .forEach(field => field.addEventListener("input", renderInventory));

  $("#marketRows").onclick = event => {
   const target = event.target.closest("button");
   if (!target) return;
   if (target.hasAttribute("data-favorite")) {
    toggleFavorite(Number(target.dataset.favorite));
    return;
   }
   if (target.hasAttribute("data-detail")) {
    const device = devices.find(item => item.id === Number(target.dataset.detail));
    if (device) showDetails(device);
    return;
   }
   if (target.hasAttribute("data-book") && !target.disabled) {
    const device = devices.find(item => item.id === Number(target.dataset.book));
    if (device) gate(() => booking(device));
   }
  };
  $("#marketRows").onchange = event => {
   const target = event.target.closest("[data-compare]");
   if (target) toggleCompare(Number(target.dataset.compare), target.checked);
  };
  $("#marketCompareDock").onclick = event => {
   if (event.target.closest("[data-compare-open]")) buildCompareTable();
   if (event.target.closest("[data-compare-clear]")) {
    compared.clear();
    renderInventory();
   }
  };
  renderInventory();
  return refreshMarket();
 }

 function choose(event) {
  const button = event.target.closest("button[data-value]");
  if (!button) return;
  const group = event.currentTarget;
  if (group.id === "models") {
   selectedModel = button.dataset.value;
   selectedCards = "";
  } else {
   selectedCards = button.dataset.value;
  }
  renderInventory();
  group.querySelector('[aria-pressed="true"]')?.focus();
 }

 function toggleFavorite(id) {
  loadFavorites();
  if (favorites.has(id)) favorites.delete(id);
  else favorites.add(id);
  saveFavorites();
  renderInventory();
 }

 function toggleCompare(id, checked) {
  if (checked && !compared.has(id) && compared.size >= compareLimit) {
   notify("最多可同时对比四台设备");
   renderInventory();
   return;
  }
  if (checked) compared.add(id);
  else compared.delete(id);
  renderInventory();
 }

 async function refreshMarket() {
  const version = ++marketVersion;
  const params = new URLSearchParams({inventory:"true"});
  try {
   const rows = await api("devices?" + params);
   if (version !== marketVersion || !$("#marketRows")?.isConnected) return;
   devices = rows;
   renderInventory();
  } catch (error) {
   if (version !== marketVersion || !$("#marketRows")?.isConnected) return;
   devices = [];
   renderInventory();
   $("#marketRows").textContent = error.message;
  }
 }

 function market() {
  return render();
 }

 return {market, refreshMarket};
}
