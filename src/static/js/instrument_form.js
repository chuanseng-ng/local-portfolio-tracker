// The instrument form: with "Not listed on an exchange" ticked the hidden
// ticker is not sent. Without this the server ignores it all the same.
(function () {
  "use strict";

  const box = document.getElementById("unlisted");
  const ticker = document.getElementById("ticker");
  if (!box || !ticker) return;
  const price = document.getElementById("manual_price");

  function apply() {
    ticker.disabled = box.checked;
    price.setAttribute("aria-required", String(box.checked));
    // The hint that is shown is the one that describes the price; an error
    // message, if there is one, stays.
    if (!document.getElementById("manual_price-error")) {
      const hint = box.checked ? "manual_price-unlisted-hint" : "manual_price-hint";
      price.setAttribute("aria-describedby", hint);
    }
  }

  box.addEventListener("change", apply);
  // A page brought back by "Back" keeps the tick the browser remembered.
  window.addEventListener("pageshow", apply);
  apply();
})();
