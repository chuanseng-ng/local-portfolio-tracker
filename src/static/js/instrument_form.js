// The instrument form: with "Not listed on an exchange" ticked the hidden
// ticker is not sent. Without this the server ignores it all the same.
(function () {
  "use strict";

  const box = document.getElementById("unlisted");
  const ticker = document.getElementById("ticker");
  if (!box || !ticker) return;
  const price = document.getElementById("manual_price");

  // The sentences of the warning, of which the one that fits is shown.
  const sentences = document.querySelectorAll("[data-takes-over]");
  const kept = document.querySelector('[data-takes-over="kept"]');

  function say() {
    const typed = price.value.trim();
    let fits = "typed";
    if (!typed) fits = "none";
    else if (kept && typed === kept.dataset.price) fits = "kept";
    sentences.forEach((sentence) => {
      sentence.hidden = sentence.dataset.takesOver !== fits;
    });
  }

  function apply() {
    ticker.disabled = box.checked;
    const required = box.checked && !("priceOptional" in box.dataset);
    price.setAttribute("aria-required", String(required));
    say();
    // The hint that is shown is the one that describes the price; an error
    // message, if there is one, stays.
    if (!document.getElementById("manual_price-error")) {
      const hint = box.checked ? "manual_price-unlisted-hint" : "manual_price-hint";
      price.setAttribute("aria-describedby", hint);
    }
  }

  box.addEventListener("change", apply);
  price.addEventListener("input", say);
  // A page brought back by "Back" keeps the tick the browser remembered.
  window.addEventListener("pageshow", apply);
  apply();
})();
