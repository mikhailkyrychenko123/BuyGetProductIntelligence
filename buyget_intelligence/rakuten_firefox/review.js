"use strict";

(() => {
  const requested = new URL(location.href);
  if (requested.hash !== "#buyget-review" || !/^\/advertisers\/\d+\/offers\/\d+\/details\/?$/.test(requested.pathname)) return;

  let observer;
  let timer;
  function stop() {
    observer?.disconnect();
    clearTimeout(timer);
  }
  function openReview() {
    if (location.pathname !== requested.pathname || location.hash !== requested.hash) {
      stop();
      return;
    }
    const buttons = [...document.querySelectorAll('button[data-cy="partnership-apply-btn"]')].filter((button) =>
      button.type === "button" && button.textContent.trim() === "Apply" &&
      !button.disabled && button.getAttribute("aria-disabled") !== "true" && button.getClientRects().length);
    if (buttons.length !== 1) return;
    stop();
    const url = new URL(location.href);
    url.hash = "";
    history.replaceState(history.state, "", url);
    buttons[0].click();
  }
  observer = new MutationObserver(openReview);
  observer.observe(document.documentElement, {subtree: true, childList: true, attributes: true, characterData: true});
  timer = setTimeout(stop, 12000);
  openReview();
})();
