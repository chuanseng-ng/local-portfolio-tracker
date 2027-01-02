// The instrument form: with "Not listed on an exchange" ticked the hidden
// ticker is not sent. Without this the server ignores it all the same.
(function () {
  "use strict";

  const box = document.getElementById("unlisted");
  const ticker = document.getElementById("ticker");
  if (!box || !ticker) return;
  const price = document.getElementById("manual_price");
  const dividend = document.getElementById("annual_dividend_per_unit");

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
    // The hint that is shown is the one that describes its field; an error
    // message, if there is one, stays.
    [price, dividend].forEach((field) => {
      if (document.getElementById(field.id + "-error")) return;
      const hint = field.id + (box.checked ? "-unlisted-hint" : "-hint");
      field.setAttribute("aria-describedby", hint);
    });
  }

  box.addEventListener("change", apply);
  price.addEventListener("input", say);
  // A page brought back by "Back" keeps the tick the browser remembered.
  window.addEventListener("pageshow", apply);
  apply();
})();
