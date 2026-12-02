"use strict";

const consent = document.getElementById("consent");
const remove = document.getElementById("remove");
const cart = document.getElementById("cart");
const demoCheckout = document.getElementById("demoCheckout");
const checkoutView = new URL(location.href).searchParams.get("checkout") === "1";
const layout = new URL(location.href).searchParams.get("layout");
const widgetScript = document.querySelector('script[data-site="local-demo"]');
if (widgetScript && ["carousel", "comparison", "bundle"].includes(layout)) {
  widgetScript.dataset.previewLayout = layout;
}
let quantity = Math.min(99, Math.max(0, Number(sessionStorage.getItem("buyget-demo-quantity")) || 0));
consent.checked = sessionStorage.getItem("buyget-demo-consent") === "yes";

function trackCheckout() {
  if (checkoutView && quantity && consent.checked) window.BuyGet?.track("checkout_started");
}

consent.addEventListener("change", () => {
  sessionStorage.setItem("buyget-demo-consent", consent.checked ? "yes" : "no");
  window.BuyGet?.setConsent(consent.checked);
  trackCheckout();
});
document.addEventListener("buyget:ready", () => {
  window.BuyGet.setConsent(consent.checked);
  trackCheckout();
});

function renderCart() {
  remove.disabled = !quantity;
  demoCheckout.hidden = !quantity;
  cart.textContent = checkoutView
    ? quantity ? `${quantity} × Greeting card. This demo ends before payment.` : "Your demo cart is empty."
    : `${quantity} in your demo cart`;
}

function changeCart(delta, type) {
  const next = Math.min(99, Math.max(0, quantity + delta));
  if (next === quantity) return;
  quantity = next;
  sessionStorage.setItem("buyget-demo-quantity", String(quantity));
  renderCart();
  window.BuyGet?.track(type, {quantity: 1});
}
document.getElementById("add").addEventListener("click", () => changeCart(1, "product_added_to_cart"));
remove.addEventListener("click", () => changeCart(-1, "product_removed_from_cart"));
if (checkoutView) {
  document.getElementById("cartTitle").textContent = "Demo checkout";
  document.getElementById("cartActions").hidden = true;
  document.getElementById("demoContinue").hidden = false;
}
renderCart();
