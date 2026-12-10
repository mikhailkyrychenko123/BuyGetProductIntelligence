const $ = (id) => document.getElementById(id);
const pageSize = 50;
let allStores = [];
let visibleStores = [];
let currentStore = null;
let productOffset = 0;
let selectedTotal = 0;
let progressTimer = null;

const boolLabel = (v) => v === "true" ? "Да" : v === "false" ? "Нет" : (v || "—");
const escapeHtml = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
const fmt = (n) => Number(n || 0).toLocaleString("ru-RU");
const categoryLabel = (value) => {
  if (!value) return "";
  try { const parsed = JSON.parse(value); if (Array.isArray(parsed)) return parsed.join(", "); } catch { /* Keep plain categories. */ }
  return value;
};
const safeUrl = (s) => { const value=urlFor(s); try { const parsed=new URL(value); return ["http:","https:"].includes(parsed.protocol) ? parsed.href : "#"; } catch { return "#"; } };
const urlFor = (s) => /^https?:\/\//i.test(s || "") ? s : (s ? `https://${s}` : "");

async function api(path, options = {}) {
  const response = await fetch(path, options);
  const type = response.headers.get("content-type") || "";
  const data = type.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) throw new Error(data?.error || `HTTP ${response.status}`);
  return data;
}

function renderSelect(filter = "") {
  const query = filter.trim().toLowerCase();
  visibleStores = allStores.filter((s) => !query || [s.name, s.url, s.advertiser_id, s.network_name, s.network].join(" ").toLowerCase().includes(query));
  const groups = new Map();
  for (const store of visibleStores) {
    const key = `${store.network_name} · сеть ${store.network}`;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(store);
  }
  const select = $("storeSelect");
  select.innerHTML = [...groups.entries()].map(([name, stores]) => `<optgroup label="${escapeHtml(name)}">${stores.map((s) => `<option value="${escapeHtml(s.advertiser_id)}">${escapeHtml(s.name)} · ${escapeHtml(s.advertiser_id)}</option>`).join("")}</optgroup>`).join("");
  $("storeCount").textContent = `${fmt(visibleStores.length)} из ${fmt(allStores.length)}`;
  if (currentStore && visibleStores.some((s) => s.advertiser_id === currentStore.advertiser_id)) select.value = currentStore.advertiser_id;
  else if (visibleStores.length) select.selectedIndex = 0;
}

function detail(label, value, link = false) {
  let body = value;
  if (link && value) body = `<a href="${escapeHtml(urlFor(value))}" target="_blank" rel="noreferrer">${escapeHtml(value)}</a>`;
  else body = escapeHtml(value || "—");
  return `<div class="detail"><div class="detail-label">${escapeHtml(label)}</div><div class="detail-value">${body}</div></div>`;
}

function renderStore(store) {
  currentStore = store;
  if (!store) return;
  $("storeNetwork").textContent = `${store.network_name.toUpperCase()} NETWORK · NETWORK ID ${store.network}`;
  $("storeName").textContent = store.name || "Без названия";
  $("storeMid").textContent = store.advertiser_id || "—";
  const href = urlFor(store.url);
  const link = $("storeUrl");
  link.textContent = store.url || "Сайт не указан";
  link.href = href || "#";
  const logo = $("logoFrame");
  const logoUrl = safeUrl(store.logo_url);
  logo.innerHTML = logoUrl !== "#" ? `<img src="${escapeHtml(logoUrl)}" alt="Логотип ${escapeHtml(store.name)}" referrerpolicy="no-referrer" onerror="this.remove();this.parentElement.innerHTML='<span>R</span>'">` : "<span>R</span>";
  const feed = store.product_feed === "true";
  $("storeChips").innerHTML = `<span class="chip ${feed ? "" : "neutral"}">${feed ? "Есть product feed" : "Product feed не отмечен"}</span><span class="chip neutral">MID ${escapeHtml(store.advertiser_id)}</span>`;
  const ships = store.ships_to ? store.ships_to.split("|").join(", ") : "Не указано";
  $("detailsGrid").innerHTML = [
    detail("Краткое описание", store.description),
    detail("Категория", categoryLabel(store.category)),
    detail("Сеть", `${store.network_name} (${store.network})`),
    detail("Сайт", store.url, true),
    detail("Страны доставки", ships),
    detail("Логотип URL", store.logo_url, true),
    detail("Product feed", boolLabel(store.product_feed)),
    detail("Премиальный рекламодатель", boolLabel(store.premium_advertiser)),
    detail("Deep links", boolLabel(store.deep_links)),
    detail("Cross-device tracking", boolLabel(store.cross_device_tracking)),
    detail("ITP compliant", boolLabel(store.itp_compliant)),
    detail("Media optimization report", boolLabel(store.media_opt_report)),
    detail("DSA разрешён", boolLabel(store.dsa)),
    detail("DSA требования", store.dsa_specs),
  ].join("");
  $("contactDetails").classList.add("hidden");
  $("contactDetails").replaceChildren();
  $("contactMessage").textContent = "Проверяю админ-доступ…";
  loadAdminContacts();
  productOffset = 0;
  refreshSelectedStore();
  loadProducts();
}

async function loadAdminContacts() {
  const panel = $("contactDetails");
  if (!currentStore) return;
  try {
    const result = await api("/api/admin/contacts", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({network: "rakuten", network_id: currentStore.network, mid: currentStore.advertiser_id}),
    });
    const contacts = result.contacts;
    if (!contacts || !Object.values(contacts).some(Boolean)) {
      panel.classList.add("hidden");
      $("contactMessage").textContent = "Для этого рекламодателя контактные данные в API не указаны.";
      return;
    }
    panel.innerHTML = [
      detail("Контакт", contacts.contact_name),
      detail("Должность", contacts.contact_job_title),
      detail("Email", contacts.contact_email),
      detail("Телефон", contacts.contact_phone),
      detail("Страна контакта", contacts.contact_country),
    ].join("");
    panel.classList.remove("hidden");
    $("contactMessage").textContent = "Админ-доступ подтверждён. Данные контакта доступны в течение часа.";
  } catch (error) {
    panel.classList.add("hidden");
    $("contactMessage").textContent = "Контакты скрыты. Нажмите «Показать контакты» и подтвердите доступ токеном Rakuten.";
  }
}

async function unlockContacts() {
  const token = $("apiToken").value.trim();
  if (!token) {
    $("contactMessage").textContent = "Сначала вставьте временный Bearer token в блоке Product Search ниже.";
    $("apiToken").focus();
    return;
  }
  const button = $("unlockContacts");
  button.disabled = true;
  $("contactMessage").textContent = "Проверяю Rakuten token…";
  try {
    await api("/api/partners", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({token})});
    $("apiToken").value = "";
    await loadAdminContacts();
  } catch (error) {
    $("contactMessage").textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

async function refreshSelectedStore() {
  if (!currentStore) return;
  const status = await api(`/api/status?mid=${encodeURIComponent(currentStore.advertiser_id)}`);
  $("productCount").textContent = fmt(status.selected_product_count || 0);
  $("apiMatchCount").textContent = status.store?.error ? "ошибка" : (status.store ? fmt(status.store.match_total) : "—");
  const hint = status.store?.error ? `Последняя попытка не получила ответ API: ${status.store.error}` : (status.store?.last_synced_at ? `Последняя синхронизация: ${new Date(status.store.last_synced_at).toLocaleString("ru-RU")}` : "Каталог пока не загружен. Выберите магазин и запустите сканирование товаров.");
  $("productHint").textContent = hint;
  const exportButton = $("exportButton");
  exportButton.href = `/api/export.csv?mid=${encodeURIComponent(currentStore.advertiser_id)}`;
  exportButton.classList.toggle("disabled", !(status.selected_product_count > 0));
  exportButton.setAttribute("aria-disabled", String(!(status.selected_product_count > 0)));
}

async function loadProducts() {
  if (!currentStore) return;
  const result = await api(`/api/products?mid=${encodeURIComponent(currentStore.advertiser_id)}&limit=${pageSize}&offset=${productOffset}`);
  selectedTotal = result.total;
  if (!result.items.length) {
    $("productList").innerHTML = `<div class="empty-products">${result.total ? "На этой странице товаров нет." : "Товары появятся здесь после загрузки каталога."}</div>`;
    $("productPageLabel").textContent = result.total ? `0 товаров` : "Показываю товары из локальной базы";
  } else {
    $("productList").innerHTML = result.items.map((p) => {
      const image = p.imageurl ? `<img class="product-image" src="${escapeHtml(safeUrl(p.imageurl))}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.style.visibility='hidden'">` : `<div class="product-image"></div>`;
      const category = [p.category_primary, p.category_secondary].filter(Boolean).join(" · ");
      const price = p.saleprice_value || p.price_value;
      const currency = p.saleprice_currency || p.price_currency;
      return `<article class="product-row">${image}<div><a class="product-name" href="${escapeHtml(safeUrl(p.linkurl))}" target="_blank" rel="noreferrer">${escapeHtml(p.productname || "Товар без названия")}</a><div class="product-meta">SKU ${escapeHtml(p.sku || "—")} · ${escapeHtml(category || "Категория не указана")}<br>${escapeHtml(p.merchantname || currentStore.name)}</div></div><div class="product-price">${escapeHtml(price ? `${price} ${currency}` : "Цена не указана")}<small>LINK ${escapeHtml(p.linkid || "—")}</small></div></article>`;
    }).join("");
    $("productPageLabel").textContent = `Товары ${fmt(productOffset + 1)}–${fmt(Math.min(productOffset + result.items.length, result.total))} из ${fmt(result.total)}`;
  }
  $("prevPage").disabled = productOffset <= 0;
  $("nextPage").disabled = productOffset + pageSize >= selectedTotal;
  refreshSelectedStore();
}

async function refreshOverview() {
  const status = await api("/api/status");
  $("allProductCount").textContent = fmt(status.products);
  $("storesWithProducts").textContent = fmt(status.stores_with_products);
  $("serverState").textContent = status.products ? "Каталог сохранён локально" : "Локальная база готова";
}

async function startSync(mid = "", force = false) {
  const token = $("apiToken").value.trim();
  if (!token) {
    $("apiToken").focus();
    $("productHint").textContent = "Вставьте временный Bearer token — он не будет сохранён.";
    return;
  }
  const button = mid ? $("syncStore") : (force ? $("refreshAll") : $("syncAll"));
  button.disabled = true;
  try {
    const mode = mid ? "store" : "global";
    const result = await api("/api/sync", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({mid, token, force, mode})});
    $("syncPanel").classList.remove("hidden");
    $("syncLabel").textContent = mid ? "Загрузка выбранного магазина" : "Общий проход каталога Rakuten";
    $("syncNumbers").textContent = mid ? `0 / ${fmt(result.stores_queued)}` : "Подготовка";
    $("stopSync").disabled = false;
    if (progressTimer) clearInterval(progressTimer);
    progressTimer = setInterval(pollProgress, 1200);
    await pollProgress();
  } catch (e) {
    $("productHint").textContent = e.message;
    button.disabled = false;
  }
}

async function pollProgress() {
  try {
    const p = await api("/api/progress");
    const percent = p.total ? Math.min(100, Math.round(p.done * 100 / p.total)) : 0;
    $("syncPanel").classList.toggle("hidden", !p.running && p.phase === "idle");
    $("syncLabel").textContent = p.message || "Синхронизация";
    $("syncNumbers").textContent = `${fmt(p.done)} / ${fmt(p.total)}`;
    $("progressBar").style.width = `${percent}%`;
    $("syncStoreLabel").textContent = p.current_store ? (p.current_mid ? `${p.current_store} · MID ${p.current_mid}` : p.current_store) : (p.running ? "Подготовка следующего магазина…" : p.message);
    $("syncStats").textContent = `${fmt(p.products_saved)} товаров · без магазина в CSV: ${fmt(p.unmatched_mid || 0)} · ошибок: ${fmt(p.errors?.length || 0)}`;
    const errors = p.errors || [];
    $("syncErrors").classList.toggle("hidden", !errors.length);
    $("syncErrors").innerHTML = errors.slice(-5).map((e) => `<div>${escapeHtml(e.name)} (${escapeHtml(e.mid)}): ${escapeHtml(e.error)}</div>`).join("");
    $("stopSync").disabled = !p.running;
    if (!p.running) {
      if (progressTimer) clearInterval(progressTimer);
      progressTimer = null;
      $("syncStore").disabled = false; $("syncAll").disabled = false; $("refreshAll").disabled = false;
      $("apiToken").value = "";
      await refreshOverview();
      if (currentStore) { await loadProducts(); await refreshSelectedStore(); }
    }
  } catch (_) { /* The visible server state remains usable if a poll is interrupted. */ }
}

async function init() {
  try {
    allStores = await api("/api/advertisers");
    $("allStores").textContent = fmt(allStores.length);
    const feedCount = allStores.filter((s) => s.product_feed === "true").length;
    $("feedStores").textContent = fmt(feedCount);
    $("csvSummary").textContent = `${fmt(allStores.length)} рекламодателей · ${fmt(feedCount)} с product feed`;
    const networks = new Map();
    allStores.forEach((s) => networks.set(s.network, s.network_name));
    $("networkSummary").innerHTML = [...networks.entries()].map(([id,name]) => `<span class="network-pill">${escapeHtml(name)} · ${allStores.filter(s=>s.network===id).length}</span>`).join("");
    renderSelect();
    if (visibleStores.length) {
      $("storeSelect").value = visibleStores[0].advertiser_id;
      renderStore(visibleStores[0]);
    }
    await refreshOverview();
    const state = await api("/api/progress");
    if (state.running) { $("syncPanel").classList.remove("hidden"); $("syncStore").disabled=true; $("syncAll").disabled=true; $("refreshAll").disabled=true; $("stopSync").disabled=false; progressTimer=setInterval(pollProgress,1200); await pollProgress(); }
  } catch (e) {
    $("serverState").textContent = `Ошибка: ${e.message}`;
    $("csvSummary").textContent = "Не удалось прочитать CSV";
  }
}

$("storeSearch").addEventListener("input", (event) => { renderSelect(event.target.value); const selected=visibleStores.find(s=>s.advertiser_id===$("storeSelect").value); if(selected) renderStore(selected); });
$("storeSelect").addEventListener("change", () => renderStore(allStores.find((s) => s.advertiser_id === $("storeSelect").value)));
$("syncStore").addEventListener("click", () => currentStore && startSync(currentStore.advertiser_id, true));
$("unlockContacts").addEventListener("click", unlockContacts);
$("syncAll").addEventListener("click", () => startSync("", false));
$("refreshAll").addEventListener("click", () => startSync("", true));
$("stopSync").addEventListener("click", async () => { try { await api("/api/sync/stop", {method:"POST"}); } catch(e) { $("productHint").textContent=e.message; } });
$("prevPage").addEventListener("click", () => { productOffset=Math.max(0,productOffset-pageSize); loadProducts(); });
$("nextPage").addEventListener("click", () => { if(productOffset+pageSize<selectedTotal){productOffset+=pageSize;loadProducts();} });
init();
