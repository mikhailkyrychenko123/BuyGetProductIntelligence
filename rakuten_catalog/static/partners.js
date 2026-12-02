"use strict";

const byId = (id) => document.getElementById(id);
const pageSize = 50;
const uncategorized = "Без категории";
let partners = [];
let selected = null;
let offset = 0;
let request = 0;

async function getJson(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

function webUrl(value) {
  if (typeof value !== "string" || !/^https?:\/\//i.test(value) || /[\s\x00-\x1f]/.test(value)) return "";
  try {
    const parsed = new URL(value);
    return parsed.username || parsed.password ? "" : value;
  } catch {
    return "";
  }
}

function itemCard(item) {
  const card = document.createElement("article");
  card.className = "storefront-item";
  const href = webUrl(item.affiliate_url);
  const title = document.createElement(href ? "a" : "strong");
  if (href) {
    title.setAttribute("href", href);
    title.target = "_blank";
    title.rel = "sponsored noopener";
  }
  const imageUrl = webUrl(item.image_url);
  if (imageUrl) {
    const image = document.createElement("img");
    image.src = imageUrl;
    image.alt = "";
    image.loading = "lazy";
    title.append(image);
  }
  title.append(document.createTextNode(item.title));
  card.append(title);
  const meta = document.createElement("small");
  meta.textContent = [
    item.category, [item.price, item.currency].filter(Boolean).join(" "),
    item.kind === "product" ? item.availability || "Наличие не указано" : "",
  ].filter(Boolean).join(" · ");
  card.append(meta);
  const impressionUrl = webUrl(item.impression_url);
  if (href && impressionUrl) {
    const pixel = document.createElement("img");
    pixel.src = impressionUrl;
    pixel.width = pixel.height = 1;
    pixel.alt = "";
    pixel.loading = "lazy";
    card.append(pixel);
  }
  return card;
}

async function loadItems() {
  const id = ++request;
  byId("items").replaceChildren();
  byId("range").textContent = "";
  byId("previous").disabled = byId("next").disabled = true;
  byId("merchant").textContent = selected?.name || "Партнёрские витрины";
  byId("kind").disabled = !selected;
  byId("syncProducts").disabled = byId("syncCreatives").disabled = selected?.advertiser_status !== "active";
  if (!selected) return;
  if (selected.advertiser_status !== "active") {
    byId("range").textContent = "Рекламодатель неактивен по выгрузке Rakuten";
    return;
  }
  const params = new URLSearchParams({
    network: selected.network, mid: selected.merchant_id, kind: byId("kind").value, offset,
  });
  try {
    const {items, total} = await getJson(`/api/storefront?${params}`);
    if (id !== request) return;
    byId("items").replaceChildren(...items.map(itemCard));
    byId("range").textContent = total ? `${offset + 1}–${offset + items.length} из ${total}` : "Материалы этого формата пока не загружены";
    byId("previous").disabled = offset === 0;
    byId("next").disabled = offset + pageSize >= total;
  } catch (error) {
    if (id === request) byId("range").textContent = error.message;
  }
}

function renderPartners() {
  const category = byId("category").value;
  const query = byId("search").value.trim().toLowerCase();
  const visible = partners.filter((partner) =>
    (!category || partner.categories.includes(category)) &&
    `${partner.name} ${partner.merchant_id}`.toLowerCase().includes(query));
  if (!visible.includes(selected)) {
    selected = visible[0] || null;
    offset = 0;
  }
  byId("partnerCount").textContent = `${visible.length} из ${partners.length}`;
  byId("partners").replaceChildren(...visible.map((partner) => {
    const button = document.createElement("button");
    button.className = "button quiet";
    button.textContent = partner.name;
    button.setAttribute("aria-pressed", String(partner === selected));
    button.addEventListener("click", () => {
      selected = partner;
      offset = 0;
      renderPartners();
    });
    return button;
  }));
  loadItems();
}

async function loadPartners() {
  partners = (await getJson("/api/partners")).map((partner) => ({
    ...partner, categories: partner.category ? JSON.parse(partner.category) : [partner.storefront_category || uncategorized],
  }));
  const categories = [...new Set(partners.flatMap((partner) => partner.categories))].sort();
  byId("category").replaceChildren(new Option("Все категории", ""), ...categories.map((category) => new Option(category, category)));
  byId("message").textContent = partners.length ? "" : "Загрузите список активных партнёров Rakuten.";
  renderPartners();
}

byId("category").addEventListener("change", renderPartners);
byId("search").addEventListener("input", renderPartners);
byId("kind").addEventListener("change", () => { offset = 0; loadItems(); });
byId("previous").addEventListener("click", () => { offset -= pageSize; loadItems(); });
byId("next").addEventListener("click", () => { offset += pageSize; loadItems(); });
byId("syncPartners").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter;
  const action = button.value;
  button.disabled = true;
  byId("message").textContent = "Получаю активные партнёрства…";
  try {
    await getJson(`/api/${action}`, {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({token: byId("token").value.trim(), mid: selected?.merchant_id, mode: "store", force: true}),
    });
    if (action === "partners") {
      await loadPartners();
    } else if (action === "creatives") {
      byId("message").textContent = "Ссылки и баннеры обновлены.";
      await loadItems();
    } else {
      let progress;
      do {
        await new Promise((resolve) => setTimeout(resolve, 1000));
        progress = await getJson("/api/progress");
        byId("message").textContent = progress.errors?.at(-1)?.error || progress.message;
      } while (progress.running);
      await loadItems();
    }
  } catch (error) {
    byId("message").textContent = error.message;
  } finally {
    button.disabled = false;
    byId("token").value = "";
  }
});
loadPartners().catch((error) => { byId("message").textContent = error.message; });
