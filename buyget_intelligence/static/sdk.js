(() => {
  "use strict";
  const script = document.currentScript;
  if (!script?.dataset.site || window.BuyGet) return;
  const base = new URL(".", script.src).href.replace(/\/$/, "");
  const site = script.dataset.site;
  const storageKey = `buyget:${site}`;
  const cartEventsEndpoint = script.dataset.buygetCartEvents;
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

  async function api(path, params = {}, options = {}) {
    const query = new URLSearchParams({site});
    for (const [name, values] of Object.entries(params)) {
      for (const value of Array.isArray(values) ? values : [values]) query.append(name, value);
    }
    const response = await fetch(`${base}/v1/${path}?${query}`, {credentials: "omit", ...options});
    if (!response.ok) throw new Error(`BuyGet HTTP ${response.status}`);
    return response.json();
  }

  function send(type, fields = {}) {
    if (!consent || settings?.analytics_enabled === false || (!product && !fields.product_id && !pageEvents.has(type)) || !session) return Promise.resolve(null);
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
      const saved = JSON.parse(sessionStorage.getItem(storageKey + ":collection") || "[]");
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
      sessionStorage.setItem(storageKey + ":collection", JSON.stringify(snapshots));
    } catch { /* Collection remains usable in memory when storage is unavailable. */ }
    renderCollection();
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
          image: safeImage(offer.image_url), url: affiliate, available: true});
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
    collectionView.replaceChildren(element("summary", `Saved collection (${collection.size})`));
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
          row.append(image);
        }
        const link = element(item.url ? "a" : "span", item.title);
        if (item.url) link.setAttribute("href", item.url);
        if (type === "partner" && item.url) {
          link.target = "_blank";
          link.rel = "sponsored nofollow noopener";
          link.addEventListener("click", () => send("offer_clicked", {offer_id: item.id, product_id: item.productId,
            scenario: item.scenario, placement: "collection"}));
        } else if (item.url) {
          link.addEventListener("click", () => send("collection_store_item_clicked", {product_id: item.productId, placement: "collection"}));
        }
        const details = element("div");
        details.className = "buyget-saved-details";
        details.append(link);
        if (item.price) details.append(element("small", formatPrice(item)));
        if (item.type === "partner" && item.available === false) details.append(element("small", "Offer currently unavailable"));
        const remove = element("button", "Remove");
        remove.type = "button";
        remove.addEventListener("click", () => {
          collection.delete(item.id);
          if (type === "partner") send("collection_item_removed", {offer_id: item.id, product_id: item.productId,
            scenario: item.scenario, placement: "collection"});
          else send("own_item_removed", {product_id: item.productId, placement: "collection"});
          collectionChanged();
        });
        row.append(details, remove);
        list.append(row);
      }
    }
    if (product.checkoutUrl && [...collection.values()].some((row) => row.type === "own")) {
      const checkout = element("a", "Go to this store’s checkout");
      checkout.href = product.checkoutUrl;
      checkout.className = "buyget-checkout-link";
      checkout.addEventListener("click", () => send("collection_checkout_clicked",
        {collection_size: Math.min(collection.size, 200), placement: "collection"}));
      collectionView.append(element("p", "Add store items to the store’s cart before checkout."), checkout);
    }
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
    const media = element("div");
    media.className = "buyget-offer-media";
    const image = element("img");
    image.alt = "";
    image.loading = "lazy";
    image.referrerPolicy = "no-referrer";
    const placeholder = element("span", group.gift_card ? "Gift card" : "Partner offer");
    placeholder.className = "buyget-image-placeholder";
    media.append(image, placeholder);
    const price = element("strong");
    price.className = "buyget-offer-price";
    const merchant = element("small");
    const availability = element("small");
    const terms = group.gift_card ? element("details") : null;
    const promotion = group.gift_card ? element("details") : null;
    const link = element("a", "Visit retailer");
    link.className = "buyget-retailer-link";
    link.target = "_blank";
    link.rel = "sponsored nofollow noopener";
    const trackClick = () => send("offer_clicked", {offer_id: offer.id, placement: "carousel"});
    link.addEventListener("click", trackClick);
    link.addEventListener("auxclick", (event) => { if (event.button === 1) trackClick(); });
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
        productId: product.id, price: offer.price, currency: offer.currency, scenario: activeScenario, image: safeImage(offer.image_url), available: true});
      send(saved ? "collection_item_removed" : "collection_item_saved", {offer_id: offer.id, placement: "carousel"});
      label();
      collectionChanged();
    });
    function update() {
      row.dataset.offer = offer.id;
      price.textContent = formatPrice(offer);
      merchant.textContent = [offer.merchant, group.gift_card && (offer.card_details || group.card_details)?.market].filter(Boolean).join(" · ");
      availability.textContent = {"preorder": "Available for preorder", "backorder": "Available on backorder"}[offer.availability] || "";
      availability.hidden = !availability.textContent;
      loadOfferImage(image, placeholder, offer);
      const valid = !preview && /^https?:\/\/[^\s]+$/i.test(offer.affiliate_url || "");
      link.hidden = !valid;
      if (valid) link.setAttribute("href", offer.affiliate_url);
      else link.removeAttribute("href");
      if (terms) updateTerms();
      if (promotion) updatePromotion();
      label();
    }
    row.append(media, element("h3", group.title), merchant, price, availability);
    if (variants.length > 1) {
      const picker = element("select");
      picker.setAttribute("aria-label", `Amount for ${group.title}`);
      for (const [index, variant] of variants.entries()) {
        const option = element("option", formatPrice({price: variant.face_value || variant.price, currency: variant.currency}));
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
      terms.replaceChildren(element("summary", "Where to use"));
      if (details.market) terms.append(element("p", `Catalog market: ${details.market}`));
      if (details.brand) terms.append(element("p", `Brand: ${details.brand}`));
      if (details.retailers?.length) {
        terms.append(element("p", "Listed redemption brands"), element("p", details.retailers.join(" · ")));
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
      terms.addEventListener("toggle", () => { if (terms.open) send("offer_terms_opened", {offer_id: offer.id}); });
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
    row.append(toggle, link);
    update();
    mount.addEventListener("buyget:collection-update", label, {signal: renderListeners.signal});
    return row;
  }

  let renderListeners = new AbortController();

  function carousel(items) {
    const section = element("div");
    section.setAttribute("role", "region");
    section.setAttribute("aria-label", "Partner offers");
    const list = element("ul");
    list.className = "buyget-offer-grid";
    section.append(list);
    let page = 0;
    const pages = Math.ceil(items.length / 4);
    const controls = element("div");
    controls.className = "buyget-carousel-controls";
    const previous = element("button", "Previous");
    const next = element("button", "Next");
    previous.type = next.type = "button";
    const status = element("span");
    status.setAttribute("aria-live", "polite");
    const dots = element("div");
    dots.className = "buyget-slide-dots";
    const slideButtons = Array.from({length: pages}, (_, index) => {
      const button = element("button");
      button.type = "button";
      button.setAttribute("aria-label", `Show offers ${index * 4 + 1} to ${Math.min((index + 1) * 4, items.length)}`);
      button.addEventListener("click", () => goTo(index));
      dots.append(button);
      return button;
    });
    function show() {
      list.replaceChildren(...items.slice(page * 4, page * 4 + 4));
      status.textContent = `Page ${page + 1} of ${pages}`;
      previous.disabled = page === 0;
      next.disabled = page + 1 >= pages;
      slideButtons.forEach((button, index) => {
        if (index === page) button.setAttribute("aria-current", "true");
        else button.removeAttribute("aria-current");
      });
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
    if (pages > 1) {
      controls.append(previous, dots, next, status);
      section.append(controls);
    }
    if (pages) show();
    return section;
  }

  function render(result) {
    const collectionWasOpen = collectionView?.open;
    mount.replaceChildren();
    renderListeners.abort();
    renderListeners = new AbortController();
    const items = result.offers.map((offer) => offerCard(offer, result.preview)).filter(Boolean);
    if (!items.length && !result.scenarios?.length) return;
    if (!document.querySelector("link[data-buyget-styles]")) {
      const stylesheet = element("link");
      stylesheet.rel = "stylesheet";
      stylesheet.href = `${base}/widget.css`;
      stylesheet.dataset.buygetStyles = "";
      document.head.append(stylesheet);
    }
    const panel = element("section");
    panel.className = "buyget-widget";
    const heading = element("div");
    heading.className = "buyget-widget-heading";
    heading.append(element("h2", result.bundle?.title || "Complete your set"), element("p", result.preview
      ? "Pilot preview. Retailer links are disabled."
      : "We may earn a commission from partner links. Each partner handles its own checkout."));
    panel.append(heading);
    if (result.scenarios?.length) {
      const label = element("label", "What are you shopping for?");
      const select = element("select");
      for (const option of [{id: "", label: "Explore partner picks"}, ...result.scenarios]) {
        const choice = element("option", option.label);
        choice.value = option.id;
        select.append(choice);
      }
      select.value = result.scenario || "";
      select.addEventListener("change", async () => {
        const scenario = select.value;
        const pending = ++scenarioRequest;
        const current = generation;
        select.disabled = true;
        try {
          const updated = await api("offers", {product: product.id, scenario});
          if (current !== generation || pending !== scenarioRequest) return;
          activeScenario = scenario;
          if (scenario) send("scenario_selected");
          render(updated);
          mount.querySelector(".buyget-widget select")?.focus();
        } catch {
          select.value = activeScenario;
        } finally {
          select.disabled = false;
        }
      });
      label.append(select);
      panel.append(label);
    }
    const actions = element("div");
    actions.className = "buyget-widget-actions";
    const ownKey = `own:${product.id}`;
    if (product.title) {
      const save = element("button");
      save.type = "button";
      const update = () => {
        save.textContent = collection.has(ownKey) ? "Remove this product from collection" : "Save this product to collection";
        save.disabled = !collection.has(ownKey) && collection.size >= 25;
      };
      save.addEventListener("click", () => {
        const saved = collection.has(ownKey);
        if (!saved && collection.size >= 25) return;
        if (saved) collection.delete(ownKey);
        else collection.set(ownKey, {type: "own", title: product.title, url: product.url, id: ownKey,
          productId: product.id, image: product.image});
        send(saved ? "own_item_removed" : "own_item_saved");
        update();
        collectionChanged();
      });
      update();
      mount.addEventListener("buyget:collection-update", update, {signal: renderListeners.signal});
      actions.append(save);
    }
    const openCollection = element("button", "View saved items");
    openCollection.type = "button";
    openCollection.className = "buyget-open-collection";
    const updateCollectionButton = () => { openCollection.hidden = !collection.size; };
    updateCollectionButton();
    openCollection.addEventListener("click", () => {
      if (!collectionView) return;
      if (!collectionView.open) send("collection_opened", {collection_size: collection.size});
      collectionView.open = true;
      collectionView.scrollIntoView({block: "nearest"});
      collectionView.firstElementChild?.focus({preventScroll: true});
    });
    mount.addEventListener("buyget:collection-update", updateCollectionButton, {signal: renderListeners.signal});
    actions.append(openCollection);
    panel.append(actions);
    let list = element("p", "No matching offers are available for this scenario.");
    if (items.length && settings.layout === "carousel") list = carousel(items);
    else if (items.length) {
      list = element("ul");
      list.className = settings.layout === "comparison" ? "buyget-offer-grid buyget-comparison" : "buyget-offer-grid buyget-set";
      const heading = element("h4", settings.layout === "comparison" ? "Compare partner offers" : "Complete the set");
      panel.append(heading);
      list.append(...(settings.layout === "bundle" ? items.slice(0, 4) : items));
    }
    if (result.bundle) {
      const bundle = element("details");
      bundle.dataset.bundle = result.bundle.id;
      bundle.open = true;
      const summary = element("summary", "Browse offers");
      bundle.append(summary, list);
      summary.addEventListener("click", () => {
        send(bundle.open ? "bundle_closed" : "bundle_opened", {bundle_id: result.bundle.id});
      });
      panel.append(bundle);
    } else {
      panel.append(list);
    }
    collectionView = element("details");
    collectionView.open = Boolean(collectionWasOpen);
    collectionView.addEventListener("click", (event) => {
      if (event.target === collectionView.firstElementChild && !collectionView.open) {
        send("collection_opened", {collection_size: Math.min(collection.size, 200)});
      }
    });
    panel.append(collectionView);
    renderCollection();
    mount.append(panel);
    trackVisible();
  }

  function detectProduct() {
    const declared = document.querySelector("[data-buyget-product-id]");
    if (declared?.dataset.buygetProductId) return {
      id: declared.dataset.buygetProductId, title: declared.dataset.buygetProductTitle || document.querySelector("h1")?.textContent,
      image: declared.dataset.buygetProductImage,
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
        if (match) return {id: String(match.sku || match.productID), title: match.name, url: match.url,
          image: Array.isArray(match.image) ? match.image[0] : match.image};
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
    activeScenario = "";
    renderListeners.abort();
    observer?.disconnect();
    mount?.replaceChildren();
    collectionView = null;
    product = next && next.length <= 160 ? {id: next, title: typeof value.title === "string" ? value.title.slice(0, 160) : "",
      url: ownUrl(value.url) || ownUrl(location.pathname), checkoutUrl: ownUrl(value.checkoutUrl), image: safeImage(value.image)} : null;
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
      if (cartEventsEndpoint) document.cookie = "buyget_cart_analytics=; Path=/; Max-Age=0; SameSite=Lax";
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
    if (["carousel", "comparison", "bundle"].includes(script.dataset.previewLayout)) {
      settings = {...settings, layout: script.dataset.previewLayout};
    }
    restoreCollection();
    refreshSavedOffers();
    try { mount = document.querySelector(settings.mount); } catch { /* Invalid storefront selector. */ }
    const detected = detectProduct();
    const challenge = new URL(location.href).searchParams.get("buyget_check");
    if (challenge && /^[A-Za-z0-9_-]{20,80}$/.test(challenge)) {
      api("connection", {}, {method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({challenge, mount_found: Boolean(mount), product_detected: Boolean(detected?.id),
          product_id: detected?.id || ""})}).then(() => {
        const current = new URL(location.href);
        if (current.searchParams.get("buyget_check") !== challenge) return;
        current.searchParams.delete("buyget_check");
        history.replaceState(history.state, "", current);
      }).catch(() => {});
    }
    await setProduct(detected);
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
    const checkbox = document.querySelector("[data-buyget-analytics-consent]");
    let pilotConsent = false;
    if (script.dataset.buygetPilotConsent) {
      try { pilotConsent = sessionStorage.getItem(storageKey + ":pilot-consent") === "true"; } catch {}
    }
    if (checkbox) {
      checkbox.checked = pilotConsent;
      checkbox.addEventListener("change", () => {
        try { sessionStorage.setItem(storageKey + ":pilot-consent", String(checkbox.checked)); } catch {}
        setConsent(checkbox.checked);
      });
    }
    if (pilotConsent) setConsent(true);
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
