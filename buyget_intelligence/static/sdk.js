(() => {
  "use strict";
  const script = document.currentScript;
  if (!script?.dataset.site || window.BuyGet) return;
  const base = new URL(".", script.src).href.replace(/\/$/, "");
  const site = script.dataset.site;
  const landingDemo = site === "local-demo" && script.dataset.landingDemo === "true";
  const storageKey = `buyget:${site}${landingDemo ? ":landing" : ""}`;
  const cartEventsEndpoint = script.dataset.buygetCartEvents;
  const productActions = new Set(["image_opened", "video_played", "variant_selected", "description_opened",
    "specifications_opened", "reviews_opened", "wishlist_added", "wishlist_removed", "share_clicked"]);
  const pageEvents = new Set(["page_viewed", "page_engagement", "scroll_depth", "search_results_viewed", "checkout_started",
    "collection_opened"]);
  let settings;
  let product;
  let mount;
  let observer;
  let consent = false;
  let shown = new Set();
  const collection = new Map();
  let collectionView;
  let collectionPanel;
  let collectionBackdrop;
  let collectionOpener;
  let collectionTab;
  let activeScenario = "";
  let scenarioRequest = 0;
  let session = "";
  let generation = 0;
  let initialized = false;
  let navigation = location.pathname;
  let lastActivity = 0;
  let activeFrom = null;
  let activeMs = 0;
  let higherDepth = 0;
  const engagementTimer = 15000;
  let cartRequest;
  let demoResult;
  let demoLayout = script.dataset.previewLayout;

  async function api(path, params = {}, options = {}) {
    const query = new URLSearchParams({site});
    if (landingDemo && path === "offers") query.set("display", "landing");
    for (const [name, values] of Object.entries(params)) {
      for (const value of Array.isArray(values) ? values : [values]) query.append(name, value);
    }
    const response = await fetch(`${base}/v1/${path}?${query}`, {credentials: "omit", ...options});
    if (!response.ok) throw new Error(`BuyGet HTTP ${response.status}`);
    return response.json();
  }

  function send(type, fields = {}) {
    if (!consent || settings?.analytics_enabled === false || product?.analytics === false || (!product && !fields.product_id && !pageEvents.has(type)) || !session) return Promise.resolve(null);
    const event = {version: 1, event_id: crypto.randomUUID(), session_id: session, type, product_id: product?.id || "",
      ...(activeScenario && {scenario: activeScenario}), ...fields};
    return api("events", {}, {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(event), keepalive: true,
    }).catch(() => null);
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
        if (element.dataset.offer) once("offer_impression", {offer_id: element.dataset.offer, placement: "carousel", scenario: activeScenario});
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

  function restoreCollection() {
    try {
      const saved = JSON.parse(localStorage.getItem(storageKey + ":collection") || sessionStorage.getItem(storageKey + ":collection") || "[]");
      if (!Array.isArray(saved)) return;
      for (const item of saved.slice(0, 25)) {
        if (!item || typeof item.id !== "string" || item.id.length > 160 || typeof item.title !== "string" ||
            typeof item.productId !== "string" || !["own", "partner"].includes(item.type)) continue;
        collection.set(item.id, {id: item.id, title: item.title.slice(0, 160), type: item.type,
          productId: item.productId.slice(0, 160), scenario: typeof item.scenario === "string" ? item.scenario : "",
          url: item.type === "own" ? ownUrl(item.url) : "", image: item.type === "own" ? safeImage(item.image) : "",
          available: item.type === "own"});
      }
    } catch { /* Collection remains usable in memory when storage is unavailable. */ }
  }

  function collectionChanged() {
    try {
      const snapshots = [...collection.values()].map((item) => ({
        id: item.id, title: item.title, type: item.type, productId: item.productId, scenario: item.scenario,
        ...(item.type === "own" && {url: item.url, image: item.image}),
      }));
      localStorage.setItem(storageKey + ":collection", JSON.stringify(snapshots));
      sessionStorage.removeItem(storageKey + ":collection");
    } catch { /* Collection remains usable in memory when storage is unavailable. */ }
    renderCollection();
    const width = Math.min(368, innerWidth * .38);
    const cartEdge = document.querySelector("form.cart, [data-buyget-purchase-controls]")?.getBoundingClientRect().right
      ?? mount?.getBoundingClientRect().right ?? innerWidth;
    if (!landingDemo && collectionPanel && collection.size && settings.saved_panel !== "manual" &&
        innerWidth >= 1200 && cartEdge < innerWidth - width && !script.dataset.buygetCheckout) {
      try {
        if (!localStorage.getItem(storageKey + ":drawer-seen")) openCollectionPanel();
      } catch { /* Open via the tab when storage is unavailable. */ }
    }
    mount?.dispatchEvent(new Event("buyget:collection-update"));
  }

  async function refreshSavedOffers() {
    const references = [...collection.values()].filter((item) => item.type === "partner").map((item) => item.id);
    if (!references.length) return;
    try {
      const latest = await api("collection", {id: references});
      for (const offer of latest) {
        const record = collection.get(offer.id);
        if (!record) continue;
        const affiliate = /^https?:\/\/[^\s]+$/i.test(offer.affiliate_url || "") ? offer.affiliate_url : "";
        Object.assign(record, {title: offer.title, price: offer.price, currency: offer.currency,
          image: safeImage(offer.image_url), url: affiliate, merchant: offer.merchant, available: true});
      }
      renderCollection();
    } catch { /* Do not restore stale retailer links when the catalog is unavailable. */ }
  }

  function syncNativeCart() {
    const endpoint = ownUrl(cartEventsEndpoint);
    if (!endpoint || !consent || cartRequest) return;
    const currentSession = session;
    cartRequest = fetch(endpoint, {
      method: "POST", credentials: "same-origin", headers: {"X-BuyGet-Events": "1"},
    }).then(async (response) => {
      if (!response.ok || !consent || currentSession !== session) return;
      const result = await response.json();
      if (!result.success || !Array.isArray(result.data)) return;
      const eligible = result.data.filter((event) => event.session_id === currentSession &&
        ["product_added_to_cart", "product_removed_from_cart", "cart_quantity_changed"].includes(event.type));
      const acknowledged = await Promise.all(eligible.map(async (event) => {
        const delivered = await send(event.type, {event_id: event.event_id, product_id: event.product_id,
          quantity: event.quantity, scenario: "", placement: "native_cart"});
        return delivered ? event.event_id : "";
      }));
      const ids = acknowledged.filter(Boolean);
      if (!ids.length || !consent || currentSession !== session) return;
      await fetch(endpoint, {method: "POST", credentials: "same-origin",
        headers: {"X-BuyGet-Events": "1", "Content-Type": "application/json"}, body: JSON.stringify({ack: ids})});
    }).catch(() => {}).finally(() => { cartRequest = null; });
  }

  function renderCollection() {
    if (!collectionView) return;
    collectionTab.textContent = `Saved finds (${collection.size})`;
    collectionTab.hidden = !collection.size || !collectionPanel.hidden;
    collectionView.replaceChildren();
    if (!collection.size) {
      collectionView.append(element("p", "Save a product or an offer to start your collection."));
      return;
    }
    for (const [type, label] of [["own", "From this store"], ["partner", "Partner offers"]]) {
      const group = [...collection.values()].filter((item) => item.type === type);
      if (!group.length) continue;
      const list = element("ul");
      list.className = "buyget-saved-list";
      collectionView.append(element("h3", label), list);
      for (const item of group) {
        const row = element("li");
        const entry = element(item.url ? "a" : "div");
        entry.className = "buyget-saved-entry";
        if (item.url) entry.href = item.url;
        if (type === "partner" && item.url) {
          entry.target = "_blank";
          entry.rel = "sponsored nofollow noopener";
          const track = () => send("offer_clicked", {offer_id: item.id, product_id: item.productId,
            scenario: item.scenario, placement: "collection"});
          entry.addEventListener("click", track);
          entry.addEventListener("auxclick", (event) => { if (event.button === 1) track(); });
        } else if (item.url) {
          entry.addEventListener("click", () => send("collection_store_item_clicked", {product_id: item.productId, placement: "collection"}));
        }
        if (item.image) {
          const image = element("img");
          image.alt = "";
          image.loading = "lazy";
          image.referrerPolicy = "no-referrer";
          image.className = "buyget-saved-image";
          if (type === "partner") {
            const placeholder = element("span");
            loadOfferImage(image, placeholder, {...item, image_url: item.image});
          } else {
            image.src = item.image;
            image.addEventListener("error", () => { image.hidden = true; });
          }
          entry.append(image);
        }
        const details = element("div");
        details.className = "buyget-saved-details";
        details.append(element("strong", item.title));
        if (item.merchant) details.append(element("small", item.merchant));
        if (item.price) details.append(element("small", formatPrice(item)));
        if (item.type === "partner" && item.available === false) details.append(element("small", "Offer currently unavailable"));
        const remove = element("button", "×");
        remove.className = "buyget-saved-remove";
        remove.setAttribute("aria-label", `Remove ${item.title} from saved items`);
        remove.type = "button";
        remove.addEventListener("click", () => {
          collection.delete(item.id);
          if (type === "partner") send("collection_item_removed", {offer_id: item.id, product_id: item.productId,
            scenario: item.scenario, placement: "collection"});
          else send("own_item_removed", {product_id: item.productId, placement: "collection"});
          collectionChanged();
        });
        entry.append(details);
        row.append(entry, remove);
        list.append(row);
      }
    }
    if (product?.checkoutUrl && [...collection.values()].some((row) => row.type === "own")) {
      const checkout = element("a", "Go to this store’s checkout");
      checkout.href = product.checkoutUrl;
      checkout.className = "buyget-checkout-link";
      checkout.addEventListener("click", () => send("collection_checkout_clicked",
        {collection_size: Math.min(collection.size, 200), placement: "collection"}));
      collectionView.append(element("p", "Add store items to the store’s cart before checkout."), checkout);
    }
  }

  function openCollectionPanel(event) {
    if (!collectionPanel.hidden) return;
    collectionOpener = event?.currentTarget || null;
    collectionPanel.hidden = false;
    collectionBackdrop.hidden = false;
    collectionTab.hidden = true;
    collectionTab.setAttribute("aria-expanded", "true");
    renderCollection();
    refreshSavedOffers();
    if (collectionOpener) collectionPanel.querySelector("button").focus();
    try { localStorage.setItem(storageKey + ":drawer-seen", "1"); } catch { /* Storage can be disabled. */ }
    send("collection_opened", {collection_size: collection.size});
  }

  function ensureWidgetStyles() {
    if (document.querySelector("link[data-buyget-styles]")) return;
    const stylesheet = element("link");
    stylesheet.rel = "stylesheet";
    stylesheet.href = `${base}/widget.css`;
    stylesheet.dataset.buygetStyles = "";
    document.head.append(stylesheet);
  }

  function offerLoading(message) {
    ensureWidgetStyles();
    const status = element("div");
    status.className = "buyget-offer-loading";
    status.setAttribute("role", "status");
    const logo = element("span");
    logo.className = "buyget-loading-mark";
    logo.setAttribute("aria-hidden", "true");
    status.append(logo, document.createTextNode(message));
    return status;
  }

  function mountCollectionPanel() {
    ensureWidgetStyles();
    collectionPanel = element("aside");
    collectionPanel.className = "buyget-widget buyget-saved-panel";
    collectionPanel.hidden = true;
    collectionPanel.setAttribute("aria-label", "Saved partner finds");
    const close = element("button", "×");
    close.className = "buyget-saved-close";
    close.setAttribute("aria-label", "Close saved items");
    close.type = "button";
    const dismiss = () => {
      collectionPanel.hidden = true;
      collectionBackdrop.hidden = true;
      collectionTab.setAttribute("aria-expanded", "false");
      renderCollection();
      if (collectionOpener?.isConnected && !collectionOpener.hidden) collectionOpener.focus();
      else if (!collectionTab.hidden) collectionTab.focus();
      collectionOpener = null;
    };
    close.addEventListener("click", dismiss);
    collectionBackdrop = element("div");
    collectionBackdrop.className = "buyget-saved-backdrop";
    collectionBackdrop.hidden = true;
    collectionBackdrop.setAttribute("aria-hidden", "true");
    collectionBackdrop.addEventListener("click", dismiss);
    document.addEventListener("keydown", (event) => {
      if (!collectionPanel.hidden && event.key === "Escape" && !event.defaultPrevented) {
        event.preventDefault();
        dismiss();
      }
    });
    collectionView = element("div");
    collectionPanel.append(close, element("h2", "Saved partner finds"), element("p", "Partner items are purchased separately."), collectionView);
    collectionTab = element("button");
    collectionTab.className = "buyget-saved-tab";
    collectionTab.type = "button";
    collectionTab.setAttribute("aria-expanded", "false");
    collectionTab.addEventListener("click", openCollectionPanel);
    document.body.append(collectionTab, collectionBackdrop, collectionPanel);
    renderCollection();
  }

  function formatPrice(item) {
    if (!item.price) return "Price unavailable";
    const amount = Number(item.price);
    if (!Number.isFinite(amount)) return [item.price, item.currency].filter(Boolean).join(" ");
    try {
      return new Intl.NumberFormat(undefined, {style: "currency", currency: item.currency, currencyDisplay: "code"}).format(amount);
    } catch {
      return [item.price, item.currency].filter(Boolean).join(" ");
    }
  }

  function safeImage(value) {
    try {
      const url = new URL(value);
      return url.protocol === "https:" && !url.username && !url.password ? url.href : "";
    } catch { return ""; }
  }

  function loadOfferImage(image, placeholder, offer) {
    const src = safeImage(offer.image_url);
    if (src && image.dataset.source === src && image.naturalWidth > 0) return;
    image.dataset.source = src;
    image.hidden = !src;
    placeholder.hidden = Boolean(src);
    image.onerror = () => {
      image.onerror = () => {
        image.hidden = true;
        placeholder.hidden = false;
      };
      image.src = `${base}/v1/thumbnail?${new URLSearchParams({site, id: offer.id})}`;
    };
    if (src && image.getAttribute("src") !== src) image.src = src;
    if (!src) image.removeAttribute("src");
  }

  function offerCard(group, preview) {
    const variants = group.variants?.length ? group.variants : [group];
    let offer = variants[0];
    const row = element("li");
    row.className = "buyget-offer";
    const media = element("a");
    media.className = "buyget-offer-media";
    media.setAttribute("aria-label", `Visit retailer for ${group.title}`);
    const titleLink = element("a", group.title);
    const title = element("h3");
    title.append(titleLink);
    const image = element("img");
    image.alt = "";
    image.loading = "lazy";
    image.referrerPolicy = "no-referrer";
    const placeholder = element("span", group.gift_card ? "Gift card" : "Partner offer");
    placeholder.className = "buyget-image-placeholder";
    if (landingDemo) {
      const artwork = {
        "1800Flowers.com": "895 411 82 62",
        "GABA Black 2x 50cl (500ml)": "1012 411 82 62",
        "Bullnose MDF Radiator Shelf": "1128 411 81 62",
        "324 MDF Wall Panel Moulding": "1243 411 82 62",
      }[group.title];
      if (artwork) {
        const svgNS = "http://www.w3.org/2000/svg";
        const crop = document.createElementNS(svgNS, "svg");
        const screenshot = document.createElementNS(svgNS, "image");
        crop.setAttribute("viewBox", artwork);
        crop.setAttribute("overflow", "hidden");
        crop.setAttribute("aria-hidden", "true");
        crop.style.cssText = "display:block;width:100%;height:auto";
        screenshot.setAttribute("href", base + "/story-demo-artwork.png");
        screenshot.setAttribute("width", "1920");
        screenshot.setAttribute("height", "1080");
        crop.append(screenshot);
        placeholder.replaceChildren(crop);
        placeholder.style.width = "100%";
      }
    }
    media.append(image, placeholder);
    const price = element("strong");
    price.className = "buyget-offer-price";
    const merchant = element("small");
    merchant.className = "buyget-offer-merchant";
    const availability = element("small");
    const terms = group.gift_card ? element("dialog") : null;
    const promotion = group.gift_card ? element("details") : null;
    const actions = element("div");
    actions.className = "buyget-offer-links";
    const link = element("a", "Visit ↗");
    link.className = "buyget-retailer-link";
    link.setAttribute("aria-label", `Visit retailer for ${group.title}`);
    const retailerLinks = [media, titleLink, link];
    const trackClick = () => send("offer_clicked", {offer_id: offer.id, placement: "carousel"});
    for (const anchor of retailerLinks) {
      anchor.target = "_blank";
      anchor.rel = "sponsored nofollow noopener";
      anchor.addEventListener("click", () => { if (anchor.hasAttribute("href")) trackClick(); });
      anchor.addEventListener("auxclick", (event) => {
        if (event.button === 1 && anchor.hasAttribute("href")) trackClick();
      });
    }
    const toggle = element("button");
    toggle.type = "button";
    toggle.className = "buyget-save-offer";
    const label = () => {
      toggle.textContent = collection.has(offer.id) ? "Remove from collection" : "Save to collection";
      toggle.disabled = !collection.has(offer.id) && collection.size >= 25;
      toggle.setAttribute("aria-pressed", String(collection.has(offer.id)));
    };
    label();
    toggle.addEventListener("click", () => {
      const saved = collection.has(offer.id);
      if (!saved && collection.size >= 25) return;
      if (saved) collection.delete(offer.id);
      else collection.set(offer.id, {type: "partner", title: group.title, url: offer.affiliate_url, id: offer.id,
        productId: product.id, price: offer.price, currency: offer.currency, merchant: offer.merchant,
        scenario: activeScenario, image: safeImage(offer.image_url), available: true});
      send(saved ? "collection_item_removed" : "collection_item_saved", {offer_id: offer.id, placement: "carousel"});
      label();
      collectionChanged();
      if (landingDemo && !saved && collectionPanel) openCollectionPanel(event);
    });
    function update() {
      row.dataset.offer = offer.id;
      price.textContent = formatPrice(offer);
      price.hidden = variants.length > 1 && price.textContent === variantPrice(offer);
      merchant.textContent = [offer.merchant, group.gift_card && (offer.card_details || group.card_details)?.market].filter(Boolean).join(" · ");
      availability.textContent = {"preorder": "Available for preorder", "backorder": "Available on backorder"}[offer.availability] || "";
      availability.hidden = !availability.textContent;
      loadOfferImage(image, placeholder, offer);
      const valid = !preview && /^https?:\/\/[^\s]+$/i.test(offer.affiliate_url || "");
      link.hidden = !valid;
      actions.hidden = !terms && !valid;
      for (const anchor of retailerLinks) {
        if (valid) anchor.setAttribute("href", offer.affiliate_url);
        else anchor.removeAttribute("href");
      }
      if (terms) updateTerms();
      if (promotion) updatePromotion();
      label();
    }
    row.append(media, title, merchant, price, availability);
    function variantPrice(variant) {
      return formatPrice({price: variant.face_value || variant.price, currency: variant.currency});
    }
    if (variants.length > 1) {
      const picker = element("select");
      picker.setAttribute("aria-label", `Amount for ${group.title}`);
      for (const [index, variant] of variants.entries()) {
        const option = element("option", variantPrice(variant));
        option.value = String(index);
        picker.append(option);
      }
      picker.addEventListener("change", () => {
        offer = variants[Number(picker.value)];
        update();
        send("offer_variant_selected", {offer_id: offer.id});
        trackVisible();
      });
      row.append(picker);
    }
    function updateTerms() {
      const details = offer.card_details || group.card_details || {};
      terms.replaceChildren(element("h3", "Where to use"), element("p", group.title));
      const close = element("button", "Close");
      close.type = "button";
      close.className = "buyget-terms-close";
      close.autofocus = true;
      close.addEventListener("click", () => terms.close());
      terms.append(close);
      const facts = element("dl");
      for (const [label, value] of [["Catalog market", details.market], ["Brand", details.brand]]) {
        if (value) facts.append(element("dt", label), element("dd", value));
      }
      if (facts.childElementCount) terms.append(facts);
      if (details.retailers?.length) {
        const brands = element("ul");
        for (const retailer of details.retailers) brands.append(element("li", retailer));
        terms.append(element("h4", "Listed redemption brands"), brands);
      } else if (details.description) terms.append(element("p", details.description));
      if (details.terms_url) {
        const source = element("a", "Official card terms");
        source.href = details.terms_url;
        source.target = "_blank";
        source.rel = "noopener noreferrer";
        source.addEventListener("click", () => send("offer_terms_source_clicked", {offer_id: offer.id}));
        terms.append(source);
      }
      terms.append(element("p", "Check the named brand and card terms. Multi-brand cards may require exchanging the card for a participating retailer’s eGift."));
    }
    if (terms) {
      terms.className = "buyget-terms-dialog";
      terms.setAttribute("aria-label", `Where to use ${group.title}`);
      const trigger = element("button", "Where to use");
      trigger.type = "button";
      trigger.className = "buyget-terms-trigger";
      trigger.setAttribute("aria-haspopup", "dialog");
      trigger.addEventListener("click", () => {
        terms.showModal();
        send("offer_terms_opened", {offer_id: offer.id});
      });
      actions.append(trigger);
      row.append(terms);
    }
    function updatePromotion() {
      const info = offer.promotion;
      promotion.replaceChildren();
      promotion.hidden = !info;
      if (!info) return;
      promotion.append(element("summary", info.label));
      if (info.code) promotion.append(element("p", `Code: ${info.code}`));
      promotion.append(element("p", info.restrictions), element("p", `Ends ${new Date(info.ends_at * 1000).toLocaleString()}`));
      const source = element("a", "Promotion terms");
      source.href = info.source_url;
      source.target = "_blank";
      source.rel = "noopener noreferrer";
      source.addEventListener("click", () => send("offer_terms_source_clicked", {offer_id: offer.id}));
      promotion.append(source);
    }
    if (promotion) {
      promotion.addEventListener("toggle", () => { if (promotion.open) send("offer_promotion_opened", {offer_id: offer.id}); });
      row.append(promotion);
    }
    actions.append(link);
    row.append(actions);
    if (settings.saved_panel !== "off") row.append(toggle);
    update();
    mount.addEventListener("buyget:collection-update", label, {signal: renderListeners.signal});
    return row;
  }

  let renderListeners = new AbortController();

  function carousel(items, comparison = false) {
    const section = element("div");
    section.className = "buyget-carousel";
    section.setAttribute("role", "region");
    section.setAttribute("aria-label", "Partner offers");
    const list = element("ul");
    list.className = comparison ? "buyget-offer-grid buyget-comparison" : "buyget-offer-grid";
    const offersPerPage = comparison ? 2 : settings.offer_columns;
    let page = 0;
    const pages = Math.ceil(items.length / offersPerPage);
    const previous = element("button", "‹");
    const next = element("button", "›");
    previous.type = next.type = "button";
    previous.className = next.className = "buyget-carousel-arrow";
    previous.setAttribute("aria-label", "Previous offers");
    next.setAttribute("aria-label", "Next offers");
    const status = element("span");
    status.className = comparison ? "buyget-comparison-status" : "buyget-carousel-status";
    status.setAttribute("role", "status");
    function show() {
      const start = page * offersPerPage;
      list.replaceChildren(...items.slice(start, start + offersPerPage));
      status.textContent = comparison ? `Page ${page + 1} of ${pages}`
        : `Offers ${start + 1} to ${Math.min(start + offersPerPage, items.length)} of ${items.length}`;
      previous.disabled = page === 0;
      next.disabled = page + 1 >= pages;
      trackVisible();
    }
    function goTo(index) {
      if (index < 0 || index >= pages || index === page) return;
      page = index;
      show();
      send("carousel_slide_viewed", {slide: page + 1});
    }
    previous.addEventListener("click", () => goTo(page - 1));
    next.addEventListener("click", () => goTo(page + 1));
    if (pages > 1 && comparison) {
      const controls = element("div");
      controls.className = "buyget-comparison-pagination";
      controls.append(previous, status, next);
      section.append(list, controls);
    } else if (pages > 1) {
      section.classList.add("buyget-carousel-paged");
      section.append(previous, list, next, status);
    } else {
      section.append(list);
    }
    if (pages) show();
    return section;
  }

  function render(result) {
    if (landingDemo) demoResult = result;
    mount.replaceChildren();
    renderListeners.abort();
    renderListeners = new AbortController();
    const items = result.offers.map((offer) => offerCard(offer, result.preview)).filter(Boolean);
    if (!items.length && !result.scenarios?.length) return;
    ensureWidgetStyles();
    const panel = element("section");
    panel.className = "buyget-widget buyget-storefront";
    panel.dataset.platform = settings.platform;
    for (const [key, value] of Object.entries(settings.widget_appearance || {})) {
      panel.style.setProperty("--buyget-style-" + key.replaceAll("_", "-"), typeof value === "number" ? value + "px" : value);
    }
    panel.style.setProperty("--buyget-offer-columns", String(settings.offer_columns));
    const heading = element("div");
    heading.className = "buyget-widget-heading";
    heading.append(element("h2", result.bundle?.title || "Complete your set"), element("p", result.preview
      ? "Pilot preview. Retailer links are disabled."
      : "We may earn a commission from partner links. Each partner handles its own checkout."));
    panel.append(heading);
    const actions = element("div");
    actions.className = "buyget-widget-actions";
    panel.append(actions);
    if (result.scenarios?.length) {
      const occasion = element("div");
      occasion.className = "buyget-occasion";
      const select = element("select");
      select.setAttribute("aria-label", "Shop by occasion");
      const placeholder = element("option", "Explore partner picks");
      placeholder.value = "";
      placeholder.disabled = true;
      placeholder.hidden = true;
      select.append(placeholder);
      for (const option of result.scenarios) {
        const icons = {"movie-night": "🎬", "pizza-night": "🍕", "party-night": "🎉", "dry-party": "🎉",
          "weekend-trip": "🧳", "game-night": "🎲", "coffee-break": "☕", "book-lover": "📚",
          "gift-choice": "🎁", "cozy-night": "🌙", "new-home": "🏠", "dinner-out": "🍽"};
        const choice = element("option", `${icons[option.id] || (option.id ? "✦" : "◇")}  ${option.label}`);
        choice.value = option.id;
        select.append(choice);
      }
      select.value = result.scenario || "";
      select.addEventListener("change", async () => {
        const scenario = select.value;
        const pending = ++scenarioRequest;
        const current = generation;
        select.disabled = true;
        const spinner = offerLoading("Updating the selection…");
        actions.after(spinner);
        try {
          const updated = await api("offers", {page: location.pathname, product: product.id, scenario});
          if (current !== generation || pending !== scenarioRequest) return;
          activeScenario = updated.scenario || "";
          if (activeScenario) send("scenario_selected");
          render(updated);
          mount.querySelector(".buyget-widget select")?.focus();
        } catch {
          select.value = activeScenario;
        } finally {
          spinner.remove();
          select.disabled = false;
        }
      });
      occasion.append(select);
      actions.append(occasion);
      if (result.scenario) {
        const reset = element("button", "Reset occasion");
        reset.className = "buyget-occasion-reset";
        reset.type = "button";
        reset.addEventListener("click", () => {
          select.value = "";
          select.dispatchEvent(new Event("change"));
        });
        occasion.append(reset);
      }
    }
    const openCollection = element("button", "View saved items");
    openCollection.type = "button";
    openCollection.className = "buyget-open-collection";
    const updateCollectionButton = () => { openCollection.hidden = !collection.size; };
    updateCollectionButton();
    openCollection.addEventListener("click", openCollectionPanel);
    mount.addEventListener("buyget:collection-update", updateCollectionButton, {signal: renderListeners.signal});
    if (collectionPanel) actions.append(openCollection);
    let list = element("p", "No matching offers are available for this scenario.");
    if (items.length && settings.layout === "carousel") list = carousel(items);
    else if (items.length && settings.layout === "comparison") {
      panel.append(element("h4", "Compare partner offers"));
      list = carousel(items, true);
    }
    else if (items.length) {
      list = element("ul");
      list.className = settings.layout === "strip" ? "buyget-offer-grid buyget-strip" : "buyget-offer-grid buyget-set";
      const heading = element("h4", settings.layout === "strip" ? "Style it with" : "Complete the set");
      panel.append(heading);
      list.append(...(settings.layout === "bundle" ? items.slice(0, 4) : settings.layout === "strip" ? items.slice(0, 2) : items));
    }
    if (result.bundle?.id && items.length) list.dataset.bundle = result.bundle.id;
    panel.append(list);
    renderCollection();
    mount.append(panel);
    trackVisible();
  }

  function detectProduct() {
    const declared = document.querySelector("[data-buyget-product-id]");
    if (declared?.dataset.buygetProductId === "PRODUCT_ID") return null;
    if (declared?.dataset.buygetProductId) return {
      id: declared.dataset.buygetProductId, title: declared.dataset.buygetProductTitle || document.querySelector("h1")?.textContent,
      image: storefrontProductImage(declared.dataset.buygetProductImage),
      price: declared.dataset.buygetProductPrice || document.querySelector('meta[property="product:price:amount"]')?.content,
      currency: declared.dataset.buygetProductCurrency || document.querySelector('meta[property="product:price:currency"]')?.content,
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
        if (match) {
          const offer = [match.offers].flat().find(Boolean);
          const image = [match.image].flat().find(Boolean);
          return {id: String(match.sku || match.productID), title: match.name, url: match.url,
            image: typeof image === "string" ? image : image?.url || image?.contentUrl,
            price: offer?.price ?? offer?.lowPrice, currency: offer?.priceCurrency};
        }
      } catch { /* Invalid markup on this page. */ }
    }
    return null;
  }

  function storefrontProductImage(value) {
    const candidates = [value, document.querySelector('meta[property="og:image"]')?.content];
    for (const candidate of candidates) {
      if (!candidate || /^(?:IMAGE_URL|PRICE|CURRENCY)$/.test(candidate)) continue;
      try {
        const image = safeImage(new URL(candidate, location.href).href);
        if (image) return image;
      } catch { /* Try the next product image source. */ }
    }
    return "";
  }

  async function setProduct(value, pageChanged = false) {
    const next = value?.id == null ? "" : String(value.id);
    if (initialized && !pageChanged && next === (product?.id || "")) return;
    initialized = true;
    flushEngagement();
    activeMs = 0;
    higherDepth = 0;
    const current = ++generation;
    activeScenario = "";
    renderListeners.abort();
    observer?.disconnect();
    mount?.replaceChildren();
    product = next && next.length <= 160 ? {id: next, title: typeof value.title === "string" ? value.title.slice(0, 160) : "",
      url: ownUrl(value.url) || ownUrl(location.pathname), checkoutUrl: ownUrl(value.checkoutUrl), image: safeImage(value.image)} : null;
    shown = new Set();
    let widgetEnabled = true;
    if (product && mount && !landingDemo) {
      product.analytics = false;
      try {
        const flags = await api("product", {}, {method: "POST", headers: {"Content-Type": "application/json"},
          body: JSON.stringify({id: product.id, title: product.title, url: ownUrl(location.pathname), image: product.image,
            price: value.price == null ? "" : String(value.price), currency: value.currency})});
        if (current !== generation) return;
        product.analytics = flags.analytics !== 0;
        widgetEnabled = flags.widget !== 0;
      } catch { if (current !== generation) return; }
    }
    setConsent(settings.analytics_enabled !== false && product?.analytics !== false);
    once("page_viewed");
    if (!product) return;
    once("product_viewed");
    if (!settings.enabled || !mount || !widgetEnabled) return;
    const spinner = offerLoading("Finding partner offers…");
    mount.append(spinner);
    try {
      const result = await api("offers", {page: location.pathname, product: product.id});
      if (current === generation) render(result);
    } catch { /* Keep the merchant's page usable while BuyGet is unavailable. */ }
    finally { spinner.remove(); }
  }

  function setConsent(granted) {
    if (granted !== true && cartEventsEndpoint) {
      document.cookie = "buyget_cart_analytics=; Path=/; Max-Age=0; SameSite=Lax";
    }
    if (granted === true && !consent && typeof crypto.randomUUID === "function") {
      try {
        session = sessionStorage.getItem(storageKey) || crypto.randomUUID();
        sessionStorage.setItem(storageKey, session);
      } catch {
        session = crypto.randomUUID();
      }
      consent = true;
      if (cartEventsEndpoint) {
        document.cookie = `buyget_cart_analytics=${session}; Path=/; SameSite=Lax${location.protocol === "https:" ? "; Secure" : ""}`;
        syncNativeCart();
      }
      markActivity();
      if (initialized) once("page_viewed");
      if (product) once("product_viewed");
      if (script.dataset.buygetCheckout) once("checkout_started");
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

  const ready = api("config", {page: location.pathname}).then(async (config) => {
    const defaultColumns = config.platform === "shopify" ? 2 : 4;
    settings = {...config, offer_columns: [1, 2, 3, 4].includes(config.offer_columns) ? config.offer_columns : defaultColumns};
    if (["carousel", "comparison", "bundle", "strip"].includes(demoLayout)) {
      settings = {...settings, layout: demoLayout};
    }
    if (landingDemo) settings = {...settings, saved_panel: "auto", offer_columns: 4};

    try { mount = document.querySelector(landingDemo ? "#landingOfferMount" : settings.mount); } catch { /* Invalid storefront selector. */ }
    if (mount && settings.platform === "woocommerce") {
      const cart = mount.closest(".summary")?.querySelector("form.cart");
      if (cart && !cart.contains(mount) && (mount.compareDocumentPosition(cart) & Node.DOCUMENT_POSITION_FOLLOWING)) {
        cart.after(mount);
      }
    }
    const detected = detectProduct();
    const challenge = new URL(location.href).searchParams.get("buyget_check");
    if (challenge && /^[A-Za-z0-9_-]{20,80}$/.test(challenge)) {
      try {
        const result = await api("connection", {page: location.pathname}, {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({challenge, mount_found: Boolean(mount), product_detected: Boolean(detected?.id),
            product_id: detected?.id || ""})});
        const current = new URL(location.href);
        if (current.searchParams.get("buyget_check") === challenge) {
          current.searchParams.delete("buyget_check");
          history.replaceState(history.state, "", current);
        }
        if (result.page_check && mount && detected?.id) {
          settings = {...settings, ...await api("config", {page: location.pathname})};
        }
      } catch { /* A failed check should not interrupt an already connected storefront. */ }
    }
    if (settings.page_allowed === false) {
      setConsent(false);
      return;
    }
    restoreCollection();
    if (settings.saved_panel !== "off") mountCollectionPanel();
    refreshSavedOffers();
    await setProduct(detected);
  }).catch(() => {});
  window.BuyGet = {
    ...(landingDemo && {setDemoLayout(layout) {
      if (!["carousel", "comparison", "bundle", "strip"].includes(layout)) return;
      demoLayout = layout;
      if (!settings) return;
      settings.layout = layout;
      if (demoResult && mount) render(demoResult);
    }}),
    setConsent,
    setProduct: (value) => ready.then(() => {
      if (!settings || settings.page_allowed === false) return;
      const pageChanged = navigation !== location.pathname;
      navigation = location.pathname;
      try { mount = document.querySelector(settings.mount); } catch { mount = null; }
      return setProduct(value, pageChanged);
    }),
    track: (type, fields = {}) => {
      if (type === "checkout_started") send(type);
      if (["product_added_to_cart", "product_removed_from_cart", "cart_quantity_changed"].includes(type)) {
        const quantity = fields.quantity ?? 1;
        const productId = fields.product_id != null ? String(fields.product_id) : "";
        if (Number.isInteger(quantity) && quantity >= 1 && quantity <= 100000) {
          send(type, {quantity, ...(productId.length <= 160 && productId && {product_id: productId})});
        }
      }
      if (type === "product_action" && productActions.has(fields.action)) send(type, {action: fields.action});
      if (type === "search_results_viewed" && Number.isInteger(fields.result_count) && fields.result_count >= 0 && fields.result_count <= 1000000) {
        send(type, {result_count: fields.result_count});
      }
    },
  };
  if (cartEventsEndpoint) {
    if (window.jQuery) window.jQuery(document.body).on("added_to_cart.buyget removed_from_cart.buyget", syncNativeCart);
    document.body.addEventListener("wc-blocks_added_to_cart", syncNativeCart);
    document.body.addEventListener("wc-blocks_removed_from_cart", syncNativeCart);
    document.addEventListener("change", (event) => {
      if (event.isTrusted && event.target instanceof Element && event.target.matches("form.variations_form .variations select")) {
        send("product_action", {action: "variant_selected"});
      }
    });
  }
  document.dispatchEvent(new Event("buyget:ready"));
})();
