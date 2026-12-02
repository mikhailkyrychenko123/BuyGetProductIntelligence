"use strict";

const byId = (name) => document.getElementById(name);
const form = byId("settings");
const field = (name) => form.elements.namedItem(name);
const appRoot = new URL(".", document.currentScript.src);
let sites = [];
const eventLabels = {
  page_viewed: "Page view", product_viewed: "Product view", page_engagement: "Active engagement",
  scroll_depth: "Scroll depth", product_action: "Product interaction", search_results_viewed: "Search results",
  widget_impression: "Widget impression", offer_impression: "Offer impression", offer_clicked: "Offer click",
  bundle_impression: "Bundle impression", bundle_opened: "Bundle opened", collection_item_saved: "Saved to collection",
  collection_item_removed: "Removed from collection", product_added_to_cart: "Added to cart",
  product_removed_from_cart: "Removed from cart", checkout_started: "Checkout started", purchase_completed: "Confirmed purchase",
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

async function analytics() {
  const id = byId("sites").value;
  byId("analytics").replaceChildren();
  if (!id) return;
  const {events, products, offers, engagement, actions, recent} = await admin(`analytics?site=${encodeURIComponent(id)}`);
  if (byId("sites").value !== id) return;
  if (!events.length) {
    byId("analytics").textContent = "No events yet.";
    return;
  }
  const overview = document.createElement("p");
  overview.textContent = `${engagement.sessions} sessions · ${engagement.active_seconds} seconds engaged · ${engagement.full_scroll_sessions} sessions reached the bottom`;
  byId("analytics").replaceChildren(overview,
    table(["Event", "Events", "Sessions"], events.map((row) => [eventLabels[row.event_type] || row.event_type, row.events, row.sessions])),
    table(["Product", "Views", "Cart adds", "Clicks", "Saves"], products.map((row) => [row.product_id, row.views, row.adds, row.clicks, row.saves])),
  );
  if (offers.length) byId("analytics").append(table(["Product", "Offer", "Impressions", "Clicks", "Saves"],
    offers.map((row) => [row.product_id, row.offer_id, row.impressions, row.clicks, row.saves])));
  if (actions.length) byId("analytics").append(table(["Product interaction", "Events"],
    actions.map((row) => [actionLabels[row.action] || row.action, row.events])));
  const timeline = document.createElement("h3");
  timeline.textContent = "Recent events";
  byId("analytics").append(timeline, table(["Time", "Event", "Product", "Source"], recent.map((row) => [
    new Date(row.received_at * 1000).toLocaleString("en-US"), actionLabels[row.action] || eventLabels[row.event_type] || row.event_type,
    row.product_id || "—", row.source === "server" ? "Server" : "Browser",
  ])));
}

async function select() {
  const site = sites.find((record) => record.site_id === byId("sites").value);
  form.reset();
  byId("snippet").value = "";
  if (site) {
    for (const name of ["site_id", "origin", "platform", "mount", "limit"]) field(name).value = site[name];
    field("enabled").checked = site.enabled;
    field("preview").checked = site.preview === true;
    field("merchants").value = site.merchants.join(", ");
    field("rules").value = JSON.stringify(site.rules, null, 2);
    byId("snippet").value = `<script src="${new URL("sdk.js", appRoot)}" data-site="${site.site_id}" defer></script>`;
  }
  await analytics();
}

async function load(id) {
  sites = await admin("sites");
  byId("sites").replaceChildren(new Option("New store", ""), ...sites.map((site) => new Option(site.site_id, site.site_id)));
  byId("sites").value = id || sites[0]?.site_id || "";
  await select();
  try {
    const partners = await admin("partners");
    byId("partnerPicker").replaceChildren(...partners.map((partner) => {
      const button = document.createElement("button");
      const partnerId = `${partner.network}:${partner.id}`;
      button.type = "button";
      button.disabled = partner.status !== "active" || !partner.has_products;
      button.textContent = `${partner.name} · ${partner.network}${button.disabled ? " (unavailable)" : ""}`;
      button.addEventListener("click", () => {
        const ids = new Set(field("merchants").value.split(",").map((id) => id.trim()).filter(Boolean).map((id) => id.includes(":") ? id : `rakuten:${id}`));
        ids.add(partnerId);
        field("merchants").value = [...ids].join(", ");
      });
      return button;
    }));
  } catch {
    byId("partnerPicker").textContent = "Partner catalog unavailable.";
  }
}

const showError = (error) => { byId("message").textContent = error.message; };
byId("sites").addEventListener("change", () => select().catch(showError));
byId("refresh").addEventListener("click", () => analytics().catch(showError));
setInterval(() => {
  if (byId("live").checked && !document.hidden) analytics().catch(showError);
}, 10000);
byId("adminToken").addEventListener("change", () => load().catch(showError));
form.addEventListener("submit", async (event) => {
  event.preventDefault();
  event.submitter.disabled = true;
  try {
    const body = Object.fromEntries(new FormData(form));
    body.merchants = body.merchants.split(",").map((mid) => mid.trim()).filter(Boolean);
    body.rules = JSON.parse(body.rules);
    body.enabled = field("enabled").checked;
    body.preview = field("preview").checked;
    await admin("sites", body);
    await load(body.site_id);
    byId("message").textContent = "Settings saved.";
  } catch (error) {
    showError(error);
  } finally {
    event.submitter.disabled = false;
  }
});
load().catch(showError);
