(() => {
  "use strict";
  const script = document.currentScript;
  if (!script?.dataset.site || window.BuyGet) return;
  const base = new URL(".", script.src).href.replace(/\/$/, "");
  const site = script.dataset.site;
  const storageKey = `buyget:${site}`;
  const productActions = new Set(["image_opened", "video_played", "variant_selected", "description_opened",
    "specifications_opened", "reviews_opened", "wishlist_added", "wishlist_removed", "share_clicked"]);
  const pageEvents = new Set(["page_viewed", "page_engagement", "scroll_depth", "search_results_viewed", "checkout_started"]);
  let settings;
  let product;
  let mount;
  let observer;
  let consent = false;
  let shown = new Set();
  const collection = new Map();
  let collectionView;
  let session = "";
  let generation = 0;
  let initialized = false;
  let navigation = location.pathname;
  let lastActivity = 0;
  let activeFrom = null;
  let activeMs = 0;
  let higherDepth = 0;
  const engagementTimer = 15000;

  async function api(path, params = {}, options = {}) {
    const query = new URLSearchParams({site, ...params});
    const response = await fetch(`${base}/v1/${path}?${query}`, {credentials: "omit", ...options});
    if (!response.ok) throw new Error(`BuyGet HTTP ${response.status}`);
    return response.json();
  }

  function send(type, fields = {}) {
    if (!consent || (!product && !pageEvents.has(type)) || !session) return;
    const event = {version: 1, event_id: crypto.randomUUID(), session_id: session, type, product_id: product?.id || "", ...fields};
    api("events", {}, {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(event), keepalive: true,
    }).catch(() => {});
  }

  function once(type, fields = {}) {
    const key = JSON.stringify([type, fields]);
    if (!consent || shown.has(key)) return;
    shown.add(key);
    send(type, fields);
  }

  function flushEngagement(stop = false) {
    if (!consent) return;
    const now = performance.now();
    if (activeFrom !== null) activeMs += Math.max(0, Math.min(now, lastActivity + 60000) - activeFrom);
    activeFrom = stop || document.hidden ? null : now;
    const seconds = Math.min(30, Math.floor(activeMs / 1000));
    if (seconds > 0) {
      activeMs -= seconds * 1000;
      send("page_engagement", {active_seconds: seconds});
    }
  }

  function markActivity() {
    if (!consent) return;
    const now = performance.now();
    if (!document.hidden && (activeFrom === null || now - lastActivity > 60000)) {
      if (activeFrom !== null) flushEngagement();
      activeFrom = now;
    }
    lastActivity = now;
  }

  let scrollPending = false;
  window.addEventListener("scroll", () => {
    if (!consent || scrollPending) return;
    scrollPending = true;
    requestAnimationFrame(() => {
      scrollPending = false;
      if (!consent) return;
      markActivity();
      const distance = document.documentElement.scrollHeight - innerHeight;
      if (distance <= 0) return;
      const depth = Math.min(100, Math.floor((scrollY + 1) / distance * 4) * 25);
      while (higherDepth < depth) {
        higherDepth += 25;
        send("scroll_depth", {depth: higherDepth});
      }
    });
  }, {passive: true});
  document.addEventListener("pointerdown", markActivity, {passive: true});
  document.addEventListener("keydown", markActivity);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) flushEngagement(true);
    else markActivity();
  });
  window.addEventListener("pagehide", () => flushEngagement(true));
  window.addEventListener("pageshow", markActivity);
  window.setInterval(flushEngagement, engagementTimer);
  document.addEventListener("click", (event) => {
    const node = event.target instanceof Element ? event.target.closest("[data-buyget-action]") : null;
    const action = node?.dataset.buygetAction;
    if (node?.matches("summary") && node.parentElement?.matches("details[open]")) return;
    if (productActions.has(action)) send("product_action", {action});
  });

  function trackVisible() {
    observer?.disconnect();
    if (!consent || !mount?.childElementCount || !("IntersectionObserver" in window)) return;
    const trackedGeneration = generation;
    observer = new IntersectionObserver((entries, activeObserver) => {
      if (trackedGeneration !== generation || activeObserver !== observer) return;
      for (const entry of entries) {
        if (!entry.isIntersecting || entry.intersectionRatio < 0.15) continue;
        const element = entry.target;
        if (element.dataset.offer) once("offer_impression", {offer_id: element.dataset.offer});
        else if (element.dataset.bundle) once("bundle_impression", {bundle_id: element.dataset.bundle});
        else once("widget_impression");
        activeObserver.unobserve(element);
      }
    }, {threshold: 0.15});
    observer.observe(mount.firstElementChild);
    mount.querySelectorAll("[data-offer], [data-bundle]").forEach((element) => observer.observe(element));
  }

  function element(tag, text) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    return node;
  }

  function ownUrl(value) {
    if (!value) return "";
    try {
      const url = new URL(value, location.href);
      return url.origin === location.origin && /^https?:$/.test(url.protocol) && !url.username && !url.password ? url.href : "";
    } catch {
      return "";
    }
  }

  function renderCollection() {
    if (!collectionView) return;
    collectionView.replaceChildren(element("summary", `Saved collection (${collection.size})`));
    if (!collection.size) {
      collectionView.append(element("p", "Save a product or an offer to start your collection."));
      return;
    }
    for (const [type, label] of [["own", "From this store"], ["partner", "Partner offers"]]) {
      const group = [...collection.values()].filter((item) => item.type === type);
      if (!group.length) continue;
      const list = element("ul");
      collectionView.append(element("h3", label), list);
      for (const item of group) {
        const row = element("li");
        const link = element(item.url ? "a" : "span", item.title);
        if (item.url) link.setAttribute("href", item.url);
        if (type === "partner" && item.url) {
          link.target = "_blank";
          link.rel = "sponsored noopener";
          link.addEventListener("click", () => send("offer_clicked", {offer_id: item.id, product_id: item.productId}));
        }
        row.append(link);
        list.append(row);
      }
    }
    if (product.checkoutUrl && [...collection.values()].some((row) => row.type === "own")) {
      const checkout = element("a", "Go to this store’s checkout");
      checkout.href = product.checkoutUrl;
      checkout.addEventListener("click", () => send("checkout_started"));
      collectionView.append(element("p", "Add store items to the store’s cart before checkout."), checkout);
    }
  }

  function offerCard(offer, preview) {
    const validUrl = typeof offer.affiliate_url === "string" && /^https?:\/\/[^\s]+$/i.test(offer.affiliate_url);
    if (!validUrl && !preview) return null;
    const link = element(validUrl ? "a" : "strong", offer.title);
    if (validUrl) {
    link.setAttribute("href", offer.affiliate_url);
    link.target = "_blank";
    link.rel = "sponsored noopener";
    link.addEventListener("click", () => send("offer_clicked", {offer_id: offer.id}));
    link.addEventListener("auxclick", (event) => {
      if (event.button === 1) send("offer_clicked", {offer_id: offer.id});
    });
    }
    const row = element("li");
    row.dataset.offer = offer.id;
    const details = [offer.merchant, [offer.price, offer.currency].filter(Boolean).join(" ")].filter(Boolean);
    const toggle = element("button");
    toggle.type = "button";
    const label = () => {
      toggle.textContent = collection.has(offer.id) ? "Remove from collection" : "Save to collection";
      toggle.setAttribute("aria-pressed", String(collection.has(offer.id)));
    };
    label();
    toggle.addEventListener("click", () => {
      const saved = collection.has(offer.id);
      if (saved) collection.delete(offer.id);
      else collection.set(offer.id, {type: "partner", title: offer.title, url: offer.affiliate_url, id: offer.id, productId: product.id});
      send(saved ? "collection_item_removed" : "collection_item_saved", {offer_id: offer.id});
      label();
      renderCollection();
    });
    row.append(link, element("small", details.join(" · ")), toggle);
    return row;
  }

  function render(result) {
    mount.replaceChildren();
    const items = result.offers.map((offer) => offerCard(offer, result.preview)).filter(Boolean);
    if (!items.length) return;
    if (!document.querySelector("link[data-buyget-styles]")) {
      const stylesheet = element("link");
      stylesheet.rel = "stylesheet";
      stylesheet.href = `${base}/widget.css`;
      stylesheet.dataset.buygetStyles = "";
      document.head.append(stylesheet);
    }
    const panel = element("section");
    panel.className = "buyget-widget";
    panel.append(element("h2", "Complete your set"), element("p", result.preview
      ? "Pilot preview. Retailer links are disabled."
      : "We may earn a commission from partner links. Each partner handles its own checkout."));
    const ownKey = `own:${product.id}`;
    if (product.title) {
      const save = element("button");
      save.type = "button";
      const update = () => { save.textContent = collection.has(ownKey) ? "Remove this product from collection" : "Save this product to collection"; };
      save.addEventListener("click", () => {
        if (collection.has(ownKey)) collection.delete(ownKey);
        else collection.set(ownKey, {type: "own", title: product.title, url: product.url});
        update();
        renderCollection();
      });
      update();
      panel.append(save);
    }
    const list = element("ul");
    list.append(...items);
    if (result.bundle) {
      const bundle = element("details");
      bundle.dataset.bundle = result.bundle.id;
      bundle.append(element("summary", result.bundle.title), list);
      bundle.addEventListener("toggle", () => {
        if (bundle.open) send("bundle_opened", {bundle_id: result.bundle.id});
      });
      panel.append(bundle);
    } else {
      panel.append(list);
    }
    collectionView = element("details");
    panel.append(collectionView);
    renderCollection();
    mount.append(panel);
    trackVisible();
  }

  function detectProduct() {
    const declared = document.querySelector("[data-buyget-product-id]");
    if (declared?.dataset.buygetProductId) return {
      id: declared.dataset.buygetProductId, title: declared.dataset.buygetProductTitle || document.querySelector("h1")?.textContent,
      url: declared.dataset.buygetProductUrl, checkoutUrl: declared.dataset.buygetCheckoutUrl,
    };
    if (settings.platform === "woocommerce") return null;
    const candidates = (value) => {
      if (Array.isArray(value)) return value.flatMap(candidates);
      if (!value || typeof value !== "object") return [];
      return [value, ...candidates(value["@graph"]), ...candidates(value.mainEntity)];
    };
    for (const schema of document.querySelectorAll('script[type="application/ld+json"]')) {
      try {
        const match = candidates(JSON.parse(schema.textContent)).find((entry) =>
          [entry["@type"]].flat().some((type) => typeof type === "string" && /(?:^|\/)Product$/.test(type)) &&
          (entry.sku || entry.productID));
        if (match) return {id: String(match.sku || match.productID), title: match.name, url: match.url};
      } catch { /* Invalid markup on this page. */ }
    }
    return null;
  }

  async function setProduct(value, pageChanged = false) {
    const next = value?.id == null ? "" : String(value.id);
    if (initialized && !pageChanged && next === (product?.id || "")) return;
    initialized = true;
    flushEngagement();
    activeMs = 0;
    higherDepth = 0;
    const current = ++generation;
    observer?.disconnect();
    mount?.replaceChildren();
    collectionView = null;
    product = next && next.length <= 160 ? {id: next, title: typeof value.title === "string" ? value.title.slice(0, 160) : "",
      url: ownUrl(value.url) || ownUrl(location.pathname), checkoutUrl: ownUrl(value.checkoutUrl)} : null;
    shown = new Set();
    once("page_viewed");
    if (!product) return;
    once("product_viewed");
    if (!settings.enabled || !mount) return;
    try {
      const result = await api("offers", {product: product.id});
      if (current === generation) render(result);
    } catch { /* Keep the merchant's page usable while BuyGet is unavailable. */ }
  }

  function setConsent(granted) {
    if (granted === true && !consent && typeof crypto.randomUUID === "function") {
      try {
        session = sessionStorage.getItem(storageKey) || crypto.randomUUID();
        sessionStorage.setItem(storageKey, session);
      } catch {
        session = crypto.randomUUID();
      }
      consent = true;
      markActivity();
      if (initialized) once("page_viewed");
      if (product) once("product_viewed");
      trackVisible();
    } else if (granted !== true && consent) {
      observer?.disconnect();
      try { sessionStorage.removeItem(storageKey); } catch { /* Restricted storage. */ }
      consent = false;
      session = "";
      shown = new Set();
      activeFrom = null;
      activeMs = 0;
      higherDepth = 0;
    }
  }

  const ready = api("config").then(async (config) => {
    settings = config;
    try { mount = document.querySelector(settings.mount); } catch { /* Invalid storefront selector. */ }
    await setProduct(detectProduct());
  }).catch(() => {});
  window.BuyGet = {
    setConsent,
    setProduct: (value) => ready.then(() => {
      if (!settings) return;
      const pageChanged = navigation !== location.pathname;
      navigation = location.pathname;
      try { mount = document.querySelector(settings.mount); } catch { mount = null; }
      return setProduct(value, pageChanged);
    }),
    track: (type, fields = {}) => {
      if (type === "checkout_started") send(type);
      if (type === "product_added_to_cart" || type === "product_removed_from_cart") {
        const quantity = fields.quantity ?? 1;
        if (Number.isInteger(quantity) && quantity >= 1 && quantity <= 100000) send(type, {quantity});
      }
      if (type === "product_action" && productActions.has(fields.action)) send(type, {action: fields.action});
      if (type === "search_results_viewed" && Number.isInteger(fields.result_count) && fields.result_count >= 0 && fields.result_count <= 1000000) {
        send(type, {result_count: fields.result_count});
      }
    },
  };
  document.dispatchEvent(new Event("buyget:ready"));
})();
