"use strict";

const byId = (name) => document.getElementById(name);
const form = byId("settings");
const field = (name) => form.elements.namedItem(name);
const appRoot = new URL(".", document.currentScript.src);
let sites = [];
let profile;
let partnerCatalogs = [];
let checkedProduct = "";
let checkTimer;
let refreshTimer;
let catalogPartner;
let catalogPage = 1;
let catalogRequest = 0;
function showView(view) {
  for (const panel of document.querySelectorAll("[data-panel]")) panel.hidden = panel.dataset.panel !== view;
  for (const button of document.querySelectorAll("[data-view]")) {
    if (button.dataset.view === view) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
}
const eventLabels = {
  page_viewed: "Page view", product_viewed: "Product view", page_engagement: "Active engagement",
  scroll_depth: "Scroll depth", product_action: "Product interaction", search_results_viewed: "Search results",
  widget_impression: "Widget impression", offer_impression: "Offer impression", offer_clicked: "Offer click",
  bundle_impression: "Bundle impression", bundle_opened: "Bundle opened", collection_item_saved: "Saved to collection",
  collection_item_removed: "Removed from collection", product_added_to_cart: "Added to cart",
  product_removed_from_cart: "Removed from cart", checkout_started: "Checkout started", purchase_completed: "Confirmed purchase",
  scenario_selected: "Scenario selected", offer_variant_selected: "Card amount changed", offer_terms_opened: "Card terms opened",
  offer_terms_source_clicked: "Official card terms clicked",
  offer_promotion_opened: "Promotion opened",
  collection_opened: "Collection opened", collection_checkout_clicked: "Checkout from collection",
  own_item_saved: "Store item saved", own_item_removed: "Store item removed", bundle_closed: "Bundle closed", carousel_slide_viewed: "Carousel slide changed",
  cart_quantity_changed: "Cart quantity changed",
  collection_store_item_clicked: "Returned to store product",
};
const actionLabels = {
  image_opened: "Image opened", video_played: "Video played", variant_selected: "Variant selected",
  description_opened: "Description opened", specifications_opened: "Specifications opened",
  reviews_opened: "Reviews opened", wishlist_added: "Added to wishlist",
  wishlist_removed: "Removed from wishlist", share_clicked: "Share clicked",
};

async function admin(path, body) {
  const headers = {};
  const token = byId("adminToken").value.trim();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body) headers["Content-Type"] = "application/json";
  const response = await fetch(new URL(`admin/${path}`, appRoot), {method: body ? "POST" : "GET", headers, body: body && JSON.stringify(body)});
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}

function table(headers, rows) {
  const result = document.createElement("table");
  const head = result.createTHead().insertRow();
  for (const value of headers) {
    const title = document.createElement("th");
    title.scope = "col";
    title.textContent = value;
    head.append(title);
  }
  const body = result.createTBody();
  for (const row of rows) {
    const tr = body.insertRow();
    for (const value of row) tr.insertCell().textContent = value;
  }
  return result;
}

function renderRules() {
  const list = byId("productRules");
  list.replaceChildren();
  let rules;
  try { rules = JSON.parse(field("rules").value); } catch { return; }
  if (!rules || typeof rules !== "object" || Array.isArray(rules)) return;
  for (const [product, rule] of Object.entries(rules)) {
    if (!rule || typeof rule !== "object") continue;
    const row = document.createElement("div");
    const summary = document.createElement("span");
    summary.textContent = `${product} · ${rule.title || "Bundle"}`;
    const edit = document.createElement("button");
    edit.type = "button";
    edit.textContent = "Edit";
    edit.addEventListener("click", () => {
      byId("ruleProduct").value = product;
      byId("ruleTitle").value = rule.title || "";
      byId("ruleKeywords").value = rule.keywords || "";
      byId("ruleProduct").focus();
    });
    const remove = document.createElement("button");
    remove.type = "button";
    remove.textContent = "Remove";
    remove.addEventListener("click", () => {
      try {
        const latest = JSON.parse(field("rules").value);
        const { [product]: removed, ...remaining } = latest;
        if (removed) field("rules").value = JSON.stringify(remaining, null, 2);
        renderRules();
        byId("message").textContent = "Rule removed from the draft. Save settings to apply.";
      } catch (error) { showError(error); }
    });
    row.append(summary, edit, remove);
    list.append(row);
  }
  if (!list.childElementCount) list.textContent = "No product rules yet.";
}

async function analytics() {
  const id = byId("sites").value;
  byId("analytics").replaceChildren();
  if (!id) return;
  const days = byId("reportDays").value;
  const {events, products, offers, engagement, actions, recent, scenarios, activity, stages, relationships = []} = await admin(`analytics?site=${encodeURIComponent(id)}&days=${days}`);
  if (byId("sites").value !== id || byId("reportDays").value !== days) return;
  if (!events.length) {
    byId("analytics").textContent = "No events yet.";
    return;
  }
  const overview = document.createElement("p");
  const orders = events.find((row) => row.event_type === "purchase_completed")?.events ?? 0;
  overview.textContent = `${engagement.sessions} sessions · ${engagement.active_seconds} seconds engaged · ${engagement.full_scroll_sessions} sessions reached the bottom · ${orders} confirmed orders`;
  byId("analytics").replaceChildren(overview,
    table(["Event", "Events", "Sessions"], events.map((row) => [eventLabels[row.event_type] || row.event_type, row.events, row.sessions])),
    table(["Product", "Views", "Cart adds", "Partner clicks", "Offer saves", "Orders", "Units"],
      products.map((row) => [row.product_id, row.views, row.adds, row.clicks, row.saves, row.orders ?? "—", row.units ?? "—"])),
  );
  const sessionSummary = document.createElement("div");
  sessionSummary.className = "session-summary";
  const metrics = [
    ["Saw widget", stages.widget], ["Saved an item", stages.saved], ["Used store cart", stages.native_cart],
    ["Started checkout", stages.checkout], ["Purchased", stages.purchased],
  ];
  const maximum = Math.max(1, ...metrics.map(([, value]) => value));
  for (const [label, value] of metrics) {
    const tile = document.createElement("div");
    const total = document.createElement("strong");
    total.textContent = value;
    const meter = document.createElement("span");
    meter.className = "metric-bar";
    meter.setAttribute("aria-hidden", "true");
    const fill = document.createElement("span");
    fill.style.width = `${value * 100 / maximum}%`;
    meter.append(fill);
    tile.append(total, document.createTextNode(label), meter);
    sessionSummary.append(tile);
  }
  const activityHeading = document.createElement("h3");
  activityHeading.textContent = "Sessions by activity";
  overview.after(activityHeading, sessionSummary);
  if (activity.length) {
    const daily = document.createElement("details");
    const caption = document.createElement("summary");
    caption.textContent = "Daily activity (UTC)";
    daily.append(caption, table(["Day", "Views", "Saves", "Cart adds", "Purchases"],
      activity.map((row) => [row.day, row.views, row.saves, row.cart_adds, row.purchases])));
    byId("analytics").append(daily);
  }
  if (offers.length) byId("analytics").append(table(["Product", "Offer", "Impressions", "Clicks", "Saves"],
    offers.map((row) => [row.product_id, row.offer_id, row.impressions, row.clicks, row.saves])));
  if (actions.length) byId("analytics").append(table(["Product interaction", "Events"],
    actions.map((row) => [actionLabels[row.action] || row.action, row.events])));
  if (scenarios?.length) byId("analytics").append(table(["Scenario", "Selections", "Impressions", "Saves", "Clicks"],
    scenarios.map((row) => [row.scenario, row.selections, row.impressions, row.saves, row.clicks])));
  const relations = document.createElement("details");
  const relationsLabel = document.createElement("summary");
  relationsLabel.textContent = "Products shoppers interact with together";
  relations.append(relationsLabel);
  if (relationships.length) {
    const stageNames = {product_viewed: "Viewed in one session", product_added_to_cart: "Added in one session",
      purchase_completed: "Purchased in one order"};
    relations.append(table(["Product A", "Product B", "Relationship", "Sessions or orders"], relationships.map((row) => [
      row.first_product, row.second_product, stageNames[row.stage], row.samples,
    ])));
  } else {
    const empty = document.createElement("p");
    empty.textContent = "Pairs appear after shoppers view or add multiple products in the same session, or after a confirmed order contains multiple products.";
    relations.append(empty);
  }
  byId("analytics").append(relations);
  const timeline = document.createElement("h3");
  timeline.textContent = "Recent events";
  byId("analytics").append(timeline, table(["Time", "Event", "Product", "Source"], recent.map((row) => [
    new Date(row.received_at * 1000).toLocaleString("en-US"), actionLabels[row.action] || eventLabels[row.event_type] || row.event_type,
    row.product_id || "—", row.source === "server" ? "Server" : "Browser",
  ])));
}

async function select() {
  clearInterval(checkTimer);
  const site = sites.find((record) => record.site_id === byId("sites").value);
  const mode = byId("storeMode");
  mode.hidden = !site;
  if (site) {
    const state = site.merchant_paused || !site.enabled ? "paused" : site.preview ? "preview" : "live";
    mode.dataset.state = state;
    mode.textContent = {paused: "Widget paused", preview: "Preview mode", live: "Retailer links live"}[state];
  }
  form.reset();
  byId("rulePreview").textContent = "";
  byId("ruleProduct").value = "";
  byId("ruleTitle").value = "";
  byId("ruleKeywords").value = "";
  byId("installHelp").textContent = "";
  byId("connectionPanel").hidden = !site;
  byId("connectionPath").value = site?.site_id === "local-demo" ? new URL("demo", appRoot).pathname : "";
  byId("connectionResult").textContent = "";
  delete byId("connectionResult").dataset.state;
  byId("ruleFromConnection").hidden = true;
  checkedProduct = "";
  byId("testConnectionLink").hidden = true;
  byId("issuedKey").value = "";
  byId("snippet").value = "";
  byId("wooInstall").hidden = site?.platform !== "woocommerce";
  byId("snippetLabel").textContent = site?.platform === "woocommerce" ? "Connection values" : "Installation code";
  byId("copySnippet").textContent = site?.platform === "woocommerce" ? "Copy connection values" : "Copy installation code";
  byId("affiliateModeHelp").hidden = profile?.role === "merchant";
  byId("merchantKeyPanel").hidden = profile?.role !== "operator" || !site;
  if (site) {
    for (const name of ["site_id", "origin", "platform", "mount", "limit"]) field(name).value = site[name];
    field("enabled").checked = site.enabled;
    field("preview").checked = site.preview === true;
    field("merchant_paused").checked = site.merchant_paused === true;
    field("merchants").value = site.merchants.join(", ");
    field("rules").value = JSON.stringify(site.rules, null, 2);
    field("default_rule_enabled").checked = Boolean(site.default_rule);
    field("default_rule_title").value = site.default_rule?.title || "";
    field("default_rule_keywords").value = site.default_rule?.keywords || "";
    const container = site.mount.match(/^([.#])([A-Za-z][A-Za-z0-9_-]*)$/);
    const markup = container ? `<div ${container[1] === "#" ? "id" : "class"}="${container[2]}"></div>\n` : "";
    byId("snippet").value = site.platform === "woocommerce"
      ? `BuyGet server URL: ${appRoot.href.replace(/\/$/, "")}\nSite ID: ${site.site_id}`
      : `<div data-buyget-product-id="PRODUCT_ID" data-buyget-product-title="PRODUCT_TITLE"\n     data-buyget-product-image="IMAGE_URL" data-buyget-checkout-url="/checkout"></div>\n${markup}<script src="${new URL("sdk.js", appRoot)}" data-site="${site.site_id}" defer></script>`;
    byId("installHelp").textContent = site.platform === "woocommerce"
      ? `In WordPress → Settings → BuyGet Intelligence, enter ${appRoot.href} and store ID ${site.site_id}.`
      : `Use the store’s current product ID, title, image URL, and checkout path. The widget container must match ${site.mount}.`;
    if (profile?.role === "merchant") await loadMerchantCatalogs(site.site_id);
  }
  byId("defaultRuleFields").hidden = !field("default_rule_enabled").checked;
  if (profile?.role === "operator") renderPartnerPicker();
  renderRules();
  await Promise.all([analytics(), site && checkConnection(false)]);
}

async function load(id) {
  profile = await admin("profile");
  const merchant = profile.role === "merchant";
  byId("giftPromotions").hidden = merchant;
  byId("merchantCatalogPanel").hidden = !merchant;
  byId("portfolio").hidden = merchant;
  byId("partnersView").hidden = merchant;
  byId("workspaceTitle").textContent = merchant ? "Store workspace" : "Operator workspace";
  byId("workspaceDescription").textContent = merchant
    ? "Manage your storefront connection, product rules, and shopper activity."
    : "Manage storefronts, partner catalogs, and affiliate offer availability.";
  byId("signInStatus").textContent = "";
  for (const name of ["site_id", "origin", "platform", "enabled", "preview", "merchants", "server_key"]) {
    field(name).disabled = merchant;
  }
  sites = await admin("sites");
  byId("sites").replaceChildren(...(merchant ? [] : [new Option("New store", "")]), ...sites.map((site) => new Option(site.site_id, site.site_id)));
  byId("sites").value = id || sites[0]?.site_id || "";
  await select();
  byId("workspace").hidden = false;
  byId("loginForm").hidden = true;
  byId("signOut").hidden = false;
  showView(!merchant && !byId("sites").value ? "configuration" : "installation");
  if (merchant) {
    byId("portfolioStores").replaceChildren();
    byId("partnerPicker").textContent = "Partners are managed by your BuyGet operator.";
    return;
  }
  if (byId("portfolio").open) await loadPortfolio();
  await loadPartnerCatalogs();
}

async function loadPartnerCatalogs() {
  try {
    partnerCatalogs = await admin("partners");
    renderPartnerPicker();
    const select = byId("catalogCategory");
    const category = select.value;
    const categories = [...new Set(partnerCatalogs.flatMap((partner) => partnerCategories(partner.category)))].sort();
    select.replaceChildren(new Option("All categories", ""), ...categories.map((value) => new Option(value)));
    if (categories.includes(category)) select.value = category;
    renderCatalogSummary();
    const mid = byId("partnerRefreshForm").elements.namedItem("mid");
    const selected = mid.value;
    mid.replaceChildren(...partnerCatalogs.filter((partner) => partner.network === "rakuten" && partner.status === "active")
      .map((partner) => new Option(partner.name, partner.id)));
    if ([...mid.options].some((option) => option.value === selected)) mid.value = selected;
  } catch {
    byId("partnerPicker").textContent = "Partner catalog unavailable.";
    byId("catalogSummary").textContent = "Partner catalog unavailable.";
  }
}

function partnerCategories(category) {
  if (!category) return ["Uncategorized"];
  try {
    const list = JSON.parse(category);
    if (Array.isArray(list) && list.some((value) => typeof value === "string" && value)) return list.filter((value) => typeof value === "string" && value);
  } catch { /* CSV snapshots use plain category names. */ }
  return [category];
}

function renderCatalogSummary() {
  const category = byId("catalogCategory").value;
  const catalogs = partnerCatalogs.filter((partner) => !category || partnerCategories(partner.category).includes(category));
  const summary = table(
    ["Partner", "Network", "Status", "Snapshot products", "Full snapshot", "Product Search", "Text and banners"],
    catalogs.map((partner) => [
      partner.name, partner.network, partner.status, partner.snapshot_rows ?? "—",
      partner.snapshot_at ? new Date(partner.snapshot_at).toLocaleDateString() : "—",
      partner.product_search_at ? new Date(partner.product_search_at).toLocaleDateString() : "—",
      partner.creative_count ?? "—",
    ]),
  );
  catalogs.forEach((partner, index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "catalog-partner-link";
    button.textContent = partner.name;
    button.addEventListener("click", () => {
      catalogPartner = partner;
      byId("partnerItems").hidden = false;
      byId("partnerItemsTitle").textContent = partner.name;
      byId("catalogSearch").reset();
      byId("partnerItemsTitle").tabIndex = -1;
      byId("partnerItemsTitle").focus();
      loadCatalogItems(1);
    });
    summary.tBodies[0].rows[index].cells[0].replaceChildren(button);
  });
  byId("catalogSummary").replaceChildren(summary);
}

async function loadCatalogItems(page) {
  if (!catalogPartner) return;
  const pending = ++catalogRequest;
  const list = byId("catalogItemsList");
  const status = byId("catalogItemsStatus");
  const filters = new URLSearchParams(new FormData(byId("catalogSearch")));
  filters.set("network", catalogPartner.network);
  filters.set("mid", catalogPartner.id);
  filters.set("page", page);
  byId("catalogPagination").hidden = true;
  list.replaceChildren();
  status.textContent = "Loading assets…";
  try {
    const result = await admin(`partner-items?${filters}`);
    if (pending !== catalogRequest) return;
    catalogPage = result.page;
    const pages = Math.ceil(result.total / 20);
    status.textContent = result.total ? `${result.total.toLocaleString()} matches · Page ${result.page} of ${pages}` : "No assets match this filter.";
    for (const item of result.items) {
      const card = document.createElement("article");
      card.className = "catalog-asset";
      if (item.image_url.startsWith("https://")) {
        const image = document.createElement("img");
        image.alt = "";
        image.loading = "lazy";
        image.referrerPolicy = "no-referrer";
        image.src = item.image_url;
        image.addEventListener("error", () => { image.hidden = true; });
        card.append(image);
      }
      const heading = document.createElement("h4");
      heading.textContent = item.title;
      const meta = document.createElement("p");
      meta.textContent = [item.category, item.price && `${item.price} ${item.currency}`.trim(), item.availability].filter(Boolean).join(" · ");
      card.append(heading, meta);
      if (item.affiliate_url) {
        const link = document.createElement("a");
        link.href = item.affiliate_url;
        link.target = "_blank";
        link.rel = "sponsored nofollow noopener";
        link.textContent = "Test original link ↗";
        card.append(link);
      }
      list.append(card);
    }
    byId("catalogPagination").hidden = pages <= 1;
    byId("catalogPrevious").disabled = result.page <= 1;
    byId("catalogNext").disabled = result.page >= pages;
  } catch (error) {
    if (pending === catalogRequest) status.textContent = error.message;
  }
}

function selectedPartnerIds() {
  return new Set(field("merchants").value.split(",").map((id) => id.trim()).filter(Boolean)
    .map((id) => id.includes(":") ? id : `rakuten:${id}`));
}

function renderPartnerPicker() {
  const selected = selectedPartnerIds();
  byId("partnerPicker").replaceChildren(...partnerCatalogs.map((partner) => {
    const button = document.createElement("button");
    const partnerId = `${partner.network}:${partner.id}`;
    button.type = "button";
    button.disabled = !selected.has(partnerId) && (partner.status !== "active" || !partner.has_products);
    button.setAttribute("aria-pressed", String(selected.has(partnerId)));
    button.textContent = `${partner.name} · ${partner.network}${button.disabled ? " (unavailable)" : ""}`;
    if (partner.snapshot_at) {
      const updated = new Date(partner.snapshot_at).toLocaleDateString();
      button.title = `${partner.snapshot_rows} snapshot rows · updated ${updated}`;
    }
    button.addEventListener("click", () => {
      const ids = selectedPartnerIds();
      if (ids.has(partnerId)) ids.delete(partnerId);
      else ids.add(partnerId);
      field("merchants").value = [...ids].join(", ");
      renderPartnerPicker();
      [...byId("partnerPicker").children].find((option) => option.textContent === button.textContent)?.focus();
    });
    return button;
  }));
}

async function loadPortfolio() {
  const stores = await admin("overview");
  const display = byId("portfolioStores");
  display.replaceChildren(...stores.map((store) => {
    const row = document.createElement("article");
    row.className = "portfolio-store";
    const label = document.createElement("button");
    label.type = "button";
    label.textContent = store.site_id;
    label.addEventListener("click", () => {
      byId("sites").value = store.site_id;
      select().catch(showError);
    });
    const state = store.paused ? "Paused by merchant" : !store.enabled ? "Off" : store.preview ? "Preview" : "Live";
    const value = document.createElement("p");
    value.textContent = `${store.origin} · ${store.platform} · ${state}`;
    const health = document.createElement("small");
    health.textContent = `${store.catalogs} catalogs · ${store.sessions} sessions · ${store.events} events · ${store.widget_verified ? "Installation verified" : "Installation not verified"}`;
    row.append(label, value, health);
    return row;
  }));
}

async function loadMerchantCatalogs(site) {
  const catalogs = await admin(`merchant-catalogs?site=${encodeURIComponent(site)}`);
  if (byId("sites").value !== site) return;
  byId("merchantCatalogs").replaceChildren(...catalogs.map((catalog) => {
    const row = document.createElement("label");
    row.className = "check";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.value = catalog.id;
    input.checked = catalog.enabled;
    row.append(input, document.createTextNode(catalog.name));
    return row;
  }));
}

async function loadPromotions() {
  const promotions = await admin("gift-promotions");
  const list = byId("giftPromotionList");
  list.replaceChildren();
  const now = Date.now() / 1000;
  for (const entry of promotions.filter((promotion) => promotion.ends_at > now)) {
    const row = document.createElement("p");
    row.textContent = `${entry.label} · ${entry.offer_id} · ${new Date(entry.ends_at * 1000).toLocaleString()} `;
    const expire = document.createElement("button");
    expire.type = "button";
    expire.textContent = "End now";
    expire.addEventListener("click", async () => {
      if (!window.confirm("End this promotion for shoppers?")) return;
      try {
        await admin("gift-promotions", {offer_id: entry.offer_id, expire: true});
        await loadPromotions();
      } catch (error) { byId("giftPromotionStatus").textContent = error.message; }
    });
    row.append(expire);
    list.append(row);
  }
  if (!list.childElementCount) list.textContent = "No current or scheduled promotions.";
}

const showError = (error) => { byId("message").textContent = error.message; };
byId("sites").addEventListener("change", () => {
  if (!byId("sites").value) showView("configuration");
  select().catch(showError);
});
byId("refresh").addEventListener("click", () => analytics().catch(showError));
byId("reportDays").addEventListener("change", () => analytics().catch(showError));
setInterval(() => {
  if (byId("live").checked && !document.hidden) analytics().catch(showError);
}, 10000);
byId("loginForm").addEventListener("submit", (event) => {
  event.preventDefault();
  load().catch((error) => { byId("signInStatus").textContent = error.message; });
});
byId("signOut").addEventListener("click", () => {
  byId("adminToken").value = "";
  location.reload();
});
for (const button of document.querySelectorAll("[data-view]")) {
  button.addEventListener("click", () => showView(button.dataset.view));
}
byId("catalogCategory").addEventListener("change", renderCatalogSummary);
byId("catalogSearch").addEventListener("submit", (event) => { event.preventDefault(); loadCatalogItems(1); });
byId("catalogSearch").elements.namedItem("kind").addEventListener("change", () => loadCatalogItems(1));
byId("catalogPrevious").addEventListener("click", () => loadCatalogItems(catalogPage - 1));
byId("catalogNext").addEventListener("click", () => loadCatalogItems(catalogPage + 1));
byId("portfolio").addEventListener("toggle", () => {
  if (byId("portfolio").open && profile?.role === "operator") loadPortfolio().catch(showError);
});
byId("refreshPortfolio").addEventListener("click", () => loadPortfolio().catch(showError));
byId("copySnippet").addEventListener("click", async () => {
  if (!byId("snippet").value) return;
  try {
    await navigator.clipboard.writeText(byId("snippet").value);
    byId("message").textContent = `${byId("snippetLabel").textContent} copied.`;
  } catch { byId("snippet").select(); }
});
byId("makeConnection").addEventListener("click", async () => {
  const site = byId("sites").value;
  const result = byId("connectionResult");
  const start = byId("makeConnection");
  start.disabled = true;
  clearInterval(checkTimer);
  try {
    const response = await admin(`connection?site=${encodeURIComponent(site)}`, {
      product_path: byId("connectionPath").value.trim(),
    });
    if (byId("sites").value !== site) return;
    const link = byId("testConnectionLink");
    link.href = response.url;
    link.hidden = false;
    delete result.dataset.state;
    byId("ruleFromConnection").hidden = true;
    result.textContent = "Open the test link, then check the result. The link expires in 10 minutes.";
  } catch (error) { result.textContent = error.message; }
  finally { start.disabled = false; }
});
async function checkConnection(showUnstarted = true) {
  const site = byId("sites").value;
  if (!site) return;
  const result = byId("connectionResult");
  try {
    const response = await admin(`connection?site=${encodeURIComponent(site)}`);
    if (byId("sites").value !== site) return;
    if (response.status === "checked") {
      clearInterval(checkTimer);
      const bits = ["SDK connected", response.mount_found ? "Widget container found" : "Widget container missing",
        response.product_detected ? `Product detected${response.product_id ? ` · ${response.product_id}` : ""}` : "Product ID missing"];
      result.textContent = bits.join(" · ");
      result.dataset.state = response.mount_found && response.product_detected ? "passed" : "needs-attention";
      checkedProduct = response.product_id || "";
      byId("ruleFromConnection").hidden = !checkedProduct;
    } else {
      if (response.status !== "pending") clearInterval(checkTimer);
      if (response.status === "unstarted" && !showUnstarted) return;
      delete result.dataset.state;
      result.textContent = {pending: "Waiting for the test product page to load the SDK.",
        expired: "The test link expired. Create a new one.", unstarted: "Create a test link first."}[response.status];
    }
  } catch (error) { result.textContent = error.message; }
}
byId("checkConnection").addEventListener("click", () => checkConnection());
byId("testConnectionLink").addEventListener("click", () => {
  clearInterval(checkTimer);
  const until = Date.now() + 30000;
  checkTimer = setInterval(() => {
    if (Date.now() < until) checkConnection();
    else clearInterval(checkTimer);
  }, 2000);
});
byId("ruleFromConnection").addEventListener("click", () => {
  if (!checkedProduct) return;
  showView("configuration");
  let rule;
  try { rule = JSON.parse(field("rules").value)[checkedProduct]; } catch { /* The advanced editor may contain an unsaved edit. */ }
  byId("ruleProduct").value = checkedProduct;
  byId("ruleTitle").value = rule?.title || "";
  byId("ruleKeywords").value = rule?.keywords || "";
  byId("ruleTitle").focus();
});
byId("addRule").addEventListener("click", () => {
  try {
    const id = byId("ruleProduct").value.trim();
    if (!id) throw new Error("Enter a product ID or SKU.");
    const rules = JSON.parse(field("rules").value);
    field("rules").value = JSON.stringify({ ...rules, [id]: {title: byId("ruleTitle").value.trim(),
      keywords: byId("ruleKeywords").value.trim(), bundle: true} }, null, 2);
    renderRules();
    byId("message").textContent = "Rule added. Save settings to apply it.";
  } catch (error) { showError(error); }
});
field("rules").addEventListener("change", renderRules);
field("merchants").addEventListener("change", renderPartnerPicker);
field("default_rule_enabled").addEventListener("change", () => {
  byId("defaultRuleFields").hidden = !field("default_rule_enabled").checked;
});
byId("previewRule").addEventListener("click", async () => {
  const site = byId("sites").value;
  const product = byId("ruleProduct").value.trim();
  if (!site || !product) { byId("rulePreview").textContent = "Save the store and enter a product ID first."; return; }
  byId("rulePreview").textContent = "Loading offers…";
  try {
    const query = new URLSearchParams({site, product});
    const result = await admin(`preview?${query}`);
    byId("rulePreview").textContent = result.offers.length
      ? `${result.offers.length} offers from ${new Set(result.offers.map((offer) => offer.merchant_id)).size} catalogs. ${result.offers.slice(0, 4).map((item) => item.title).join(" · ")}`
      : "No offers. Check the saved rule, partner list and whether offers are enabled.";
    if (profile?.role === "operator") {
      const gifts = result.offers.filter((offer) => offer.gift_card);
      if (gifts.length) {
        const picker = document.createElement("select");
        picker.setAttribute("aria-label", "Gift card variant for a promotion");
        picker.append(new Option("Select a Giftcards variant", ""));
        for (const offer of gifts) {
          for (const variant of offer.variants) picker.append(new Option(`${offer.title} · ${variant.price} ${variant.currency}`, variant.id));
        }
        picker.addEventListener("change", () => {
          if (picker.value) {
            byId("giftPromotionForm").elements.namedItem("offer_id").value = picker.value;
            byId("giftPromotions").open = true;
            showView("partnerships");
          }
        });
        byId("rulePreview").append(picker);
      }
    }
  } catch (error) { byId("rulePreview").textContent = error.message; }
});
byId("giftPromotions").addEventListener("toggle", () => {
  if (byId("giftPromotions").open) loadPromotions().catch((error) => { byId("giftPromotionStatus").textContent = error.message; });
});
const refreshForm = byId("partnerRefreshForm");
function renderRefreshStatus(result) {
  const button = byId("startPartnerRefresh");
  button.disabled = !result.available || result.status === "running";
  const status = byId("partnerRefreshStatus");
  if (!result.available) status.textContent = "The Rakuten catalog worker is unavailable on this server.";
  else if (result.status === "idle") status.textContent = "";
  else if (result.status === "running") status.textContent = "Refreshing Rakuten data. You can use the rest of the console while this runs.";
  else if (result.status === "error") status.textContent = result.error;
  else {
    const unit = {products: "reported matches", creatives: "text links and banners", partnerships: "active advertisers"}[result.action];
    status.textContent = `${result.status === "partial" ? "Partial refresh" : "Refresh complete"} · ${result.count} ${unit}${result.pages ? ` · ${result.pages} pages` : ""}`;
  }
}
async function readRefreshStatus() {
  try {
    const result = await admin("partner-refresh");
    renderRefreshStatus(result);
    if (result.status === "running") {
      clearTimeout(refreshTimer);
      refreshTimer = setTimeout(readRefreshStatus, 3000);
    } else if (result.status === "complete" || result.status === "partial") {
      await loadPartnerCatalogs();
    }
  } catch (error) {
    byId("partnerRefreshStatus").textContent = error.message;
    byId("startPartnerRefresh").disabled = false;
  }
}
byId("partnerRefreshPanel").addEventListener("toggle", () => {
  if (byId("partnerRefreshPanel").open) readRefreshStatus();
});
refreshForm.elements.namedItem("action").addEventListener("change", (event) => {
  const partners = event.target.value === "partnerships";
  byId("refreshAdvertiser").hidden = partners;
  refreshForm.elements.namedItem("mid").disabled = partners;
});
refreshForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const body = Object.fromEntries(new FormData(refreshForm));
  refreshForm.elements.namedItem("token").value = "";
  if (body.action === "partnerships" && !window.confirm("Replace active Rakuten partnerships with those for this BuyGet channel token?")) return;
  event.submitter.disabled = true;
  try {
    renderRefreshStatus(await admin("partner-refresh", body));
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(readRefreshStatus, 3000);
  } catch (error) {
    byId("partnerRefreshStatus").textContent = error.message;
    event.submitter.disabled = false;
  }
});
byId("giftCandidateForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const candidateForm = event.currentTarget;
  const status = byId("giftCandidateStatus");
  const list = byId("giftCandidateList");
  try {
    event.submitter.disabled = true;
    list.replaceChildren();
    status.textContent = "Reading Rakuten coupon candidates…";
    const result = await admin("gift-promotion-candidates", Object.fromEntries(new FormData(candidateForm)));
    list.replaceChildren(...result.candidates.map((candidate) => {
      const row = document.createElement("div");
      const title = document.createElement("strong");
      title.textContent = candidate.description;
      const details = document.createElement("p");
      details.textContent = [candidate.code, candidate.restrictions, candidate.starts_at, candidate.ends_at].filter(Boolean).join(" · ");
      row.append(title, details);
      return row;
    }));
    status.textContent = result.candidates.length
      ? `${result.candidates.length} candidate promotions${result.more_pages ? " on the first page" : ""}. Confirm eligible cards and official terms before saving.`
      : "Rakuten returned no coupon candidates for this catalog.";
  } catch (error) { status.textContent = error.message; }
  finally {
    candidateForm.elements.namedItem("token").value = "";
    event.submitter.disabled = false;
  }
});
byId("giftPromotionForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const payload = Object.fromEntries(new FormData(event.currentTarget));
    payload.starts_at = new Date(payload.starts_at).toISOString();
    payload.ends_at = new Date(payload.ends_at).toISOString();
    await admin("gift-promotions", payload);
    event.currentTarget.reset();
    await loadPromotions();
    byId("giftPromotionStatus").textContent = "Promotion saved for this variant.";
  } catch (error) { byId("giftPromotionStatus").textContent = error.message; }
});
byId("issueKey").addEventListener("click", async () => {
  if (!window.confirm("Issue a merchant key and revoke any existing key for this store?")) return;
  try {
    const {merchant_key} = await admin("merchant-key", {site_id: byId("sites").value});
    byId("issuedKey").value = merchant_key;
    byId("issuedKey").select();
  } catch (error) { showError(error); }
});
form.addEventListener("submit", async (event) => {
  event.preventDefault();
  event.submitter.disabled = true;
  try {
    const body = Object.fromEntries(new FormData(form));
    body.site_id = field("site_id").value;
    body.merchants = (body.merchants || "").split(",").map((mid) => mid.trim()).filter(Boolean);
    body.rules = JSON.parse(body.rules);
    body.default_rule = field("default_rule_enabled").checked
      ? {title: field("default_rule_title").value.trim(), keywords: field("default_rule_keywords").value.trim(), bundle: true}
      : null;
    delete body.default_rule_enabled;
    delete body.default_rule_title;
    delete body.default_rule_keywords;
    body.enabled = field("enabled").checked;
    body.preview = field("preview").checked;
    if (profile?.role === "merchant") {
      body.merchant_paused = field("merchant_paused").checked;
      body.disabled_partners = [...byId("merchantCatalogs").querySelectorAll("input:not(:checked)")].map((input) => input.value);
    }
    const existing = sites.find((site) => site.site_id === body.site_id);
    if (profile?.role === "operator" && body.enabled && !body.preview
        && (!existing || existing.preview || !existing.enabled || existing.origin !== body.origin)
        && !window.confirm("Activate retailer links for this approved storefront placement?")) return;
    await admin("sites", body);
    await load(body.site_id);
    if (existing) showView("configuration");
    byId("message").textContent = "Settings saved.";
  } catch (error) {
    showError(error);
  } finally {
    event.submitter.disabled = false;
  }
});
load().catch(() => {});
