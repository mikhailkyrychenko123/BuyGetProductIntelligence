"use strict";

const consent = document.getElementById("consent");
const remove = document.getElementById("remove");
const cart = document.getElementById("cart");
let quantity = 0;

consent.addEventListener("change", () => window.BuyGet?.setConsent(consent.checked));
document.addEventListener("buyget:ready", () => window.BuyGet.setConsent(consent.checked));

function changeCart(delta, type) {
  quantity += delta;
  remove.disabled = !quantity;
  cart.textContent = `In the demo cart · ${quantity}`;
  window.BuyGet?.track(type);
}
document.getElementById("add").addEventListener("click", () => changeCart(1, "product_added_to_cart"));
remove.addEventListener("click", () => changeCart(-1, "product_removed_from_cart"));
