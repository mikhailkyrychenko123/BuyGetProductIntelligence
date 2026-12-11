"use strict";

const byId = (name) => document.getElementById(name);
const form = byId("settings");
const field = (name) => form.elements.namedItem(name);
const appRoot = new URL(".", document.currentScript.src);
const credentialStorageKey = "buyget.console.credential";
try { byId("adminToken").value = localStorage.getItem(credentialStorageKey) || ""; } catch { /* Storage may be disabled. */ }
let sites = [];
let profile;
let partnerCatalogs = [];
let checkedProduct = "";
let checkTimer;
let refreshTimer;
let catalogPartner;
let catalogPage = 1;
let catalogRequest = 0;
let catalogPartnerProfileRequest = 0;
function showView(view) {
  for (const panel of document.querySelectorAll("[data-panel]")) panel.hidden = panel.dataset.panel !== view;
  for (const button of document.querySelectorAll("[data-view]")) {
    if (button.dataset.view === view) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  if (view === "rakuten") loadRakutenWorkspace();
  if (view === "operator" && profile?.role === "operator") loadPortfolio().catch(showError);
  if (view === "activity" && byId("rakutenReportPanel").open) loadRakutenReport().catch(showError);
  if (view === "products") loadConnectedProducts().catch(showError);
  if (view === "network") loadStoreNetwork().catch(showError);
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

const pendingConsoleRequests = new Map();
function updateConsoleLoading() {
  const latest = [...pendingConsoleRequests.values()].at(-1);
  byId("buygetLoading").hidden = !latest;
  if (latest) byId("buygetLoadingText").textContent = latest;
}

async function admin(path, body, quiet = false) {
  const headers = {};
  const token = byId("adminToken").value.trim();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body) headers["Content-Type"] = "application/json";
  const key = Symbol();
  const section = path.split("?")[0];
  const labels = {"occasion-options": "Loading occasions…", "occasion-overview": "Loading occasion activity…",
    "occasion-suggestions": "Checking approved feeds…", analytics: "Loading analytics…", overview: "Loading store overview…",
    "connected-products": "Loading connected products…", "store-network": "Loading store introductions…",
    "rakuten-workspace": "Loading Rakuten partnerships…", connection: "Checking storefront connection…"};
  const timer = quiet ? undefined : setTimeout(() => {
    pendingConsoleRequests.set(key, body ? "Applying your changes…" : labels[section] || "Loading workspace…");
    updateConsoleLoading();
  }, 180);
  try {
    const response = await fetch(new URL(`admin/${path}`, appRoot), {method: body ? "POST" : "GET", headers, body: body && JSON.stringify(body)});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error);
    return result;
  } finally {
    clearTimeout(timer);
    pendingConsoleRequests.delete(key);
    updateConsoleLoading();
  }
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

function analyticsGroup(label, content, expanded) {
  const block = document.createElement("details");
  block.className = "analytics-section";
  block.open = expanded.has(label);
  const heading = document.createElement("summary");
  heading.textContent = label;
  const wrapper = document.createElement("div");
  wrapper.className = "analytics-table";
  wrapper.append(content);
  block.append(heading, wrapper);
  return block;
}

let analyticsRequest = 0;
let eventRequest = 0;
let eventPage = 1;
let eventFilter = "";
let eventSnapshot = "";
async function loadRecentEvents(page = eventPage, refresh = false) {
  const log = byId("recentEvents");
  if (!log.open) return;
  const id = byId("sites").value;
  const days = byId("reportDays").value;
  const size = byId("eventPageSize").value;
  const filter = JSON.stringify([id, days, size]);
  const rows = byId("recentEventRows");
  const status = byId("eventPageStatus");
  const previous = byId("previousEvents");
  const next = byId("nextEvents");
  if (filter !== eventFilter) {
    eventFilter = filter;
    page = 1;
    eventPage = 1;
    eventSnapshot = "";
    rows.replaceChildren();
    status.textContent = "";
  }
  if (!id) {
    previous.disabled = next.disabled = true;
    return;
  }
  if (refresh && page === 1) eventSnapshot = "";
  const request = ++eventRequest;
  const params = new URLSearchParams({site: id, days, size, page});
  if (eventSnapshot) params.set("snapshot", eventSnapshot);
  previous.disabled = next.disabled = true;
  try {
    const result = await admin(`analytics-events?${params}`);
    if (request !== eventRequest || !log.open || byId("sites").value !== id || byId("reportDays").value !== days) return;
    eventSnapshot = String(result.snapshot);
    eventPage = result.page;
    rows.replaceChildren();
    if (result.total) {
      rows.append(table(["Time", "Event", "Product", "Source"], result.rows.map((row) => [
        new Date(row.received_at * 1000).toLocaleString("en-US"),
        actionLabels[row.action] || eventLabels[row.event_type] || row.event_type,
        row.product_id || "—", row.source === "server" ? "Server" : "Browser",
      ])));
    }
    status.textContent = result.total ? `Page ${eventPage} of ${result.pages} · ${result.total} events` : "No events in this period.";
    previous.disabled = eventPage <= 1;
    next.disabled = eventPage >= result.pages;
  } catch (error) {
    if (request !== eventRequest) return;
    status.textContent = error.message;
    previous.disabled = eventPage <= 1;
  }
}
byId("recentEvents").addEventListener("toggle", () => loadRecentEvents(eventPage, true));
byId("previousEvents").addEventListener("click", () => loadRecentEvents(eventPage - 1));
byId("nextEvents").addEventListener("click", () => loadRecentEvents(eventPage + 1));
byId("eventPageSize").addEventListener("change", () => loadRecentEvents(1, true));

async function analytics() {
  const request = ++analyticsRequest;
  const id = byId("sites").value;
  const days = byId("reportDays").value;
  const output = byId("analytics");
  if (output.dataset.report !== JSON.stringify([id, days])) output.replaceChildren();
  if (!id) {
    byId("recentEvents").hidden = true;
    return;
  }
  byId("recentEvents").hidden = false;
  if (eventPage === 1 || eventFilter !== JSON.stringify([id, days, byId("eventPageSize").value])) loadRecentEvents(eventPage, true);
  if (byId("bundleInsights").open && !bundleDemo) loadBundleInsights().catch(showError);
  const {events, products, offers, engagement, actions, scenarios, activity, stages, relationships = []} = await admin(`analytics?site=${encodeURIComponent(id)}&days=${days}`);
  if (request !== analyticsRequest || byId("sites").value !== id || byId("reportDays").value !== days) return;
  const expanded = new Set([...output.querySelectorAll("details[open] > summary")].map((heading) => heading.textContent));
  const chartMetric = byId("dailyActivityMetric")?.value || "views";
  output.dataset.report = JSON.stringify([id, days]);
  if (!events.length) {
    output.textContent = "No activity in this reporting window.";
    return;
  }
  const totals = Object.fromEntries(events.map((row) => [row.event_type, row.events]));
  const summary = document.createElement("div");
  summary.className = "analytics-kpis";
  for (const [label, value] of [["Sessions", engagement.sessions], ["Product views", totals.product_viewed],
    ["Partner clicks", totals.offer_clicked], ["Confirmed orders", totals.purchase_completed]]) {
    const card = document.createElement("div");
    const total = document.createElement("strong");
    total.textContent = (value ?? 0).toLocaleString("en-US");
    card.append(total, document.createTextNode(label));
    summary.append(card);
  }
  const engagementNote = document.createElement("p");
  engagementNote.textContent = `${engagement.active_seconds.toLocaleString("en-US")} seconds engaged · ${engagement.full_scroll_sessions} sessions reached the bottom`;
  output.replaceChildren(summary, engagementNote);
  const series = document.createElement("select");
  series.id = "dailyActivityMetric";
  for (const [label, key] of [["Product views", "views"], ["Partner clicks", "clicks"], ["Saves", "saves"], ["Cart adds", "cart_adds"], ["Confirmed orders", "purchases"]]) {
    series.add(new Option(label, key));
  }
  series.value = chartMetric;
  const label = document.createElement("label");
  label.append("Daily activity (UTC)", series);
  const chart = document.createElement("div");
  chart.className = "analytics-chart";
  const draw = () => chart.replaceChildren(metricChart(activity, "day", series.value));
  series.addEventListener("change", draw);
  draw();
  output.append(label, chart, analyticsGroup("Daily totals", table(["Day", "Views", "Clicks", "Saves", "Cart adds", "Orders"],
    activity.map((row) => [row.day, row.views, row.clicks, row.saves, row.cart_adds, row.purchases])), expanded));
  const stagesTable = table(["Activity", "Sessions"], [["Saw widget", stages.widget], ["Saved an item", stages.saved],
    ["Used store cart", stages.native_cart], ["Started checkout", stages.checkout], ["Purchased", stages.purchased]]);
  output.append(analyticsGroup("Sessions by activity", stagesTable, expanded));
  const groups = [
    ["Product performance", ["Product", "Views", "Cart adds", "Partner clicks", "Offer saves", "Orders", "Units"],
      products.map((row) => [row.product_id, row.views, row.adds, row.clicks, row.saves, row.orders, row.units])],
    ["Partner offer performance", ["Product", "Offer", "Impressions", "Clicks", "Saves"],
      offers.map((row) => [row.product_id, row.offer_id, row.impressions, row.clicks, row.saves])],
    ["Shopping occasions", ["Scenario", "Selections", "Impressions", "Saves", "Clicks"],
      scenarios.map((row) => [row.scenario, row.selections, row.impressions, row.saves, row.clicks])],
    ["Product interactions", ["Interaction", "Events"], actions.map((row) => [actionLabels[row.action] || row.action, row.events])],
    ["Event totals", ["Event", "Events", "Sessions"], events.map((row) => [eventLabels[row.event_type] || row.event_type, row.events, row.sessions])],
  ];
  for (const [title, columns, rows] of groups) {
    if (rows.length) output.append(analyticsGroup(title, table(columns, rows), expanded));
  }
  const stageNames = {product_viewed: "Viewed in one session", product_added_to_cart: "Added in one session", purchase_completed: "Purchased in one order"};
  if (relationships.length) output.append(analyticsGroup("Products shoppers interact with together",
    table(["Product A", "Product B", "Relationship", "Sessions or orders"], relationships.map((row) => [
      row.first_product, row.second_product, stageNames[row.stage], row.samples,
    ])), expanded));
}

function updateStoreMode(site) {
  const mode = byId("storeMode");
  mode.hidden = !site;
  mode.disabled = profile?.role !== "operator";
  if (site) {
    const state = site.operator_paused || site.merchant_paused || !site.enabled ? "paused" : site.preview ? "preview" : "live";
    mode.dataset.state = state;
    mode.textContent = {paused: "Widget paused", preview: "Test mode", live: "Published"}[state];
  }
}

async function select() {
  clearInterval(checkTimer);
  const site = sites.find((record) => record.site_id === byId("sites").value);
  if (document.querySelector('[data-view="rakuten"][aria-current="page"]')) loadRakutenWorkspace();
  updateStoreMode(site);
  byId("deleteStore").hidden = !site || site.site_id === "local-demo" || profile?.role !== "operator";
  form.reset();
  loadWidgetAppearance(site?.widget_appearance || {});
  const savedOccasions = site?.selected_scenarios;
  selectedOccasions = Array.isArray(savedOccasions) ? new Set(savedOccasions)
    : site && occasionLibrary ? new Set(occasionLibrary.legacy_defaults) : null;
  byId("occasionStatus").textContent = "";
  renderOccasionPicker();
  byId("rulePreview").textContent = "";
  byId("ruleProduct").value = "";
  byId("ruleTitle").value = "";
  byId("ruleKeywords").value = "";
  byId("installHelp").textContent = "";
  byId("connectionPanel").hidden = !site || usesProductPageSetup(site);
  byId("addFirstProduct").hidden = !usesProductPageSetup(site);
  selectProductPageRows(site).catch(showError);
  byId("connectionPath").value = site?.site_id === "local-demo" ? new URL("demo", appRoot).pathname : "";
  byId("connectionResult").textContent = "";
  delete byId("connectionResult").dataset.state;
  byId("ruleFromConnection").hidden = true;
  checkedProduct = "";
  byId("testConnectionLink").hidden = true;
  byId("issuedKey").value = "";
  byId("snippet").value = "";
  byId("wooInstall").hidden = site?.platform !== "woocommerce";
  if (document.querySelector('[data-view="products"][aria-current="page"]')) loadConnectedProducts().catch(showError);
  if (document.querySelector('[data-view="network"][aria-current="page"]')) loadStoreNetwork().catch(showError);
  byId("snippetLabel").textContent = site?.platform === "woocommerce" ? "Connection values" : "Installation code";
  byId("copySnippet").textContent = site?.platform === "woocommerce" ? "Copy connection values" : "Copy installation code";
  byId("affiliateModeHelp").hidden = profile?.role === "merchant";
  byId("merchantKeyPanel").hidden = profile?.role !== "operator" || !site;
  if (site) {
    for (const name of ["site_id", "origin", "platform", "mount", "limit"]) field(name).value = site[name];
    field("enabled").checked = site.enabled;
    field("preview").checked = site.preview === true;
    field("merchant_paused").checked = site.merchant_paused === true;
    field("analytics_enabled").checked = site.analytics_enabled !== false;
    field("layout").value = site.layout || "carousel";
    field("offer_columns").value = String(site.offer_columns || 0);
    field("market").value = site.market || "";
    field("scenarios_enabled").checked = site.scenarios_enabled !== false;
    field("saved_panel").value = site.saved_panel || "auto";
    field("merchants").value = site.merchants.join(", ");
    field("rules").value = JSON.stringify(site.rules, null, 2);
    field("default_rule_enabled").checked = Boolean(site.default_rule);
    field("default_rule_title").value = site.default_rule?.title || "";
    field("default_rule_keywords").value = site.default_rule?.keywords || "";
    const container = site.mount.match(/^([.#])([A-Za-z][A-Za-z0-9_-]*)$/);
    const markup = container ? `<div ${container[1] === "#" ? "id" : "class"}="${container[2]}"></div>\n` : "";
    byId("snippet").value = site.platform === "woocommerce"
      ? `BuyGet server URL: ${appRoot.href.replace(/\/$/, "")}\nSite ID: ${site.site_id}`
      : `<div data-buyget-product-id="PRODUCT_ID" data-buyget-product-title="PRODUCT_TITLE"\n     data-buyget-product-image="IMAGE_URL" data-buyget-product-price="PRICE" data-buyget-product-currency="CURRENCY"\n     data-buyget-checkout-url="/checkout"></div>\n${markup}<script src="${new URL("sdk.js", appRoot)}" data-site="${site.site_id}" defer></script>`;
    if (site.platform === "shopify") {
      byId("snippet").value = `{% if product != blank %}
<div data-buyget-product-id="{{ product.id }}"
     data-buyget-product-title="{{ product.title | escape }}"
     data-buyget-product-url="{{ product.url | escape }}"
     data-buyget-product-price="{{ product.selected_or_first_available_variant.price | divided_by: 100.0 }}"
     data-buyget-product-currency="{{ cart.currency.iso_code | default: shop.currency | escape }}"
     {% if product.featured_image %}data-buyget-product-image="{{ product.featured_image | image_url: width: 720 | escape }}"{% endif %}></div>
${markup}<script src="${new URL("sdk.js", appRoot)}" data-site="${site.site_id}" defer></script>
{% endif %}`;
    }
    byId("installHelp").textContent = site.platform === "woocommerce"
      ? `In WordPress → Settings → BuyGet Intelligence, enter ${appRoot.href} and store ID ${site.site_id}.`
      : site.platform === "shopify" ? "Add the code once per product template. Shopify fills in the current product data automatically."
      : `BuyGet displays offers inside ${site.mount}. Place that container exactly where the block should appear and use the current product’s values on every page.`;
    if (profile?.role === "merchant") await loadMerchantCatalogs(site.site_id);
  }
  byId("defaultRuleFields").hidden = !field("default_rule_enabled").checked;
  if (profile?.role === "operator") renderPartnerPicker();
  renderRules();
  renderStorefrontPreview();
  await Promise.all([analytics(), site && !usesProductPageSetup(site) && checkConnection(false)]);
}

async function load(id) {
  profile = await admin("profile");
  try { localStorage.setItem(credentialStorageKey, byId("adminToken").value.trim()); } catch { /* Keep the current page session. */ }
  if (!occasionLibrary) occasionLibrary = await admin("occasion-options");
  const merchant = profile.role === "merchant";
  byId("operatorSecurity").hidden = merchant;
  byId("giftPromotions").hidden = true;
  byId("merchantCatalogPanel").hidden = !merchant;
  byId("operatorView").hidden = merchant;
  byId("partnersView").hidden = merchant;
  byId("workspaceTitle").textContent = merchant ? "Store workspace" : "Operator workspace";
  byId("workspaceTitle").closest(".console-hero").classList.toggle("operator-banner", !merchant);
  byId("workspaceDescription").textContent = merchant
    ? "Manage your storefront connection, product rules, and shopper activity."
    : "Manage storefronts, partner catalogs, and affiliate offer availability.";
  byId("signInStatus").textContent = "";
  for (const name of ["site_id", "origin", "platform", "enabled", "preview", "merchants", "server_key"]) {
    field(name).disabled = merchant;
  }
  sites = await admin("sites");
  const storeOptions = sites.map(({site_id, origin}) => {
    let domain = "";
    try { domain = new URL(origin).hostname; }
    catch { /* Older records may not have a valid storefront URL. */ }
    return new Option(domain ? `${domain} · ${site_id}` : site_id, site_id);
  });
  byId("sites").replaceChildren(...(merchant ? [] : [new Option("New store", "")]), ...storeOptions);
  byId("sites").value = id || sites[0]?.site_id || "";
  await select();
  document.body.classList.add("workspace-open");
  byId("workspace").hidden = false;
  byId("loginForm").hidden = true;
  byId("registration").hidden = true;
  byId("signOut").hidden = false;
  showView(!merchant && !byId("sites").value ? "configuration" : "installation");
  if (merchant) {
    byId("portfolioStores").replaceChildren();
    byId("partnerPicker").textContent = "Partners are managed by your BuyGet operator.";
    return;
  }
  await loadPartnerCatalogs();
}

let occasionLibrary;
let selectedOccasions;
function renderOccasionPicker() {
  if (!occasionLibrary) return;
  const selected = selectedOccasions || new Set(occasionLibrary.defaults);
  const valid = new Set(occasionLibrary.options.filter((entry) => entry.enabled !== false).map((entry) => entry.id));
  const activeCount = [...selected].filter((key) => valid.has(key)).length;
  const search = byId("occasionSearch").value.trim().toLowerCase();
  byId("occasionCount").textContent = `(${activeCount}/${occasionLibrary.limit})`;
  const items = occasionLibrary.options.filter((entry) => entry.label.toLowerCase().includes(search)).map((entry) => {
    const label = document.createElement("label");
    label.className = "check";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.checked = entry.enabled !== false && selected.has(entry.id);
    input.disabled = entry.enabled === false || (!input.checked && activeCount >= occasionLibrary.limit);
    input.addEventListener("change", () => {
      if (input.checked) selected.add(entry.id);
      else selected.delete(entry.id);
      selectedOccasions = selected;
      renderOccasionPicker();
      [...byId("occasionOptions").querySelectorAll("input")].find((choice) => choice.value === entry.id)?.focus();
    });
    input.value = entry.id;
    label.append(input, entry.enabled === false ? `${entry.label} · Hidden globally` : entry.label);
    return label;
  });
  byId("occasionOptions").replaceChildren(...items);
  byId("occasionSuggest").disabled = !byId("sites").value;
}
byId("occasionSearch").addEventListener("input", renderOccasionPicker);
byId("occasionDefaults").addEventListener("click", () => {
  selectedOccasions = null;
  renderOccasionPicker();
  byId("occasionStatus").textContent = "Defaults restored in this draft. Save to apply.";
});
byId("occasionSuggest").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  const site = byId("sites").value;
  const output = byId("occasionStatus");
  button.disabled = true;
  try {
    const data = await admin(`occasion-suggestions?site=${encodeURIComponent(site)}`);
    if (site !== byId("sites").value) return;
    if (!data.suggested.length) {
      output.textContent = "No matching occasions in the approved feeds. Your selection was kept.";
      return;
    }
    selectedOccasions = new Set(data.suggested);
    byId("occasionSearch").value = "";
    renderOccasionPicker();
    output.textContent = `${data.suggested.length} suggested occasions in this draft. Save to apply.`;
  } catch (error) { if (site === byId("sites").value) output.textContent = error.message; }
  finally { button.disabled = !byId("sites").value; }
});
let occasionOverviewData = [];
let defaultOccasionDraft;
function renderOccasionDefaults() {
  if (!occasionLibrary) return;
  const selected = defaultOccasionDraft || new Set(occasionLibrary.defaults);
  const options = occasionLibrary.options.filter((row) => row.enabled !== false);
  const valid = new Set(options.map((row) => row.id));
  for (const key of selected) if (!valid.has(key)) selected.delete(key);
  const output = byId("occasionDefaultOptions");
  output.replaceChildren(...options.map((row) => {
    const label = document.createElement("label");
    label.className = "check";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.value = row.id;
    input.checked = selected.has(row.id);
    input.disabled = !input.checked && selected.size >= occasionLibrary.limit;
    input.addEventListener("change", () => {
      if (input.checked) selected.add(row.id);
      else selected.delete(row.id);
      defaultOccasionDraft = selected;
      renderOccasionDefaults();
      [...output.querySelectorAll("input")].find((choice) => choice.value === row.id)?.focus();
    });
    label.append(input, row.label);
    return label;
  }));
  defaultOccasionDraft = selected;
  const save = byId("occasionDefaultSave");
  save.disabled = selected.size !== occasionLibrary.limit;
  save.textContent = `Save starter set (${selected.size}/${occasionLibrary.limit})`;
}
byId("occasionDefaultEditor").addEventListener("toggle", (event) => {
  if (event.currentTarget.open) renderOccasionDefaults();
});
byId("occasionDefaultSave").addEventListener("click", async () => {
  const button = byId("occasionDefaultSave");
  const status = byId("occasionDefaultStatus");
  button.disabled = true;
  try {
    await admin("occasion-defaults", {selection: [...defaultOccasionDraft]});
    occasionLibrary = await admin("occasion-options");
    occasionOverviewData = await admin("occasion-overview");
    defaultOccasionDraft = null;
    renderOccasionOverview();
    renderOccasionPicker();
    status.textContent = "Starter set saved for new stores.";
  } catch (error) { status.textContent = error.message; }
  finally { renderOccasionDefaults(); }
});
byId("occasionCreateForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const action = event.submitter.value;
  const data = Object.fromEntries(new FormData(form));
  const site = byId("sites").value;
  const status = byId("occasionDraftStatus");
  const output = byId("occasionDraftMatches");
  for (const button of form.querySelectorAll("button")) button.disabled = true;
  try {
    const result = await admin(`occasion-draft?site=${encodeURIComponent(site)}`, {
      ...data, action, terms: data.terms.split(/\r?\n/).map((term) => term.trim()).filter(Boolean),
    });
    output.replaceChildren();
    if (action === "create") {
      status.textContent = "Occasion created. It can now be selected in store settings or in the starter set.";
      form.reset();
      occasionLibrary = await admin("occasion-options");
      occasionOverviewData = await admin("occasion-overview");
      renderOccasionOverview();
      renderOccasionPicker();
      if (byId("occasionDefaultEditor").open) renderOccasionDefaults();
      return;
    }
    status.textContent = result.offers.length ? `${result.offers.length} sample matches · ${result.site}`
      : `No matching products in the approved feeds for ${result.site}.`;
    for (const offer of result.offers) {
      const row = document.createElement("article");
      const title = document.createElement("strong");
      title.textContent = offer.title;
      const detail = document.createElement("p");
      detail.textContent = [offer.merchant, offer.price && `${offer.price} ${offer.currency}`].filter(Boolean).join(" · ");
      row.append(title, detail);
      output.append(row);
    }
  } catch (error) { status.textContent = error.message; }
  finally { for (const button of form.querySelectorAll("button")) button.disabled = false; }
});
function renderOccasionOverview() {
  const output = byId("occasionOverviewRows");
  const query = byId("occasionOverviewSearch").value.trim().toLowerCase();
  const rows = occasionOverviewData.filter((row) => `${row.id} ${row.label}`.toLowerCase().includes(query));
  const view = table(["Occasion", "Available to stores", "Default", "Stores selecting it", "Impressions", "Saves", "Clicks", "Action"],
    rows.map((row) => ["", "", row.default ? "Yes" : "—", row.stores, row.impressions, row.saves, row.clicks, ""]));
  rows.forEach((row, index) => {
    const cells = view.tBodies[0].rows[index].cells;
    const title = document.createElement("input");
    title.value = row.label;
    title.maxLength = 80;
    title.setAttribute("aria-label", `Name for ${row.label}`);
    const enabled = document.createElement("input");
    enabled.type = "checkbox";
    enabled.checked = row.enabled;
    enabled.setAttribute("aria-label", `Make ${row.label} available to stores`);
    cells[0].append(title);
    cells[1].append(enabled);
    const status = document.createElement("small");
    status.setAttribute("role", "status");
    const save = operatorButton("Save occasion", async () => {
      try {
        if (row.enabled && !enabled.checked && !confirm("Hide this occasion for all stores?")) return;
        await admin("occasion-control", {id: row.id, label: title.value, enabled: enabled.checked});
        row.label = title.value.trim();
        row.enabled = enabled.checked;
        status.textContent = "Saved.";
        occasionLibrary = await admin("occasion-options");
        renderOccasionPicker();
        if (byId("occasionDefaultEditor").open) renderOccasionDefaults();
      } catch (error) { status.textContent = error.message; }
    });
    cells[7].append(save, status);
  });
  output.replaceChildren(view);
}
byId("occasionOverviewSearch").addEventListener("input", renderOccasionOverview);
byId("occasionOverview").addEventListener("toggle", async (event) => {
  if (!event.currentTarget.open) return;
  const output = byId("occasionOverviewRows");
  try {
    occasionOverviewData = await admin("occasion-overview");
    renderOccasionOverview();
  } catch (error) { output.textContent = error.message; }
});

const widgetAppearanceInputs = [...document.querySelectorAll("[data-widget-style]")];
function loadWidgetAppearance(value) {
  for (const input of widgetAppearanceInputs) input.value = value[input.dataset.widgetStyle] ?? input.defaultValue;
  byId("useWidgetAppearance").checked = Object.keys(value).length > 0;
  byId("transparentWidgetBackground").checked = !value.background;
  byId("widgetAppearanceFields").disabled = !byId("useWidgetAppearance").checked;
}
function widgetAppearance() {
  if (!byId("useWidgetAppearance").checked) return {};
  return Object.fromEntries(widgetAppearanceInputs
    .filter(input => input.value && (input.dataset.widgetStyle !== "background" || !byId("transparentWidgetBackground").checked))
    .map(input => [input.dataset.widgetStyle, input.type === "number" ? Number(input.value) : input.value]));
}
function renderStorefrontPreview() {
  const preview = byId("storefrontPreview");
  const appearance = widgetAppearance();
  for (const input of widgetAppearanceInputs) {
    const key = input.dataset.widgetStyle;
    const variable = "--buyget-style-" + key.replaceAll("_", "-");
    if (appearance[key] == null) preview.style.removeProperty(variable);
    else preview.style.setProperty(variable, input.type === "number" ? appearance[key] + "px" : appearance[key]);
  }
  const layout = field("layout").value;
  const columns = Number(field("offer_columns").value) || (field("platform").value === "shopify" ? 2 : 4);
  const configurable = layout === "carousel" || layout === "bundle";
  byId("offerColumnsField").hidden = !configurable;
  byId("offerColumnsHelp").hidden = !configurable;
  byId("previewLinksHelp").hidden = !field("preview").checked;
  preview.style.setProperty("--preview-columns", String(columns));
  [...preview.querySelectorAll(".preview-items > span")].forEach((item, index) => {
    item.hidden = layout === "carousel" && index >= (preview.dataset.device === "mobile" ? Math.min(2, columns) : columns);
  });
  const scenario = field("scenarios_enabled").checked;
  const saved = field("saved_panel").value;
  const mobile = preview.dataset.device === "mobile";
  const labels = {carousel: `Carousel · up to ${columns} per slide`, comparison: "Compact comparison · 2 per page",
    bundle: "Complete the set", strip: "Style it with · 2 picks"};
  preview.dataset.layout = layout;
  byId("previewOfferLabel").textContent = labels[layout] || labels.carousel;
  byId("previewOccasion").hidden = !scenario;
  byId("previewDrawer").hidden = saved !== "auto" || mobile;
  byId("previewSavedTab").hidden = saved === "off" || (saved === "auto" && !mobile);
  const explanation = saved === "off" ? "Saved finds is hidden."
    : saved === "manual" || mobile ? "Shoppers open Saved finds from the tab."
    : "Saved finds can open once after a save when there is room beside the purchase button.";
  byId("previewDescription").textContent = `${labels[layout] || labels.carousel}. ${scenario ? "Occasion menu visible." : "Occasion menu hidden."} ${explanation}`;
}
for (const name of ["layout", "offer_columns", "platform", "preview", "scenarios_enabled", "saved_panel"]) field(name).addEventListener("change", renderStorefrontPreview);
byId("useWidgetAppearance").addEventListener("change", (event) => {
  byId("widgetAppearanceFields").disabled = !event.currentTarget.checked;
  renderStorefrontPreview();
});
byId("widgetAppearanceFields").addEventListener("input", renderStorefrontPreview);
byId("resetWidgetAppearance").addEventListener("click", () => {
  loadWidgetAppearance({});
  renderStorefrontPreview();
  byId("useWidgetAppearance").focus();
});
for (const button of document.querySelectorAll("[data-preview-device]")) {
  button.addEventListener("click", () => {
    byId("storefrontPreview").dataset.device = button.dataset.previewDevice;
    for (const choice of document.querySelectorAll("[data-preview-device]")) choice.setAttribute("aria-pressed", String(choice === button));
    renderStorefrontPreview();
  });
}

let bundleDemo = false;
const sampleBundles = [
  {product_id: "Black hoodie", offer_id: "Ribbed beanie", impressions: 92, saves: 22, paired_cart: 13},
  {product_id: "Black hoodie", offer_id: "Crew socks", impressions: 76, saves: 17, paired_cart: 9},
  {product_id: "Black hoodie", offer_id: "Cinema gift card", impressions: 68, saves: 11, paired_cart: 6},
];
async function loadBundleInsights() {
  const site = byId("sites").value;
  const days = byId("reportDays").value;
  const output = byId("bundleInsightRows");
  const demo = bundleDemo;
  if (!site && !demo) { output.textContent = "Select a store."; return; }
  const rows = demo ? sampleBundles : await admin(`bundle-insights?site=${encodeURIComponent(site)}&days=${days}`);
  if (site !== byId("sites").value || days !== byId("reportDays").value || demo !== bundleDemo) return;
  const matching = rows.filter((row) => row.impressions >= 30 && row.paired_cart >= 5).slice(0, 3);
  const hint = document.createElement("p");
  hint.textContent = demo ? "Example only · these figures are illustrative." : "Cart matches are sessions with a partner save and an add to the store cart for the original product.";
  output.replaceChildren(hint);
  if (rows.length) output.append(table(["Store product", "Partner offer", "Seen sessions", "Saved sessions", "Matched cart sessions"],
    rows.map((row) => [row.product_title || row.product_id, row.offer_title || row.offer_id, row.impressions, row.saves, row.paired_cart])));
  const suggestions = document.createElement("ol");
  matching.forEach((row, index) => {
    const item = document.createElement("li");
    const action = ["Try a prominent position", "Keep visible as a second option", "Trial it in a themed selection"][index];
    item.textContent = `${action} for ${row.offer_title || row.offer_id} alongside ${row.product_title || row.product_id} · ${row.paired_cart} matching cart sessions.`;
    suggestions.append(item);
  });
  if (matching.length) output.append(suggestions);
  else output.append(document.createTextNode("Suggestions will appear once a pair has enough sessions."));
}
byId("bundleInsights").addEventListener("toggle", (event) => {
  if (event.currentTarget.open) loadBundleInsights().catch(showError);
});
byId("bundleDemo").addEventListener("click", (event) => {
  bundleDemo = !bundleDemo;
  event.currentTarget.textContent = bundleDemo ? "Back to store data" : "Show example data";
  loadBundleInsights().catch(showError);
});

const networkEndpoint = (site) => `store-network?site=${encodeURIComponent(site)}`;
let networkRead = 0;
async function loadStoreNetwork() {
  const site = byId("sites").value;
  const request = ++networkRead;
  const matches = byId("networkMatches");
  const inbox = byId("networkInbox");
  const status = byId("networkStatus");
  matches.replaceChildren();
  inbox.replaceChildren();
  if (!site) { status.textContent = "Select a saved store."; return; }
  const data = await admin(networkEndpoint(site));
  if (request !== networkRead || site !== byId("sites").value) return;
  const fields = byId("networkProfile").elements;
  fields.enabled.checked = Boolean(data.profile.enabled);
  for (const key of ["name", "market", "category"]) fields.namedItem(key).value = data.profile[key];
  status.textContent = data.profile.enabled ? "Your store accepts introductions." : "Opt in and add a store profile to see suggestions.";
  const run = async (body) => {
    try {
      const result = await admin(networkEndpoint(site), body);
      if (site !== byId("sites").value) return null;
      return result;
    } catch (error) { status.textContent = error.message; return null; }
  };
  function control(label, action) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = label;
    button.addEventListener("click", async () => {
      button.disabled = true;
      try { await action(); } finally { button.disabled = false; }
    });
    return button;
  }
  function box(parent, title, text) {
    const card = document.createElement("article");
    card.className = "rakuten-advertiser";
    const info = document.createElement("div");
    const name = document.createElement("strong");
    name.textContent = title;
    const detail = document.createElement("p");
    detail.textContent = text;
    info.append(name, detail);
    card.append(info);
    parent.append(card);
    return card;
  }
  function editor(card, label, limit) {
    const wrapper = document.createElement("label");
    const input = document.createElement("textarea");
    input.rows = 2;
    input.maxLength = limit;
    wrapper.append(label, input);
    card.append(wrapper);
    return input;
  }
  for (const row of data.requests) {
    const card = box(inbox, row.name, `${row.status} · ${row.note}`);
    if (row.incoming && row.status === "pending") {
      for (const action of ["accept", "decline"]) card.append(control(action === "accept" ? "Accept" : "Decline", async () => {
        if (await run({action, peer: row.peer})) await loadStoreNetwork();
      }));
    }
    if (row.status === "accepted") {
      const history = document.createElement("div");
      const display = (result) => {
        if (!result) return;
        history.replaceChildren(...result.messages.map((message) => {
          const line = document.createElement("p");
          line.textContent = `${message.sender === site ? "You" : row.name}: ${message.text}`;
          return line;
        }));
      };
      card.append(control("Open conversation", async () => display(await run({action: "messages", peer: row.peer}))), history);
      const text = editor(card, "Your message", 2000);
      card.append(control("Send message", async () => {
        const result = await run({action: "send", peer: row.peer, text: text.value});
        if (result) { display(result); text.value = ""; }
      }));
    }
  }
  const already = new Set(data.requests.map((row) => row.peer));
  for (const row of data.matches.filter((match) => !already.has(match.site))) {
    const card = box(matches, `${row.name} · ${row.strength}`, `${row.category} · ${row.market} · ${row.reasons.join(" · ")}`);
    const text = editor(card, "Introduce your store", 500);
    card.append(control("Request introduction", async () => {
      if (await run({action: "request", peer: row.site, text: text.value})) await loadStoreNetwork();
    }));
  }
  if (!inbox.childElementCount) inbox.textContent = "No introduction requests yet.";
  if (!matches.childElementCount) matches.textContent = "No new suggestions yet.";
}
byId("networkProfile").addEventListener("submit", async (event) => {
  event.preventDefault();
  const site = byId("sites").value;
  if (!site) return;
  const form = event.currentTarget;
  try {
    await admin(networkEndpoint(site), {...Object.fromEntries(new FormData(form)), action: "profile", enabled: form.elements.enabled.checked});
    if (site === byId("sites").value) await loadStoreNetwork();
  } catch (error) { byId("networkStatus").textContent = error.message; }
});

let productListRequest = 0;
let productListSite = "";
let productListRows = [];
let productListPage = 0;
function renderProductListPage() {
  const managed = usesProductPageSetup(selectedStore());
  const container = byId(managed ? "productPageRows" : "connectedProducts");
  const search = byId("connectedProductSearch").value.trim().toLowerCase();
  const size = Number(byId("connectedProductPageSize").value);
  const entries = [...container.querySelectorAll(":scope > [data-product-search]")];
  const matches = entries.filter(row => row.dataset.productSearch.includes(search));
  const pages = Math.ceil(matches.length / size);
  productListPage = Math.min(productListPage, Math.max(0, pages - 1));
  const start = productListPage * size;
  const visible = new Set(matches.slice(start, start + size));
  for (const row of entries) row.hidden = !visible.has(row);
  byId("connectedProductPagination").hidden = pages < 2;
  byId("connectedProductPrevious").disabled = productListPage === 0;
  byId("connectedProductNext").disabled = productListPage + 1 >= pages;
  byId("connectedProductCount").textContent = matches.length
    ? `${start + 1}–${Math.min(start + size, matches.length)} of ${matches.length}`
    : search ? "No matching products." : "";
}
function attachProductPreviews(site) {
  const endpoint = `connected-products?site=${encodeURIComponent(site)}`;
  const rows = productListSite === site ? productListRows : [];
  const byPath = new Map(rows.filter(product => product.url).map(product => [new URL(product.url).pathname.replace(/\/$/, "") || "/", product]));
  const byId = new Map(rows.map(product => [product.product_id, product]));
  for (const row of document.querySelectorAll("#productPageRows > [data-product-path]")) {
    const product = byPath.get(row.dataset.productPath) || byId.get(row.dataset.productId);
    const preview = row.querySelector(".product-page-preview");
    row.dataset.productSearch = [product?.title, product?.product_id, row.dataset.productPath].filter(Boolean).join(" ").toLowerCase();
    const key = product ? JSON.stringify(product) : "";
    if (preview.dataset.rendered !== key) {
      preview.dataset.rendered = key;
      preview.replaceChildren(...(product ? [connectedProductCard(product, site, endpoint, true)] : []));
    }
    preview.hidden = !product;
  }
  renderProductListPage();
}
async function loadConnectedProducts() {
  const site = byId("sites").value;
  const output = byId("connectedProducts");
  const request = ++productListRequest;
  const managed = usesProductPageSetup(selectedStore());
  output.hidden = managed;
  if (productListSite !== site) {
    productListSite = site;
    productListRows = [];
    productListPage = 0;
    byId("connectedProductSearch").value = "";
  }
  if (!managed) output.textContent = site ? "Loading products…" : "Select a saved store.";
  if (!site) { renderProductListPage(); return; }
  const endpoint = `connected-products?site=${encodeURIComponent(site)}`;
  const rows = await admin(endpoint);
  if (productListRequest !== request || byId("sites").value !== site) return;
  productListRows = rows;
  if (managed) {
    output.replaceChildren();
    attachProductPreviews(site);
  } else {
    output.replaceChildren(...rows.map(product => connectedProductCard(product, site, endpoint, false)));
    if (!rows.length) output.textContent = "Open a product page on the connected store to discover it.";
    renderProductListPage();
  }
}
function connectedProductCard(product, site, endpoint, managed) {
  const card = document.createElement("form");
  card.className = "connected-product";
  if (!managed) card.dataset.productSearch = [product.title, product.product_id, product.url].filter(Boolean).join(" ").toLowerCase();
  const image = document.createElement("img");
  image.alt = "";
  image.loading = "lazy";
  image.referrerPolicy = "no-referrer";
  const thumbnail = document.createElement("div");
  thumbnail.className = "connected-product-thumbnail";
  const fallback = document.createElement("span");
  fallback.textContent = "No image yet";
  fallback.hidden = Boolean(product.image);
  image.addEventListener("error", () => { image.hidden = true; fallback.hidden = false; });
  if (product.image) image.src = product.image;
  else image.hidden = true;
  thumbnail.append(image, fallback);
  const detail = document.createElement("div");
  const title = document.createElement(product.url ? "a" : "strong");
  title.textContent = product.title || product.product_id;
  if (product.url) {
    title.href = product.url;
    title.target = "_blank";
    title.rel = "noopener noreferrer";
  }
  const price = document.createElement("p");
  price.textContent = product.price ? [product.price, product.currency].filter(Boolean).join(" ") : "Price unavailable";
  detail.append(title, price);
  const controls = Object.fromEntries([["widget", "Show partner offers"], ["analytics", "Collect analytics"]].map(([key, label]) => {
    const wrapper = document.createElement("label");
    wrapper.className = "check";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.checked = Boolean(product[key]);
    wrapper.append(input, label);
    detail.append(wrapper);
    return [key, input];
  }));
  const button = document.createElement("button");
  button.textContent = "Save product settings";
  const summary = document.createElement("small");
  const reflect = () => {
    summary.textContent = `On this product: offers ${controls.widget.checked ? "on" : "off"} · analytics ${controls.analytics.checked ? "on" : "off"}`;
  };
  for (const input of Object.values(controls)) input.addEventListener("change", reflect);
  reflect();
  detail.append(summary);
  const status = document.createElement("p");
  status.setAttribute("role", "status");
  const actions = document.createElement("div");
  actions.className = "connected-product-actions";
  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "connected-product-remove";
  remove.textContent = "Remove product";
  remove.addEventListener("click", async () => {
    if (!window.confirm(`Remove ${title.textContent} from BuyGet?`)) return;
    remove.disabled = button.disabled = true;
    try {
      await admin(endpoint, {action: "remove", product_id: product.product_id});
      if (byId("sites").value !== site) return;
      if (customPageStore?.site_id === site) await selectProductPageRows(customPageStore);
      await loadConnectedProducts();
    } catch (error) { status.textContent = error.message; }
    finally { remove.disabled = button.disabled = false; }
  });
  actions.append(button);
  if (!managed) actions.append(remove);
  card.append(thumbnail, detail, actions, status);
  card.addEventListener("submit", async (event) => {
    event.preventDefault();
    button.disabled = true;
    try {
      await admin(endpoint, {product_id: product.product_id, widget: controls.widget.checked, analytics: controls.analytics.checked});
      status.textContent = "Saved.";
    } catch (error) { status.textContent = error.message; }
    finally { button.disabled = false; }
  });
  return card;
}
byId("connectedProductSearch").addEventListener("input", () => { productListPage = 0; renderProductListPage(); });
byId("connectedProductPageSize").addEventListener("change", () => { productListPage = 0; renderProductListPage(); });
byId("connectedProductPrevious").addEventListener("click", () => { productListPage -= 1; renderProductListPage(); });
byId("connectedProductNext").addEventListener("click", () => { productListPage += 1; renderProductListPage(); });
byId("refreshConnectedProducts").addEventListener("click", () => loadConnectedProducts().catch(showError));

let rakutenWorkspace;
let rakutenWorkspaceSite;
let rakutenRequest = 0;
let rakutenPage = 1;
const rakutenSite = () => byId("sites").value;
const rakutenEndpoint = (site) => `rakuten-workspace?site=${encodeURIComponent(site)}`;

async function loadRakutenWorkspace() {
  const request = ++rakutenRequest;
  const site = rakutenSite();
  const status = byId("rakutenWorkspaceStatus");
  const directoryStatus = byId("rakutenDirectoryStatus");
  const sameStore = Boolean(site && rakutenWorkspace && rakutenWorkspaceSite === site);
  if (!sameStore) {
    rakutenWorkspace = null;
    const feedback = byId("rakutenWorkspaceStatus");
    feedback.textContent = "";
    delete feedback.dataset.state;
    byId("rakutenActiveSource").textContent = site ? "Loading offer source…" : "Select a saved store first.";
    byId("sharedRakutenRows").replaceChildren();
    byId("useSharedRakuten").hidden = true;
    byId("rakutenWorkspaceRows").replaceChildren();
    byId("rakutenFeedStatus").textContent = "";
    byId("rakutenSwitch").disabled = true;
    byId("rakutenWorkspaceCount").textContent = "";
    byId("rakutenPrev").disabled = true;
    byId("rakutenNext").disabled = true;
    byId("rakutenPageLabel").textContent = "";
    byId("rakutenChannel").elements.sid.value = "";
    byId("rakutenChannel").elements.token.value = "";
  }
  byId("rakutenChannel").hidden = !site;
  directoryStatus.textContent = site ? (sameStore ? "Updating partnership statuses…" : "Loading advertisers…") : "Select a saved store first.";
  if (!site) return;
  try {
    const data = await admin(rakutenEndpoint(site));
    if (request !== rakutenRequest) return;
    rakutenWorkspace = data;
    rakutenWorkspaceSite = site;
    const market = byId("rakutenMarket");
    const selectedMarket = market.value;
    const markets = [...new Set(Object.values(data.directory).map((row) => row.market))].sort();
    market.replaceChildren(new Option("All markets", ""), ...markets.map((name) => new Option(name)));
    if (markets.includes(selectedMarket)) market.value = selectedMarket;
    const isOwn = data.offer_source === "own";
    const eligible = Object.keys(data.feeds).some((mid) => data.partners[mid]?.status === "active" && data.partners[mid]?.advertiser_status !== "inactive");
    byId("rakutenActiveSource").textContent = isOwn ? "Active source: Your Rakuten channel" : "Active source: Shared BuyGet feeds";
    byId("useSharedRakuten").hidden = !isOwn;
    byId("rakutenSwitch").disabled = isOwn || !data.sftp_configured || !eligible;
    byId("rakutenFeedStatus").textContent = data.sftp_configured
      ? "Your private feed catalog is connected. After import, you can review the switch to your own feeds here."
      : "Switching becomes available after a private SFTP catalog for this store and SID is connected and imported by the BuyGet operator.";
    if (!sameStore || !byId("rakutenChannel").elements.sid.value) byId("rakutenChannel").elements.sid.value = data.sid;
    const filter = byId("rakutenFilter");
    const hasRelationships = Boolean(data.sid) && (data.relationships_complete || Object.keys(data.partners).length > 0);
    for (const option of filter.options) {
      option.disabled = (["pending", "active"].includes(option.value) && !hasRelationships)
        || (option.value === "not-applied" && !data.relationships_complete);
    }
    if (filter.selectedOptions[0]?.disabled) filter.value = "all";
    byId("rakutenFilterHelp").textContent = hasRelationships
      ? "Directory filters are available. Partnership statuses reflect the last sync for this channel."
      : "Search, market and feed filters work without a token. Sync a channel to unlock Pending and Active filters.";
    directoryStatus.textContent = Object.keys(data.directory).length ? "" : "The advertiser directory is unavailable on this server.";
    renderRakutenWorkspace();
    renderSharedRakuten();
  } catch (error) {
    if (request === rakutenRequest) {
      status.textContent = error.message;
      directoryStatus.textContent = error.message;
    }
  }
}

function showRakutenSource(source) {
  byId("rakutenSharedSource").hidden = source !== "shared";
  byId("rakutenOwnSource").hidden = source !== "own";
  for (const button of document.querySelectorAll("[data-rakuten-source]")) {
    button.setAttribute("aria-pressed", String(button.dataset.rakutenSource === source));
  }
}
for (const button of document.querySelectorAll("[data-rakuten-source]")) {
  button.addEventListener("click", () => showRakutenSource(button.dataset.rakutenSource));
}
function renderSharedRakuten() {
  const output = byId("sharedRakutenRows");
  const query = byId("sharedRakutenSearch").value.trim().toLowerCase();
  const global = byId("sharedRakutenView").value === "shared";
  const feeds = (rakutenWorkspace?.[global ? "shared_feeds" : "connected_feeds"] || [])
    .filter((row) => `${row.name} ${row.mid}`.toLowerCase().includes(query));
  if (!feeds.length) { output.textContent = global ? "No shared feeds match." : "No active feeds match for this store."; return; }
  const list = table(["Advertiser", "MID", "Snapshot products", "Latest snapshot", "Status"], feeds.map(
    (row) => [row.name, row.mid, row.products, row.updated || "—", row.enabled && (!global || rakutenWorkspace.offer_source === "shared") ? "Connected"
      : !row.products ? "Feed not imported" : !row.eligible ? "Imported · verification required" : "Available"]
  ));
  const site = rakutenSite();
  feeds.forEach((feed, index) => {
    const row = list.tBodies[0].rows[index];
    const addAction = (cell, label, action) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = label;
      button.addEventListener("click", async () => {
        button.disabled = true;
        try {
          await admin(rakutenEndpoint(site), {action, mid: feed.mid});
          if (site !== rakutenSite()) return;
          await loadRakutenWorkspace();
          if (action === "shared-add" && profile?.role === "merchant") await loadMerchantCatalogs(site);
        } catch (error) {
          showError(error);
        } finally {
          button.disabled = false;
        }
      });
      cell.append(button);
    };
    if (!global || rakutenWorkspace.offer_source !== "shared" || !feed.eligible) return;
    if (feed.new) {
      row.cells[0].replaceChildren();
      addAction(row.cells[0], `${feed.name} · New`, "shared-seen");
      row.cells[0].firstChild.classList.add("new-shared-feed");
    }
    if (feed.products && !feed.enabled) addAction(row.cells[4], "Add feed", "shared-add");
  });
  const summary = document.createElement("p");
  summary.textContent = global ? `${feeds.length} partners · ${feeds.filter((feed) => feed.products > 0).length} imported feeds`
    : `${feeds.length} active feeds · ${rakutenWorkspace.offer_source === "own" ? "Your Rakuten channel" : "Shared BuyGet feeds"}`;
  output.replaceChildren(summary, list);
}
byId("sharedRakutenSearch").addEventListener("input", renderSharedRakuten);
byId("sharedRakutenView").addEventListener("change", renderSharedRakuten);

const rakutenRegions = typeof Intl.DisplayNames === "function" ? new Intl.DisplayNames(["en"], {type: "region"}) : null;
function matchesShipping(value, query) {
  if (!query) return true;
  if (value === "Unknown") return query === "unknown";
  const codes = value.split("|").map((code) => code.trim()).filter(Boolean);
  if (/^[a-z]{2}$/.test(query)) return codes.includes(query === "uk" ? "GB" : query.toUpperCase());
  return codes.some((code) => /^[A-Z]{2}$/.test(code) &&
    rakutenRegions?.of(code)?.toLowerCase().includes(query));
}

function rakutenMatches() {
  if (!rakutenWorkspace) return [];
  const {directory, partners, feeds} = rakutenWorkspace;
  const filter = byId("rakutenFilter").value;
  const search = byId("rakutenSearch").value.trim().toLowerCase();
  const market = byId("rakutenMarket").value;
  const shipping = byId("rakutenShipping").value.trim().toLowerCase();
  const feed = byId("rakutenFeedFilter").value;
  return [...new Set([...Object.keys(directory), ...Object.keys(partners)])]
    .filter((mid) => /^[0-9]{1,20}$/.test(mid))
    .map((mid) => ({mid, name: partners[mid]?.name || directory[mid]?.name || `MID ${mid}`,
      status: partners[mid]?.status || (rakutenWorkspace.relationships_complete ? "not-applied" : "unknown"),
      feed: directory[mid]?.feed_offered, imported: feeds[mid],
      market: directory[mid]?.market || "Unknown", shipping: directory[mid]?.ships_to || "Unknown",
      website: directory[mid]?.website || "", logo: directory[mid]?.logo_url || "",
      description: directory[mid]?.description || "", networkId: directory[mid]?.network_id || "",
      profileAvailable: directory[mid]?.profile_available === true}))
    .filter((row) => (!search || `${row.name} ${row.mid}`.toLowerCase().includes(search)) &&
      (!market || row.market === market) && matchesShipping(row.shipping, shipping) &&
      (!feed || (feed === "imported" ? row.imported : row.feed || row.imported)) &&
      (filter === "all" || row.status === filter))
    .sort((a, b) => a.name.localeCompare(b.name));
}

function renderRakutenWorkspace() {
  const matches = rakutenMatches();
  const output = byId("rakutenWorkspaceRows");
  output.replaceChildren();
  byId("rakutenWorkspaceCount").textContent = `${matches.length.toLocaleString("en-US")} matches`;
  const pageSize = Number(byId("rakutenPageSize").value);
  const pages = Math.max(1, Math.ceil(matches.length / pageSize));
  rakutenPage = Math.min(rakutenPage, pages);
  byId("rakutenPrev").disabled = rakutenPage === 1;
  byId("rakutenNext").disabled = rakutenPage === pages;
  byId("rakutenPageLabel").textContent = `Page ${rakutenPage} of ${pages}`;
  for (const row of matches.slice((rakutenPage - 1) * pageSize, rakutenPage * pageSize)) {
    const card = document.createElement("article");
    card.className = "rakuten-advertiser";
    const info = document.createElement("div");
    info.className = "rakuten-advertiser-info";
    if (row.logo) {
      const logo = document.createElement("img");
      logo.className = "rakuten-advertiser-logo";
      logo.src = row.logo;
      logo.alt = `${row.name} logo`;
      logo.loading = "lazy";
      logo.referrerPolicy = "no-referrer";
      logo.addEventListener("error", () => logo.remove(), {once: true});
      info.append(logo);
    }
    const text = document.createElement("div");
    const name = document.createElement("strong");
    name.textContent = row.name;
    const meta = document.createElement("small");
    const statuses = {active: "Active partnership", pending: "Pending in Rakuten", "not-applied": "No recorded application", unknown: "Status unknown"};
    meta.textContent = [`MID ${row.mid}`, row.market, statuses[row.status] || row.status.replaceAll("-", " "),
      row.imported ? `Feed imported ${new Date(row.imported).toLocaleDateString("en-US")}`
        : row.feed ? "Feed offered · access not verified" : ""].filter(Boolean).join(" · ");
    text.append(name, meta);
    if (row.description) {
      const summary = document.createElement("small");
      summary.className = "rakuten-advertiser-summary";
      summary.textContent = `Program summary · ${row.description}`;
      text.append(summary);
    }
    info.append(text);
    const actions = document.createElement("div");
    actions.className = "rakuten-actions";
    const newTab = (label, href) => {
      const link = document.createElement("a");
      link.textContent = label;
      link.href = href;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      return link;
    };
    const details = document.createElement("button");
    details.type = "button";
    details.textContent = "Partner details";
    details.addEventListener("click", () => openAdvertiserCard(row));
    actions.append(details);
    if (row.website) actions.append(newTab("Store website ↗", row.website));
    actions.append(newTab("Apply", `https://publisher.rakutenadvertising.com/advertisers/${row.mid}/about`));
    card.append(info, actions);
    output.append(card);
  }
}

function appendProfileField(container, label, value, link = false) {
  if (value === undefined || value === null || value === "") return;
  const row = document.createElement("p");
  const title = document.createElement("strong");
  title.textContent = `${label}: `;
  row.append(title);
  if (link) {
    try {
      const url = new URL(String(value));
      if (["http:", "https:"].includes(url.protocol) && !url.username && !url.password) {
        const anchor = document.createElement("a");
        anchor.href = url.href;
        anchor.target = "_blank";
        anchor.rel = "noopener noreferrer";
        anchor.textContent = String(value);
        row.append(anchor);
      } else {
        row.append(document.createTextNode(String(value)));
      }
    } catch {
      row.append(document.createTextNode(String(value)));
    }
  } else {
    row.append(document.createTextNode(String(value)));
  }
  container.append(row);
}

function appendCJSourceData(container, data = {}) {
  appendProfileField(container, "Relationship", data.relationship_status);
  appendProfileField(container, "CJ account status", data.account_status);
  appendProfileField(container, "7-day EPC", data.seven_day_epc);
  appendProfileField(container, "3-month EPC", data.three_month_epc);
  appendProfileField(container, "Website language", data.language);
  appendProfileField(container, "Network rank", data.network_rank);
  appendProfileField(container, "Mobile supported", advertiserFlag(data.mobile_supported));
  appendProfileField(container, "Mobile tracking certified", advertiserFlag(data.mobile_tracking_certified));
  appendProfileField(container, "Cookieless tracking", advertiserFlag(data.cookieless_tracking_enabled));
  appendProfileField(container, "Performance incentives", advertiserFlag(data.performance_incentives));
  for (const action of data.actions || []) {
    const commissions = (action.commission || []).map((entry) =>
      [entry.type === "itemlist" ? entry.name : "Default", entry.value].filter(Boolean).join(": ")).filter(Boolean);
    appendProfileField(container, `Commission · ${action.name || action.type || "Action"}`, commissions.join("; "));
  }
  appendProfileField(container, "CJ link types", (data.link_types || []).join(", "));
}

function advertiserFlag(value) {
  if (value === undefined || value === null || value === "") return "";
  const normalized = String(value).trim().toLowerCase();
  if (["true", "1", "yes", "y"].includes(normalized)) return "Yes";
  if (["false", "0", "no", "n"].includes(normalized)) return "No";
  return String(value);
}

async function openAdvertiserCard(row) {
  const dialog = byId("rakutenAdvertiserDialog");
  const content = byId("rakutenAdvertiserDetails");
  content.replaceChildren();
  byId("rakutenAdvertiserTitle").textContent = row.name;
  const loading = document.createElement("p");
  loading.textContent = "Loading cached advertiser profile…";
  content.append(loading);
  dialog.showModal();
  try {
    const query = new URLSearchParams({mid: row.mid, network: row.network || "rakuten"});
    if (row.networkId) query.set("network_id", row.networkId);
    const {profile, contacts_visible: contactsVisible} = await admin(`advertiser-card?${query}`);
    content.replaceChildren();
    if (profile.logo_url) {
      const logo = document.createElement("img");
      logo.className = "rakuten-profile-logo";
      logo.src = profile.logo_url;
      logo.alt = `${profile.name} logo`;
      logo.referrerPolicy = "no-referrer";
      logo.addEventListener("error", () => logo.remove(), {once: true});
      content.append(logo);
    }
    appendProfileField(content, profile.network === "cj" ? "CJ advertiser CID" : "MID", profile.merchant_id);
    appendProfileField(content, profile.network === "cj" ? "Network" : "Rakuten network", profile.network === "cj" ? "CJ" : profile.network_id);
    appendProfileField(content, "Program summary", profile.description || "No description provided in the source data.");
    appendProfileField(content, "Data coverage", profile.source_note);
    appendProfileField(content, "Store website", profile.url);
    appendProfileField(content, "Ships to", profile.ships_to);
    appendProfileField(content, "Product feed", profile.product_feed);
    appendProfileField(content, "Premium advertiser", profile.premium_advertiser);
    appendProfileField(content, "DSA", profile.dsa);
    appendProfileField(content, "DSA specifications", profile.dsa_specs);
    appendProfileField(content, "Media opt-out report", profile.media_opt_report);
    appendProfileField(content, "Cross-device tracking", profile.cross_device_tracking);
    appendProfileField(content, "Deep links", profile.deep_links);
    appendProfileField(content, "ITP compliant", profile.itp_compliant);
    if (profile.network === "cj") appendCJSourceData(content, profile.source_data);
    if (contactsVisible && profile.contact && Object.values(profile.contact).some(Boolean)) {
      const heading = document.createElement("h4");
      heading.textContent = "Administrator-only contact details";
      content.append(heading);
      appendProfileField(content, "Contact", profile.contact.contact_name);
      appendProfileField(content, "Title", profile.contact.contact_job_title);
      appendProfileField(content, "Email", profile.contact.contact_email);
      appendProfileField(content, "Phone", profile.contact.contact_phone);
      appendProfileField(content, "Country", profile.contact.contact_country);
    } else if (contactsVisible) {
      appendProfileField(content, "Contact", "No contact details in the source data.");
    }
    if (!profile.logo_url) appendProfileField(content, "Logo", "No logo URL in the source data.");
  } catch (error) {
    content.replaceChildren();
    const message = document.createElement("p");
    message.textContent = error.message || "Could not load the cached advertiser profile.";
    content.append(message);
  }
}

byId("rakutenAdvertiserClose").addEventListener("click", () => byId("rakutenAdvertiserDialog").close());
byId("rakutenPrev").addEventListener("click", () => { rakutenPage--; renderRakutenWorkspace(); });
byId("rakutenNext").addEventListener("click", () => { rakutenPage++; renderRakutenWorkspace(); });

for (const id of ["rakutenFilter", "rakutenSearch", "rakutenMarket", "rakutenShipping", "rakutenFeedFilter", "rakutenPageSize"]) byId(id).addEventListener("input", () => {
  rakutenPage = 1;
  if (rakutenWorkspace) renderRakutenWorkspace();
});
let rakutenSwitchRequest;
function reviewRakutenSource(source) {
  if (!rakutenWorkspace) return;
  const {offer_source, sid, partners, feeds} = rakutenWorkspace;
  const names = {shared: "Shared BuyGet catalog", own: `Your Rakuten catalog · SID ${sid || "unavailable"}`};
  byId("previewSourceCurrent").textContent = names[offer_source] || names.shared;
  byId("previewSourceNext").textContent = names[source];
  const eligible = Object.keys(feeds).filter((mid) => partners[mid]?.status === "active" && partners[mid]?.advertiser_status !== "inactive").length;
  rakutenSwitchRequest = {site: rakutenSite(), source};
  byId("rakutenSourceSummary").textContent = source === "own"
    ? `Use product links from SID ${sid}. ${eligible} imported advertiser feeds match active partnerships.`
    : "Switch the storefront back to the shared BuyGet catalog.";
  const dialog = byId("rakutenSourceDialog");
  dialog.returnValue = "";
  dialog.showModal();
}
byId("rakutenSwitch").addEventListener("click", () => reviewRakutenSource("own"));
byId("useSharedRakuten").addEventListener("click", () => reviewRakutenSource("shared"));
byId("rakutenSourceDialog").addEventListener("close", async (event) => {
  if (event.currentTarget.returnValue !== "confirm") return;
  const {site, source} = rakutenSwitchRequest;
  if (site !== rakutenSite()) return;
  try {
    await admin(rakutenEndpoint(site), {action: "source", source});
    if (site === rakutenSite()) await loadRakutenWorkspace();
  } catch (error) {
    if (site === rakutenSite()) byId("rakutenActiveSource").textContent = error.message;
  }
});
byId("rakutenChannel").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const body = Object.fromEntries(new FormData(form));
  const site = rakutenSite();
  const button = event.submitter;
  button.disabled = true;
  const status = byId("rakutenWorkspaceStatus");
  status.dataset.state = "running";
  status.textContent = "Reading Rakuten partnership statuses…";
  try {
    await admin(rakutenEndpoint(site), {action: "sync", ...body});
    if (site === rakutenSite()) {
      await loadRakutenWorkspace();
      const records = Object.values(rakutenWorkspace?.partners || {});
      const active = records.filter((row) => row.status === "active").length;
      const pending = records.filter((row) => row.status === "pending").length;
      status.dataset.state = rakutenWorkspace?.relationships_complete ? "success" : "partial";
      status.textContent = `${rakutenWorkspace?.relationships_complete ? "Success" : "Partial result"} · Saved ${records.length} partnerships: ${active} active, ${pending} pending.`;
    }
  } catch (error) {
    if (site === rakutenSite()) {
      status.dataset.state = "error";
      status.textContent = `Sync failed · ${error.message}`;
    }
  } finally { button.disabled = false; }
});

async function loadPartnerCatalogs() {
  try {
    partnerCatalogs = await admin("partners");
    renderPartnerPicker();
    const network = byId("catalogNetwork").value;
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
    const advertiser = byId("cjFeedForm").elements.namedItem("advertiser");
    const selectedAdvertiser = advertiser.value;
    advertiser.replaceChildren(...partnerCatalogs.filter((partner) => partner.network === "cj" && ["active", "joined"].includes(partner.status))
      .map((partner) => new Option(`${partner.name} · CID ${partner.id}`, partner.id)));
    if ([...advertiser.options].some((option) => option.value === selectedAdvertiser)) advertiser.value = selectedAdvertiser;
    byId("catalogNetwork").value = network;
  } catch {
    byId("partnerPicker").textContent = "Partner catalog unavailable.";
    byId("catalogSummary").textContent = "Partner catalog unavailable.";
  }
}

function partnerCategories(category) {
  const english = {
    "Дизайн": "Design", "Дом и ремонт": "Home & Improvement",
    "Кибербезопасность": "Cybersecurity", "Лотереи": "Lotteries",
    "Маркетплейсы": "Marketplaces", "Напитки": "Beverages",
    "Подарочные карты": "Gift Cards", "Украшения и часы": "Jewelry & Watches",
  };
  const label = (value) => english[value.trim()] || value.trim();
  if (!category) return ["Uncategorized"];
  try {
    const list = JSON.parse(category);
    if (Array.isArray(list) && list.some((value) => typeof value === "string" && value)) return list.filter((value) => typeof value === "string" && value.trim()).map(label);
  } catch { /* CSV snapshots use plain category names. */ }
  return [label(category)];
}

function renderCatalogSummary() {
  const network = byId("catalogNetwork").value;
  const category = byId("catalogCategory").value;
  const catalogs = partnerCatalogs.filter((partner) => (!network || partner.network === network)
    && (!category || partnerCategories(partner.category).includes(category)));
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
      loadCatalogPartnerProfile(partner);
      byId("rakutenHistory").open = false;
      byId("rakutenHistory").hidden = partner.network !== "rakuten";
      byId("rakutenHistoryRows").replaceChildren();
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

async function loadCatalogPartnerProfile(partner) {
  const request = ++catalogPartnerProfileRequest;
  const panel = byId("catalogPartnerProfile");
  panel.classList.remove("has-profile");
  panel.replaceChildren();
  const loading = document.createElement("p");
  loading.textContent = "Loading partner profile…";
  panel.append(loading);
  try {
    const query = new URLSearchParams({mid: partner.id, network: partner.network || "rakuten"});
    if (partner.network_id) query.set("network_id", partner.network_id);
    const {profile, contacts_visible: contactsVisible} = await admin(`advertiser-card?${query}`);
    if (request !== catalogPartnerProfileRequest || catalogPartner !== partner) return;
    panel.replaceChildren();
    panel.classList.add("has-profile");
    const heading = document.createElement("div");
    heading.className = "catalog-partner-profile-heading";
    if (profile.logo_url) {
      const logo = document.createElement("img");
      logo.className = "catalog-partner-profile-logo";
      logo.src = profile.logo_url;
      logo.alt = `${profile.name || partner.name} logo`;
      logo.loading = "lazy";
      logo.referrerPolicy = "no-referrer";
      logo.addEventListener("error", () => logo.remove(), {once: true});
      heading.append(logo);
    }
    const title = document.createElement("div");
    const name = document.createElement("strong");
    name.textContent = profile.name || partner.name;
    title.append(name);
    const summary = document.createElement("p");
    summary.textContent = profile.description ? `Catalog summary · ${profile.description}` : "No program summary is available in the source data.";
    title.append(summary);
    heading.append(title);
    panel.append(heading);
    const fields = document.createElement("div");
    fields.className = "catalog-partner-profile-fields";
    appendProfileField(fields, profile.network === "cj" ? "CJ advertiser CID" : "MID", profile.merchant_id);
    appendProfileField(fields, "Network", profile.network === "cj" ? "CJ" : "Rakuten");
    appendProfileField(fields, "Category", partner.category || `${profile.source_data?.category_parent || ""} ${profile.source_data?.category_child || ""}`.trim());
    appendProfileField(fields, "Program website", profile.url, true);
    appendProfileField(fields, "Ships to", profile.ships_to);
    appendProfileField(fields, "Product feed", advertiserFlag(profile.product_feed));
    appendProfileField(fields, "Premium advertiser", advertiserFlag(profile.premium_advertiser));
    appendProfileField(fields, "Deep links", advertiserFlag(profile.deep_links));
    appendProfileField(fields, "Cross-device tracking", advertiserFlag(profile.cross_device_tracking));
    appendProfileField(fields, "ITP compliant", advertiserFlag(profile.itp_compliant));
    if (profile.network === "cj") appendCJSourceData(fields, profile.source_data);
    else {
      appendProfileField(fields, "Media optimization report", advertiserFlag(profile.media_opt_report));
      appendProfileField(fields, "DSA", advertiserFlag(profile.dsa));
      appendProfileField(fields, "DSA specifications", profile.dsa_specs);
    }
    panel.append(fields);
    if (!profile.logo_url) {
      const note = document.createElement("p");
      note.textContent = "The source data does not include a logo URL for this partner.";
      panel.append(note);
    }
    if (contactsVisible && profile.contact && Object.values(profile.contact).some(Boolean)) {
      const contacts = document.createElement("details");
      contacts.className = "catalog-partner-contacts";
      const summary = document.createElement("summary");
      summary.textContent = "Administrator-only contact details";
      contacts.append(summary);
      const contactFields = document.createElement("div");
      contactFields.className = "catalog-partner-profile-fields";
      appendProfileField(contactFields, "Contact", profile.contact.contact_name);
      appendProfileField(contactFields, "Title", profile.contact.contact_job_title);
      appendProfileField(contactFields, "Email", profile.contact.contact_email);
      appendProfileField(contactFields, "Phone", profile.contact.contact_phone);
      appendProfileField(contactFields, "Country", profile.contact.contact_country);
      contacts.append(contactFields);
      panel.append(contacts);
    }
  } catch (error) {
    if (request !== catalogPartnerProfileRequest || catalogPartner !== partner) return;
    panel.replaceChildren();
    panel.classList.remove("has-profile");
    const message = document.createElement("p");
    message.textContent = error.message || "Partner profile could not be loaded.";
    panel.append(message);
  }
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

function metricChart(rows, label, metric) {
  const chart = document.createElement("ol");
  chart.className = "metric-chart";
  const max = Math.max(1, ...rows.map((row) => row[metric] || 0));
  for (const row of rows) {
    const item = document.createElement("li");
    const name = document.createElement("span");
    name.textContent = row[label];
    const bar = document.createElement("meter");
    bar.max = max;
    bar.value = row[metric] || 0;
    bar.setAttribute("aria-label", row[label]);
    const value = document.createElement("strong");
    value.textContent = bar.value.toLocaleString("en-US");
    item.append(name, bar, value);
    chart.append(item);
  }
  return chart;
}

let portfolioRequest = 0;
const stageFor = (store) => store.operator_paused || store.paused ? "Paused"
  : !store.enabled ? "Off" : !store.widget_verified ? "Setup" : store.preview ? "Preview" : "Live";
function operatorButton(label, action) {
  const control = document.createElement("button");
  control.type = "button";
  control.textContent = label;
  control.addEventListener("click", async () => {
    control.disabled = true;
    try { await action(); }
    catch (error) { showError(error); }
    finally { control.disabled = false; }
  });
  return control;
}
async function loadPortfolio() {
  const request = ++portfolioRequest;
  const data = await admin(`overview?days=${byId("portfolioDays").value}`);
  if (request !== portfolioRequest) return;
  const search = byId("portfolioSearch").value.trim().toLowerCase();
  const verification = byId("portfolioStatus").value;
  const platform = byId("portfolioPlatform").value;
  const source = byId("portfolioSource").value;
  const marketField = byId("portfolioMarket");
  const market = marketField.value;
  const markets = [...new Set(data.map((store) => store.market || "Unknown"))].sort();
  marketField.replaceChildren(new Option("All markets", ""), ...markets.map((name) => new Option(name, name)));
  if (markets.includes(market)) marketField.value = market;
  const stage = byId("portfolioStage").value;
  const stores = data.filter((store) => `${store.site_id} ${store.origin}`.toLowerCase().includes(search) &&
    (!platform || store.platform === platform) && (!source || store.offer_source === source) &&
    (!marketField.value || (store.market || "Unknown") === marketField.value) && (!stage || stageFor(store) === stage) &&
    (verification === "all" || Boolean(store.widget_verified) === (verification === "verified")));
  const display = byId("portfolioStores");
  const cards = document.createElement("div");
  cards.className = "analytics-kpis portfolio-kpis";
  for (const [label, key] of [["Stores", null], ["Sessions", "sessions"], ["Partner clicks", "clicks"], ["Confirmed orders", "orders"]]) {
    const tile = document.createElement("div");
    const count = key ? stores.reduce((total, store) => total + store[key], 0) : stores.length;
    const value = document.createElement("strong");
    value.textContent = count.toLocaleString("en-US");
    tile.append(value, document.createTextNode(label));
    cards.append(tile);
  }
  const heading = document.createElement("h3");
  heading.textContent = "Top stores by partner clicks";
  const chart = metricChart([...stores].sort((a, b) => b.clicks - a.clicks).slice(0, 10), "site_id", "clicks");
  const ranking = document.createElement("section");
  ranking.className = "portfolio-ranking";
  if (stores.length) ranking.append(heading, chart);
  const listHeading = document.createElement("h3");
  listHeading.textContent = `Connected stores (${stores.length})`;
  const list = document.createElement("div");
  list.className = "portfolio-list";
  list.append(...stores.map((store) => {
    const row = document.createElement("article");
    row.className = "portfolio-store";
    const label = document.createElement("button");
    label.type = "button";
    label.textContent = store.site_id;
    label.className = "portfolio-store-link";
    label.title = "Open store analytics";
    label.addEventListener("click", () => {
      byId("sites").value = store.site_id;
      select().catch(showError);
      showView("activity");
    });
    const state = stageFor(store);
    const value = document.createElement("p");
    value.textContent = `${store.origin} · ${{custom: "Custom website", shopify: "Shopify", woocommerce: "WooCommerce", auto: "Automatic detection"}[store.platform] || store.platform} · ${store.market || "Market unknown"}`;
    const badge = document.createElement("span");
    badge.className = "store-mode";
    badge.dataset.state = {Live: "live", Paused: "paused"}[state] || "preview";
    badge.textContent = {Live: "Published", Preview: "Test mode"}[state] || state;
    const title = document.createElement("div");
    title.className = "portfolio-store-title";
    title.append(label, badge);
    const health = document.createElement("small");
    health.textContent = `${store.offer_source === "own" ? "Own Rakuten links" : "Shared links"} · ${store.views} views · ${store.clicks} clicks · ${store.orders} orders · ${store.widget_verified ? "Installation verified" : "Installation not verified"}`;
    const edit = operatorButton("Store settings", async () => {
      byId("sites").value = store.site_id;
      await select();
      showView("configuration");
    });
    const pause = operatorButton(store.operator_paused ? "Resume offers" : "Pause offers", async () => {
      if (!confirm(`${store.operator_paused ? "Resume" : "Pause"} BuyGet offers for ${store.site_id}?`)) return;
      await admin(`operator-pause?site=${encodeURIComponent(store.site_id)}`, {paused: !store.operator_paused});
      const cached = sites.find((item) => item.site_id === store.site_id);
      if (cached) cached.operator_paused = !store.operator_paused;
      await loadPortfolio();
      if (byId("operatorAudit").open) await loadOperatorAudit();
    });
    const actions = document.createElement("div");
    actions.className = "portfolio-store-actions";
    actions.append(edit, pause);
    row.append(title, value, health, actions);
    return row;
  }));
  if (!stores.length) list.textContent = "No stores match these filters.";
  display.replaceChildren(cards, ranking, listHeading, list);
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
  byId("sharedRakutenView").value = "connected";
  byId("sharedRakutenSearch").value = "";
  if (!byId("sites").value) showView("configuration");
  select().catch(showError);
});
byId("refresh").addEventListener("click", () => analytics().catch(showError));
byId("reportDays").addEventListener("change", () => analytics().catch(showError));
async function loadRakutenReport() {
  const site = byId("sites").value;
  const days = byId("reportDays").value;
  const form = byId("rakutenReportForm");
  form.hidden = true;
  const output = byId("rakutenReportTotals");
  output.textContent = "Loading Rakuten figures…";
  if (!site) { output.textContent = "Select a store first."; return; }
  const data = await admin(`rakuten-report?site=${encodeURIComponent(site)}&days=${days}`);
  if (site !== byId("sites").value || days !== byId("reportDays").value) return;
  form.dataset.sid = data.sid;
  form.hidden = !data.sid;
  if (!data.sid) { output.textContent = "Connect your Rakuten SID to import a channel report."; return; }
  if (!data.totals.length) { output.textContent = `No imported transactions for SID ${data.sid} in this period.`; return; }
  output.replaceChildren(table(["Currency", "Transaction rows", "Net sales", "Reported commission"],
    data.totals.map((row) => [row.currency, row.transactions, row.sales, row.commission])));
  if (data.products?.length) {
    const list = document.createElement("details");
    const heading = document.createElement("summary");
    heading.textContent = "Rakuten transactions by advertiser and SKU";
    list.append(heading, table(["MID", "SKU", "Currency", "Transactions", "Net sales", "Reported commission"],
      data.products.map((row) => [row.mid, row.sku || "—", row.currency, row.transactions, row.sales, row.commission])));
    output.append(list);
  }
}
byId("rakutenReportPanel").addEventListener("toggle", (event) => {
  if (event.currentTarget.open) loadRakutenReport().catch(showError);
});
byId("reportDays").addEventListener("change", () => {
  if (byId("rakutenReportPanel").open) loadRakutenReport().catch(showError);
});
byId("rakutenReportForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const site = byId("sites").value;
  const status = byId("rakutenReportMessage");
  event.submitter.disabled = true;
  try {
    const data = await admin(`rakuten-report?site=${encodeURIComponent(site)}`, {sid: form.dataset.sid, csv: form.elements.csv.value});
    if (site !== byId("sites").value) return;
    form.reset();
    status.textContent = `${data.imported} transaction rows imported.`;
    await loadRakutenReport();
  } catch (error) { status.textContent = error.message; }
  finally { event.submitter.disabled = false; }
});
setInterval(() => {
  if (byId("live").checked && !document.hidden) analytics().catch(showError);
}, 10000);
byId("loginForm").addEventListener("submit", (event) => {
  event.preventDefault();
  load().catch((error) => { byId("signInStatus").textContent = error.message; });
});
document.addEventListener("submit", async (event) => {
  const registration = event.target;
  if (!registration.matches("#registerForm, #footerRegisterForm")) return;
  event.preventDefault();
  const button = event.submitter;
  const status = byId(registration.id === "footerRegisterForm" ? "footerRegisterStatus" : "registerStatus");
  button.disabled = true;
  status.textContent = "Creating your workspace…";
  try {
    const response = await fetch(new URL("register", appRoot), {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify(Object.fromEntries(new FormData(registration))),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error);
    byId("adminToken").value = result.merchant_key;
    byId("registrationKey").value = result.merchant_key;
    byId("registrationKeyPanel").hidden = false;
    status.textContent = "Workspace created. If it does not open, use Open console to retry.";
    await load(result.site_id);
    showView("installation");
    window.scrollTo(0, 0);
    byId("copyRegistrationKey").focus({preventScroll: true});
  } catch (error) { status.textContent = error.message; }
  finally { button.disabled = false; }
});
byId("copyRegistrationKey").addEventListener("click", async () => {
  const input = byId("registrationKey");
  try {
    await navigator.clipboard.writeText(input.value);
    byId("keyCopyStatus").textContent = "Key copied. Save it to sign in again.";
  } catch {
    input.type = "text";
    input.select();
    byId("keyCopyStatus").textContent = "Copy the selected key and store it securely.";
  }
});
byId("operatorPasswordForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const status = byId("operatorPasswordStatus");
  const {password, confirmation} = Object.fromEntries(new FormData(event.currentTarget));
  const passwordForm = event.currentTarget;
  if (password !== confirmation) {
    status.textContent = "The passwords do not match.";
    return;
  }
  event.submitter.disabled = true;
  try {
    await admin("operator-password", {password});
    byId("adminToken").value = password;
    try { localStorage.setItem(credentialStorageKey, password); } catch { /* Keep the current page session. */ }
    passwordForm.reset();
    status.textContent = "Password changed. Use the new password next time you sign in.";
  } catch (error) { status.textContent = error.message; }
  finally { event.submitter.disabled = false; }
});
byId("signOut").addEventListener("click", () => {
  try { localStorage.removeItem(credentialStorageKey); } catch { /* The page will still clear the key. */ }
  byId("adminToken").value = "";
  location.reload();
});
for (const button of document.querySelectorAll("[data-view]")) {
  button.addEventListener("click", () => showView(button.dataset.view));
}
byId("catalogCategory").addEventListener("change", renderCatalogSummary);
byId("catalogNetwork").addEventListener("change", renderCatalogSummary);

let cjDiscoveredFeeds = [];
function clearCJFeeds() {
  cjDiscoveredFeeds = [];
  byId("cjFeedList").replaceChildren();
  byId("importCJFeeds").disabled = true;
  byId("cjFeedStatus").textContent = "";
}
function renderCJFeeds() {
  const list = byId("cjFeedList");
  list.replaceChildren();
  if (!cjDiscoveredFeeds.length) {
    list.textContent = "No feeds found for this advertiser.";
    byId("importCJFeeds").disabled = true;
    return;
  }
  const note = document.createElement("p");
  note.textContent = "Select up to 10 feeds for each import.";
  list.append(note);
  for (const feed of cjDiscoveredFeeds) {
    const label = document.createElement("label");
    label.className = "check";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.name = "feed_ids";
    checkbox.value = String(feed.adId);
    checkbox.addEventListener("change", () => {
      const selected = list.querySelectorAll('input[name="feed_ids"]:checked').length;
      if (selected > 10) {
        checkbox.checked = false;
        byId("cjFeedStatus").textContent = "Select no more than 10 feeds per import.";
        return;
      }
      byId("cjFeedStatus").textContent = "";
      byId("importCJFeeds").disabled = selected === 0;
    });
    const details = [`CJ · ${feed.feedName || `Feed ${feed.adId}`}`, `${Number(feed.productCount || 0).toLocaleString()} products`,
      feed.currency, feed.advertiserCountry, feed.lastUpdated ? new Date(feed.lastUpdated).toLocaleDateString() : ""]
      .filter(Boolean).join(" · ");
    label.append(checkbox, document.createTextNode(details));
    list.append(label);
  }
  byId("importCJFeeds").disabled = true;
}
byId("syncCJAdvertisers").addEventListener("click", async () => {
  const form = byId("cjFeedForm");
  const company = form.elements.namedItem("company");
  const token = form.elements.namedItem("token");
  if (!company.reportValidity() || !token.reportValidity()) return;
  const button = byId("syncCJAdvertisers");
  const status = byId("cjFeedStatus");
  button.disabled = true;
  byId("discoverCJFeeds").disabled = true;
  byId("importCJFeeds").disabled = true;
  status.textContent = "Syncing joined CJ advertisers…";
  try {
    const result = await admin("cj-feeds", {
      action: "sync_advertisers",
      company: company.value.trim(),
      token: token.value,
    });
    await loadPartnerCatalogs();
    clearCJFeeds();
    status.textContent = `Synced ${Number(result.advertisers || 0).toLocaleString()} joined CJ advertisers. Select one to find its feeds.`;
  } catch (error) {
    status.textContent = error.message;
  } finally {
    button.disabled = false;
    byId("discoverCJFeeds").disabled = false;
  }
});
byId("discoverCJFeeds").addEventListener("click", async () => {
  const form = byId("cjFeedForm");
  if (!form.reportValidity()) return;
  const values = Object.fromEntries(new FormData(form));
  const status = byId("cjFeedStatus");
  const button = byId("discoverCJFeeds");
  button.disabled = true;
  byId("importCJFeeds").disabled = true;
  status.textContent = "Checking CJ feeds…";
  try {
    const result = await admin("cj-feeds", {action: "discover", ...values});
    cjDiscoveredFeeds = result.feeds || [];
    renderCJFeeds();
    status.textContent = cjDiscoveredFeeds.length
      ? `Found ${cjDiscoveredFeeds.length} feeds for ${values.advertiser}.`
      : "CJ returned no Shopping feeds for this advertiser.";
  } catch (error) {
    cjDiscoveredFeeds = [];
    renderCJFeeds();
    status.textContent = error.message;
  } finally { button.disabled = false; }
});
for (const name of ["company", "advertiser", "pid"]) {
  byId("cjFeedForm").elements.namedItem(name).addEventListener("change", clearCJFeeds);
}
byId("cjFeedForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const values = Object.fromEntries(new FormData(form));
  const feed_ids = [...form.querySelectorAll('input[name="feed_ids"]:checked')].map((input) => input.value);
  const status = byId("cjFeedStatus");
  const button = byId("importCJFeeds");
  if (!feed_ids.length || feed_ids.length > 10) {
    status.textContent = "Select between 1 and 10 feeds.";
    return;
  }
  button.disabled = true;
  byId("discoverCJFeeds").disabled = true;
  status.textContent = "Importing selected CJ feeds…";
  try {
    const result = await admin("cj-feeds", {action: "import", ...values, feed_ids});
    const rows = result.results || [];
    const imported = rows.filter((row) => row.status === "imported");
    const failed = rows.filter((row) => row.status !== "imported");
    status.textContent = [
      imported.length ? `Imported ${imported.reduce((sum, row) => sum + row.products, 0).toLocaleString()} products from ${imported.length} feeds.` : "No CJ feeds were imported.",
      ...failed.map((row) => `${row.name || row.feed_id}: ${row.error || "Import failed."}`),
    ].join(" ");
    if (imported.length) await loadPartnerCatalogs();
  } catch (error) { status.textContent = error.message; }
  finally {
    button.disabled = false;
    byId("discoverCJFeeds").disabled = false;
    form.elements.namedItem("token").value = "";
  }
});
function historyValue(raw, kind) {
  if (!raw) return "—";
  if (kind !== "price") return raw;
  const price = JSON.parse(raw);
  return [price.sale ? `${price.sale} (sale)` : price.retail, price.currency].filter(Boolean).join(" ");
}
function historyChart(rows, output) {
  const changes = rows.filter(row => row.change_type === "price").reverse();
  if (changes.length < 2) return;
  const entries = changes.map(row => ({...JSON.parse(row.after_value), date: row.observed_at}));
  const currency = entries.at(-1).currency;
  const points = entries.filter(row => row.currency === currency);
  if (points.length < 2) return;
  const amounts = points.flatMap(row => [row.retail, row.sale]).filter(Boolean).map(Number);
  if (!amounts.length) return;
  const min = Math.min(...amounts), span = Math.max(...amounts) - min || 1;
  const chart = document.createElement("canvas");
  chart.width = 560;
  chart.height = 190;
  chart.setAttribute("role", "img");
  chart.setAttribute("aria-label", `Recorded retail and sale prices in ${currency}`);
  const ctx = chart.getContext("2d");
  const x = i => 66 + i * 476 / (points.length - 1);
  const y = value => 152 - (Number(value) - min) * 128 / span;
  ctx.font = "12px sans-serif";
  ctx.fillStyle = "#32271d";
  ctx.fillText(`${min} ${currency}`, 4, 152);
  ctx.fillText(String(Math.max(...amounts)), 4, 24);
  for (const [key, color] of [["retail", "#20553e"], ["sale", "#a45a13"]]) {
    ctx.strokeStyle = ctx.fillStyle = color;
    ctx.lineWidth = 2;
    let previous = null;
    points.forEach((point, i) => {
      if (!point[key]) { previous = null; return; }
      const position = [x(i), y(point[key])];
      if (previous) {
        ctx.beginPath(); ctx.moveTo(...previous); ctx.lineTo(...position); ctx.stroke();
      }
      ctx.beginPath(); ctx.arc(...position, 3, 0, Math.PI * 2); ctx.fill();
      previous = position;
    });
  }
  const note = document.createElement("p");
  note.textContent = `Green: retail · Brown: sale · ${currency}. Points show recorded price changes in order.`;
  chart.addEventListener("pointermove", event => {
    const index = Math.max(0, Math.min(points.length - 1, Math.round((event.offsetX * 560 / chart.clientWidth - 66) * (points.length - 1) / 476)));
    const point = points[index];
    chart.title = `${new Date(point.date).toLocaleString()} · Retail ${point.retail || "—"} · Sale ${point.sale || "—"} ${currency}`;
  });
  output.append(chart, note);
}
let productHistoryRequest = 0;
async function openProductHistory(partner, product) {
  const request = ++productHistoryRequest;
  const dialog = byId("productHistoryDialog");
  const details = byId("productHistoryDetails");
  byId("productHistoryTitle").textContent = product.title || product.sku || "Product history";
  details.textContent = "Loading product history…";
  dialog.showModal();
  try {
    const rows = await admin(`rakuten-history?mid=${encodeURIComponent(partner.id)}&item=${encodeURIComponent(product.item_id)}`);
    if (!dialog.open || request !== productHistoryRequest) return;
    if (!rows.length) { details.textContent = "No recorded changes for this product."; return; }
    const latest = rows[0];
    const summary = document.createElement("p");
    summary.textContent = `Latest change: ${latest.change_type} · ${historyValue(latest.before_value, latest.change_type)} → ${historyValue(latest.after_value, latest.change_type)}`;
    details.replaceChildren(summary);
    historyChart(rows, details);
    const history = document.createElement("div");
    history.className = "history-table";
    history.append(table(["Snapshot time", "Change", "Before", "After"], rows.map(row => [
      new Date(row.observed_at).toLocaleString(), row.change_type,
      historyValue(row.before_value, row.change_type), historyValue(row.after_value, row.change_type)
    ])));
    details.append(history);
  } catch (error) {
    if (dialog.open && request === productHistoryRequest) details.textContent = error.message;
  }
}
let historyPage = 0;
let historyListRequest = 0;
async function loadHistoryPage() {
  if (!byId("rakutenHistory").open || catalogPartner?.network !== "rakuten") return;
  const request = ++historyListRequest;
  const partner = catalogPartner;
  const output = byId("rakutenHistoryRows");
  const prev = byId("rakutenHistoryPrev"), next = byId("rakutenHistoryNext");
  prev.disabled = next.disabled = true;
  const view = byId("rakutenHistoryFilter").value;
  output.textContent = "Loading product history…";
  try {
    const rows = await admin(`rakuten-history?mid=${encodeURIComponent(partner.id)}&view=${view}&offset=${historyPage * 20}`);
    if (catalogPartner !== partner || request !== historyListRequest) return;
    prev.disabled = historyPage === 0;
    next.disabled = rows.length <= 20;
    byId("rakutenHistoryPage").textContent = `Page ${historyPage + 1}`;
    const page = rows.slice(0, 20);
    if (!page.length) { output.textContent = "No products to show."; return; }
    const all = view === "all";
    const list = table(all ? ["Product", "SKU"] : ["Product", "SKU", "Latest change", "Before", "After"],
      page.map(row => all ? [row.title, row.sku] : [row.title, row.sku, row.change_type,
        historyValue(row.before_value, row.change_type), historyValue(row.after_value, row.change_type)]));
    page.forEach((row, index) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "product-history-link";
      button.textContent = row.title || row.sku || row.item_id;
      button.addEventListener("click", () => openProductHistory(partner, row));
      list.tBodies[0].rows[index].cells[0].replaceChildren(button);
    });
    output.replaceChildren(list);
  } catch (error) {
    if (catalogPartner === partner && request === historyListRequest) output.textContent = error.message;
  }
}
byId("rakutenHistory").addEventListener("toggle", () => {
  historyPage = 0;
  byId("rakutenHistoryFilter").value = "changed";
  loadHistoryPage();
});
byId("rakutenHistoryFilter").addEventListener("change", () => { historyPage = 0; loadHistoryPage(); });
byId("rakutenHistoryPrev").addEventListener("click", () => { historyPage--; loadHistoryPage(); });
byId("rakutenHistoryNext").addEventListener("click", () => { historyPage++; loadHistoryPage(); });
byId("catalogSearch").addEventListener("submit", (event) => { event.preventDefault(); loadCatalogItems(1); });
byId("catalogSearch").elements.namedItem("kind").addEventListener("change", () => loadCatalogItems(1));
byId("catalogPrevious").addEventListener("click", () => loadCatalogItems(catalogPage - 1));
byId("catalogNext").addEventListener("click", () => loadCatalogItems(catalogPage + 1));
for (const id of ["portfolioDays", "portfolioSearch", "portfolioStatus", "portfolioPlatform", "portfolioSource", "portfolioMarket", "portfolioStage"]) {
  byId(id).addEventListener("change", () => loadPortfolio().catch(showError));
}
for (const button of document.querySelectorAll("[data-jump]")) button.addEventListener("click", () => showView(button.dataset.jump));
byId("refreshPortfolio").addEventListener("click", () => loadPortfolio().catch(showError));
let operatorFeedTimer;
async function loadOperatorFeeds() {
  clearTimeout(operatorFeedTimer);
  const {feeds, job} = await admin("feed-health");
  const running = job.status === "running";
  byId("operatorSyncFeeds").disabled = running || !job.sftp_configured;
  byId("operatorFeedStatus").textContent = !job.sftp_configured ? "Configure shared Rakuten SFTP on the server to retry feeds."
    : running ? "Checking Rakuten files…" : job.status === "error" ? job.error : "Ready to check feeds.";
  const display = byId("operatorFeedRows");
  const rows = table(["Advertiser", "Latest snapshot", "Products", "Added", "Removed", "Latest file results", "Action"],
    feeds.map((feed) => [feed.name, feed.imported || "—", feed.products, feed.added ?? "—", feed.removed ?? "—",
      feed.files.map((file) => `${file.feed}: ${file.status} · ${file.checked_at} UTC${file.detail ? " · " + file.detail : ""}`).join(" | ") || "—", ""]));
  feeds.forEach((feed, index) => {
    const retry = operatorButton("Check this feed", () => syncOperatorFeeds(feed.merchant_id));
    retry.disabled = running || !job.sftp_configured;
    rows.tBodies[0].rows[index].lastElementChild.append(retry);
  });
  display.replaceChildren(rows);
  if (running && byId("operatorFeeds").open) operatorFeedTimer = setTimeout(() => loadOperatorFeeds().catch(showError), 3000);
}
async function syncOperatorFeeds(mid = "") {
  await admin("partner-refresh", {action: "sftp", mid});
  await loadOperatorFeeds();
}
byId("operatorSyncFeeds").addEventListener("click", () => syncOperatorFeeds().catch(showError));
byId("operatorFeeds").addEventListener("toggle", (event) => {
  if (event.currentTarget.open) loadOperatorFeeds().catch(showError);
  else clearTimeout(operatorFeedTimer);
});
let operatorReportRequest = 0;
async function loadOperatorReports() {
  const request = ++operatorReportRequest;
  const data = await admin(`operator-reports?days=${byId("operatorReportDays").value}`);
  if (request !== operatorReportRequest) return;
  const output = byId("operatorReportRows");
  output.replaceChildren();
  const append = (heading, detail) => {
    const title = document.createElement("h3");
    title.textContent = heading;
    output.append(title, detail);
  };
  append("BuyGet activity", table(["Reporting stores", "Events", "Product views", "Saves", "Partner clicks"],
    [[data.activity.stores, data.activity.events, data.activity.views, data.activity.saves, data.activity.clicks]]));
  append("Confirmed store orders", table(["Currency", "Orders", "Orders with reported revenue", "Reported revenue"],
    data.orders.map((row) => [row.currency, row.orders, row.with_revenue, row.with_revenue ? row.revenue : "—"])));
  append("Imported Rakuten transactions", table(["Currency", "Transactions", "Reported sales", "Reported commission"],
    data.rakuten.map((row) => [row.currency, row.transactions, row.sales, row.commission])));
}
byId("operatorReportDays").addEventListener("change", () => loadOperatorReports().catch(showError));
byId("operatorReports").addEventListener("toggle", (event) => {
  if (event.currentTarget.open) loadOperatorReports().catch(showError);
});
let auditRequest = 0;
async function loadOperatorAudit() {
  const request = ++auditRequest;
  const site = byId("operatorAuditScope").checked ? byId("sites").value : "";
  const output = byId("operatorAuditRows");
  if (byId("operatorAuditScope").checked && !site) { output.textContent = "Select a store first."; return; }
  const rows = await admin(`change-history?site=${encodeURIComponent(site)}`);
  if (request !== auditRequest) return;
  const format = (value) => value == null ? "—" : Array.isArray(value) ? (value.join(", ") || "None") : String(value);
  output.replaceChildren(table(["Time", "Actor", "Store", "Action", "Changes"], rows.map((row) =>
    [new Date(row.happened * 1000).toLocaleString("en-US"), row.actor, row.site, row.action,
      Object.entries(row.details).map(([key, value]) => `${key.replaceAll("_", " ")}: ${format(value.before)} → ${format(value.after)}`).join(" · ")])));
  if (!rows.length) output.textContent = "No changes recorded yet.";
}
byId("operatorAudit").addEventListener("toggle", (event) => {
  if (event.currentTarget.open) loadOperatorAudit().catch(showError);
});
byId("operatorAuditScope").addEventListener("change", () => loadOperatorAudit().catch(showError));
byId("refreshOperatorAudit").addEventListener("click", () => loadOperatorAudit().catch(showError));
byId("copySnippet").addEventListener("click", async () => {
  if (!byId("snippet").value) return;
  try {
    await navigator.clipboard.writeText(byId("snippet").value);
    byId("message").textContent = `${byId("snippetLabel").textContent} copied.`;
  } catch { byId("snippet").select(); }
});
const productPageDrafts = new Map();
let customPageStore;
let productPageLoad = 0;
const usesProductPageSetup = (site) => Boolean(site && site.site_id !== "local-demo"
  && ["custom", "shopify", "woocommerce"].includes(site.platform));

async function selectProductPageRows(site) {
  const request = ++productPageLoad;
  byId("customInstallSteps").hidden = !site || ["woocommerce", "shopify"].includes(site.platform);
  byId("shopifyInstall").hidden = site?.platform !== "shopify";
  const guide = byId("shopifyGuideLink");
  guide.hidden = site?.platform !== "shopify";
  guide.href = new URL("#shopify-guide", appRoot);
  customPageStore = usesProductPageSetup(site) ? site : null;
  byId("customProductPages").hidden = !customPageStore;
  const rows = byId("productPageRows");
  rows.replaceChildren();
  byId("productPageDraftRows").replaceChildren();
  if (!customPageStore) return;
  const pages = await admin(`product-pages?site=${encodeURIComponent(site.site_id)}`);
  if (request !== productPageLoad) return;
  const saved = pages.map(page => site.origin + page.path);
  const drafts = (productPageDrafts.get(site.site_id) || []).filter(url => url && !saved.includes(url));
  for (const page of pages) addProductPageRow(site.origin + page.path, page);
  for (const url of drafts.length ? drafts : saved.length ? [] : [""]) addProductPageRow(url);
  attachProductPreviews(site.site_id);
}

function addProductPageRow(value = "", initialPage = null) {
  const store = customPageStore;
  if (!store) return;
  const rows = byId("productPageRows");
  const endpoint = `product-pages?site=${encodeURIComponent(store.site_id)}`;
  const row = document.createElement("div");
  row.className = "product-page-row";
  const label = document.createElement("label");
  label.textContent = "Product page URL";
  const input = document.createElement("input");
  input.placeholder = store.origin + "/product/example/";
  input.value = value;
  input.readOnly = Boolean(initialPage);
  label.append(input);
  const status = document.createElement("p");
  status.className = "product-page-status";
  status.setAttribute("role", "status");
  const spinner = document.createElement("span");
  spinner.className = "buyget-loading-mark";
  spinner.setAttribute("aria-hidden", "true");
  const message = document.createElement("span");
  status.append(spinner, message);
  function showStatus(text, busy = false) {
    spinner.hidden = !busy;
    message.textContent = text;
    status.hidden = !text;
  }
  const verify = document.createElement("button");
  verify.type = "button";
  const remove = document.createElement("button");
  remove.type = "button";
  remove.textContent = "Remove product";
  remove.className = "connected-product-remove";
  const link = document.createElement("a");
  link.textContent = "Open product page ↗";
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  link.hidden = true;
  const actions = document.createElement("div");
  actions.className = "product-page-actions";
  actions.append(verify, remove, link);
  const line = document.createElement("div");
  line.className = "product-page-input-line";
  line.append(label, actions);
  const preview = document.createElement("div");
  preview.className = "product-page-preview";
  preview.hidden = true;
  row.append(line, status, preview);
  const drafts = byId("productPageDraftRows");
  (initialPage ? rows : drafts).append(row);
  let page = initialPage;
  let pollGeneration = 0;
  const active = () => row.isConnected && customPageStore?.site_id === store.site_id;
  function saveDrafts() {
    productPageDrafts.set(store.site_id, [...drafts.querySelectorAll("input:not([readonly])")].map(field => field.value));
  }
  function reflect() {
    remove.hidden = !page;
    verify.textContent = page ? "Retry verification" : "Add and verify";
    verify.hidden = page?.status === "verified";
    input.readOnly = Boolean(page);
    if (page) {
      row.dataset.productPath = page.path;
      row.dataset.productId = page.result?.product_id || "";
      row.dataset.productSearch ??= page.path.toLowerCase();
    }
    if (!page) showStatus("");
    else if (page.status === "verified") {
      showStatus("Verified");
      link.hidden = true;
    } else if (page.status === "checked" && !page.result?.mount_found) {
      showStatus("Widget container missing. Check where you placed the installation code.");
    } else if (page.status === "checked" && !page.result?.product_detected) {
      showStatus("Product data missing. Check the product ID in the installation code.");
    } else if (page.status === "pending") {
      showStatus("Waiting for the product page to load. Unlock the storefront if prompted.", true);
    } else showStatus("Verification needed. Open the product page using Retry verification.");
  }
  async function waitForPage() {
    const generation = ++pollGeneration;
    const expiresAt = page.expires_at * 1000;
    let lastDelay = 2000;
    while (active() && generation === pollGeneration && Date.now() < expiresAt) {
      await new Promise(resolve => setTimeout(resolve, lastDelay));
      if (!active() || generation !== pollGeneration) return;
      try {
        const entries = await admin(endpoint, undefined, true);
        if (!active() || generation !== pollGeneration) return;
        const current = entries.find(entry => entry.path === page.path);
        if (!current) { row.remove(); return; }
        if (current.status === "checked" && current.result?.mount_found && current.result?.product_detected) {
          if (!current.discovered) {
            showStatus("Code verified. Loading the product details…", true);
            continue;
          }
          page = {...current, status: "verified"};
          reflect();
          await loadConnectedProducts();
          const refreshed = await admin("sites", undefined, true);
          if (active()) {
            sites = refreshed;
            const selected = sites.find(record => record.site_id === store.site_id);
            if (selected) updateStoreMode(selected);
          }
          return;
        }
        if (current.status !== "pending") {
          page = current;
          reflect();
          return;
        }
        lastDelay = 2500;
      } catch {
        lastDelay = 5000;
      }
    }
    if (active() && generation === pollGeneration) {
      page = {...page, status: "unverified"};
      reflect();
      showStatus("The check expired. Open the storefront and retry verification.");
    }
  }
  input.addEventListener("input", saveDrafts);
  input.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || page) return;
    event.preventDefault();
    verify.click();
  });
  verify.addEventListener("click", async () => {
    let url;
    try {
      const raw = input.value.trim();
      if (!/^https?:\/\//i.test(raw) && !raw.startsWith("/")) throw new Error();
      url = new URL(raw, store.origin);
      if (url.origin !== store.origin || url.username || url.password) throw new Error();
    } catch { showStatus("Enter a product page URL on " + store.origin + "."); return; }
    const tab = window.open("about:blank", "_blank");
    if (tab) tab.opener = null;
    ++pollGeneration;
    verify.disabled = remove.disabled = true;
    showStatus("Preparing verification…", true);
    try {
      const started = await admin(endpoint, {action: page ? "retry" : "add", path: url.pathname});
      if (!active()) { tab?.close(); return; }
      page = {...started, status: "pending"};
      input.value = store.origin + started.path;
      reflect();
      rows.prepend(row);
      productListPage = 0;
      byId("connectedProductSearch").value = "";
      renderProductListPage();
      saveDrafts();
      link.href = started.url;
      link.hidden = false;
      if (tab && !tab.closed) tab.location.replace(started.url);
      else showStatus("Open the product page to finish verification.");
      waitForPage();
    } catch (error) {
      tab?.close();
      showStatus(error.message);
    } finally { verify.disabled = remove.disabled = false; }
  });
  remove.addEventListener("click", async () => {
    if (!page || !window.confirm("Remove this product page from BuyGet?")) return;
    remove.disabled = verify.disabled = true;
    try {
      await admin(endpoint, {action: "remove", path: page.path});
      ++pollGeneration;
      if (!active()) return;
      row.remove();
      renderProductListPage();
      saveDrafts();
      await loadConnectedProducts();
    } catch (error) { showStatus(error.message); }
    finally { remove.disabled = verify.disabled = false; }
  });
  if (page?.status === "checked" && page.result?.mount_found && page.result?.product_detected && page.discovered) {
    page.status = "verified";
  }
  reflect();
  if (page?.status === "pending" || (page?.status === "checked" && page.result?.mount_found && page.result?.product_detected && !page.discovered)) waitForPage();
  return input;
}

byId("addProductPage").addEventListener("click", () => addProductPageRow()?.focus());
byId("addFirstProduct").addEventListener("click", () => {
  showView("products");
  const input = [...byId("productPageDraftRows").querySelectorAll("input")].find(field => !field.readOnly) || addProductPageRow();
  byId("customProductPages").scrollIntoView({block: "center"});
  input?.focus({preventScroll: true});
});
byId("makeConnection").addEventListener("click", async () => {
  const site = byId("sites").value;
  const result = byId("connectionResult");
  const start = byId("makeConnection");
  start.disabled = true;
  clearInterval(checkTimer);
  byId("testConnectionLink").hidden = true;
  byId("ruleFromConnection").hidden = true;
  delete result.dataset.state;
  result.textContent = "Preparing the live check…";
  try {
    const store = sites.find((record) => record.site_id === site);
    const raw = byId("connectionPath").value.trim();
    if (!store || (!raw.startsWith("/") && !/^https?:\/\//i.test(raw))) {
      throw new Error("Enter the full product URL or a path starting with /.");
    }
    const target = new URL(raw, store.origin);
    if (target.origin !== store.origin || target.username || target.password) {
      throw new Error("Use a product URL on " + store.origin + ".");
    }
    const response = await admin(`connection?site=${encodeURIComponent(site)}`, {
      product_path: target.pathname + target.search,
    });
    if (byId("sites").value !== site) return;
    const link = byId("testConnectionLink");
    link.href = response.url;
    link.hidden = false;
    delete result.dataset.state;
    byId("ruleFromConnection").hidden = true;
    result.textContent = "Open the product page above. The result updates here automatically. The link expires in 10 minutes.";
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
      const fix = response.mount_found && response.product_detected ? "Installation verified."
        : "Check that the product marker and widget container from the installation code are on this page, then create a new test link.";
      result.textContent = bits.join(" · ") + ". " + fix;
      result.dataset.state = response.mount_found && response.product_detected ? "passed" : "needs-attention";
      checkedProduct = response.product_id || "";
      byId("ruleFromConnection").hidden = !checkedProduct;
      if (response.mount_found && response.product_detected &&
          document.querySelector('[data-view="products"][aria-current="page"]')) {
        loadConnectedProducts().catch(showError);
      }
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
  status.dataset.state = result.status || "idle";
  for (const id of ["checkRakutenFtp", "syncRakutenSftp"]) {
    byId(id).disabled = !result.available || result.status === "running";
  }
  byId("sftpSetupStatus").textContent = result.sftp_configured
    ? "Server connection ready. Leave the fields blank to use it."
    : "Enter your Rakuten FTP credentials to continue.";
  const feeds = byId("sftpFeedResults");
  feeds.replaceChildren();
  if (result.feeds?.length) feeds.append(table(["Feed", "Status", "Products"],
    result.feeds.map((feed) => [feed.feed, feed.status, feed.products ?? "—"])));
  if (!result.available) status.textContent = "The Rakuten catalog worker is unavailable on this server.";
  else if (result.status === "idle") status.textContent = "";
  else if (result.status === "running") {
    const mid = result.mid ? ` · MID ${result.mid}` : "";
    const task = {
      partnerships: "Partnerships · comparing the full active advertiser list with the saved list",
      products: "Product Search · updating matching products, prices and availability",
      creatives: "Link Locator · updating text links and banners",
      sftp: "FTP · importing newer catalog snapshots",
      "ftp-check": "FTP · connecting and listing catalog files",
    }[result.action] || "Refreshing Rakuten data";
    const elapsed = result.started_at ? ` · ${Math.max(1, Math.floor(Date.now() / 1000 - result.started_at))} sec` : "";
    status.textContent = `${task}${mid}${elapsed}. Saved catalog data stays available while this runs.`;
  }
  else if (result.status === "error") status.textContent = result.error;
  else {
    const unit = {products: "reported matches", creatives: "text links and banners", partnerships: "active advertisers",
      sftp: "imported feeds", "ftp-check": "available feed files"}[result.action];
    if (result.action === "partnerships") {
      const added = result.added || [];
      const removed = result.removed || [];
      const changed = [
        added.length ? `Added: ${added.map((row) => `${row.name} (MID ${row.mid})`).join(", ")}` : "No new advertisers",
        removed.length ? `Removed: ${removed.map((row) => `${row.name} (MID ${row.mid})`).join(", ")}` : "No advertisers removed",
      ].join(" · ");
      status.textContent = `${result.status === "partial" ? "Partial refresh" : "Refresh complete"} · ${result.count} active${result.total ? ` of ${result.total}` : ""} · ${changed}`;
    } else {
      status.textContent = `${result.status === "partial" ? "Partial refresh" : "Refresh complete"} · ${result.count} ${unit}${result.pages ? ` · ${result.pages} pages` : ""}`;
    }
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
byId("rakutenFtpForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter;
  const fields = Object.fromEntries(new FormData(event.currentTarget));
  const ftp = Object.values(fields).some(Boolean) ? fields : undefined;
  button.disabled = true;
  try {
    renderRefreshStatus(await admin("partner-refresh", {action: button.value, ftp}));
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(readRefreshStatus, 3000);
  } catch (error) {
    byId("partnerRefreshStatus").textContent = error.message;
    button.disabled = false;
  }
});
refreshForm.elements.namedItem("action").addEventListener("change", (event) => {
  const partners = event.target.value === "partnerships";
  byId("refreshAdvertiser").hidden = partners;
  refreshForm.elements.namedItem("mid").disabled = partners;
});
refreshForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const body = Object.fromEntries(new FormData(refreshForm));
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
    body.widget_appearance = widgetAppearance();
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
    body.analytics_enabled = field("analytics_enabled").checked;
    body.scenarios_enabled = field("scenarios_enabled").checked;
    if (occasionLibrary) {
      const selected = selectedOccasions || new Set(occasionLibrary.defaults);
      body.selected_scenarios = occasionLibrary.options.filter((row) => row.enabled !== false && selected.has(row.id)).map((row) => row.id);
    }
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
const modeDialog = byId("storeModeDialog");
const deleteDialog = byId("deleteStoreDialog");
const selectedStore = () => sites.find((site) => site.site_id === byId("sites").value);
byId("storeMode").addEventListener("click", () => {
  const store = selectedStore();
  if (!store) return;
  byId("storeModeChoice").value = store.preview ? "test" : "published";
  byId("storeModeStatus").textContent = "";
  modeDialog.showModal();
});
byId("cancelStoreMode").addEventListener("click", () => modeDialog.close());
byId("storeModeForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const store = selectedStore();
  if (!store) return;
  event.submitter.disabled = true;
  try {
    const result = await admin(`store-mode?site=${encodeURIComponent(store.site_id)}`, {preview: byId("storeModeChoice").value === "test"});
    sites = await admin("sites");
    await select();
    modeDialog.close();
    if (result.pending_verification) byId("message").textContent = "Publishing approved. Retailer links will go live after the first product is verified.";
  } catch (error) {
    byId("storeModeStatus").textContent = error.message;
  } finally {
    event.submitter.disabled = false;
  }
});
byId("deleteStore").addEventListener("click", () => {
  const store = selectedStore();
  if (!store) return;
  byId("deleteStoreLabel").textContent = `Type ${store.site_id} to confirm deletion.`;
  byId("deleteStoreInput").value = "";
  byId("deleteStoreStatus").textContent = "";
  deleteDialog.showModal();
});
byId("cancelDeleteStore").addEventListener("click", () => deleteDialog.close());
byId("deleteStoreForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const store = selectedStore();
  if (!store) return;
  const confirmation = byId("deleteStoreInput").value;
  const status = byId("deleteStoreStatus");
  if (confirmation !== store.site_id) {
    status.textContent = "Enter the exact store ID shown above.";
    return;
  }
  event.submitter.disabled = true;
  try {
    await admin(`delete-store?site=${encodeURIComponent(store.site_id)}`, {confirmation});
    deleteDialog.close();
    await load();
    byId("signInStatus").textContent = "Store deleted.";
  } catch (error) {
    status.textContent = error.message;
    if (!deleteDialog.open) byId("signInStatus").textContent = error.message;
  } finally {
    event.submitter.disabled = false;
  }
});

const consoleHeader = document.querySelector("body > header");
const landingMenu = byId("landingMenuToggle");
const landingNav = byId("landingNav");
const closeLandingMenu = () => landingMenu.setAttribute("aria-expanded", "false");
landingMenu.addEventListener("click", () => {
  landingMenu.setAttribute("aria-expanded", String(landingMenu.getAttribute("aria-expanded") !== "true"));
});
landingNav.addEventListener("click", (event) => {
  if (event.target.closest("a")) closeLandingMenu();
});
document.addEventListener("click", (event) => {
  if (!consoleHeader.contains(event.target)) closeLandingMenu();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && landingMenu.getAttribute("aria-expanded") === "true") {
    closeLandingMenu();
    landingMenu.focus();
  }
});
window.matchMedia("(max-width: 800px)").addEventListener("change", closeLandingMenu);
const updateHeaderShadow = () => consoleHeader.classList.toggle("is-scrolled", window.scrollY > 2);
window.addEventListener("scroll", updateHeaderShadow, {passive: true});
updateHeaderShadow();

const landingSlides = [...document.querySelectorAll("[data-landing-slide]")];
const landingDots = [...document.querySelectorAll("[data-landing-index]")];
let landingIndex = 0;
function showLandingSlide(index) {
  landingIndex = (index + landingSlides.length) % landingSlides.length;
  landingSlides.forEach((slide, position) => { slide.hidden = position !== landingIndex; });
  landingDots.forEach((dot, position) => {
    if (position === landingIndex) dot.setAttribute("aria-current", "true");
    else dot.removeAttribute("aria-current");
  });
}
byId("landingPrevious").addEventListener("click", () => showLandingSlide(landingIndex - 1));
byId("landingNext").addEventListener("click", () => showLandingSlide(landingIndex + 1));
for (const dot of landingDots) dot.addEventListener("click", () => showLandingSlide(Number(dot.dataset.landingIndex)));
if (!document.body.classList.contains("public-landing")) {
  load().catch((error) => { byId("signInStatus").textContent = error.message; });
}
const layoutDemo = byId("landingLayoutDemo");
const registrationPlatform = byId("registerForm").elements.namedItem("platform");
const registrationShopifyHelp = byId("registrationShopifyHelp");
const shopifyGuide = byId("shopify-guide");
function showShopifyGuide(open) {
  shopifyGuide.hidden = !open;
  registrationShopifyHelp.setAttribute("aria-expanded", String(open));
}
function updateRegistrationGuide() {
  registrationShopifyHelp.hidden = registrationPlatform.value !== "shopify";
  if (registrationShopifyHelp.hidden) showShopifyGuide(false);
}
registrationPlatform.addEventListener("change", updateRegistrationGuide);
registrationShopifyHelp.addEventListener("click", (event) => {
  event.preventDefault();
  showShopifyGuide(true);
  shopifyGuide.scrollIntoView({block: "start"});
});
if (location.hash === "#shopify-guide") {
  registrationPlatform.value = "shopify";
  showShopifyGuide(true);
  requestAnimationFrame(() => shopifyGuide.scrollIntoView({block: "start"}));
}
byId("addShopifyStore").addEventListener("click", (event) => {
  event.preventDefault();
  registrationPlatform.value = "shopify";
  updateRegistrationGuide();
  showShopifyGuide(false);
  if (location.hash === "#shopify-guide") history.replaceState(null, "", "#registration");
  byId("registration").scrollIntoView({
    behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
    block: "start",
  });
  byId("registerForm").elements.namedItem("origin").focus({preventScroll: true});
});
updateRegistrationGuide();
const layoutChoices = [...layoutDemo.querySelectorAll("[data-layout-demo]")];
const publicLanding = document.body.classList.contains("public-landing");
let landingWidgetRequested = false;
function loadLandingWidget() {
  if (!publicLanding || landingWidgetRequested) return;
  landingWidgetRequested = true;
  const script = document.createElement("script");
  script.src = new URL("sdk.js", appRoot);
  script.dataset.site = "local-demo";
  script.dataset.landingDemo = "true";
  script.dataset.previewLayout = layoutDemo.dataset.layout;
  script.addEventListener("load", () => window.BuyGet?.setDemoLayout(layoutDemo.dataset.layout));
  script.addEventListener("error", () => {
    landingWidgetRequested = false;
    byId("landingOfferMount").textContent = "Partner offers could not load. Choose a layout to try again.";
    script.remove();
  });
  document.head.append(script);
}
if (publicLanding && "IntersectionObserver" in window) {
  const observer = new IntersectionObserver(([entry]) => {
    if (!entry.isIntersecting) return;
    observer.disconnect();
    loadLandingWidget();
  }, {rootMargin: "160px"});
  observer.observe(layoutDemo);
} else if (publicLanding) loadLandingWidget();
for (const button of layoutChoices) button.addEventListener("click", () => {
  layoutDemo.dataset.layout = button.dataset.layoutDemo;
  for (const choice of layoutChoices) choice.setAttribute("aria-pressed", String(choice === button));
  if (window.BuyGet?.setDemoLayout) window.BuyGet.setDemoLayout(layoutDemo.dataset.layout);
  else loadLandingWidget();
});
for (const link of document.querySelectorAll("[data-scroll-registration]")) link.addEventListener("click", (event) => {
  event.preventDefault();
  byId("registration").scrollIntoView({block: "start",
    behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth"});
  byId("registerForm").elements.namedItem("origin").focus({preventScroll: true});
});
