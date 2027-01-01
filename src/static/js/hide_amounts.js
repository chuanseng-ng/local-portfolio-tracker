// "Hide" masks every money figure (for use in public). Remembered per device.
(function () {
  "use strict";

  const KEY = "hideAmounts";
  const root = document.documentElement;

  function saved() {
    try {
      return localStorage.getItem(KEY) === "1";
    } catch (e) {
      return false; // storage blocked
    }
  }

  function apply(hidden) {
    root.classList.toggle("amounts-hidden", hidden);
    const button = document.getElementById("hide-amounts-toggle");
    if (!button) return;
    button.setAttribute("aria-pressed", String(hidden));
    button.textContent = hidden ? "Show" : "Hide";
  }

  // Loaded in <head>, so that figures are never painted before being masked.
  apply(saved());

  document.addEventListener("DOMContentLoaded", () => {
    apply(root.classList.contains("amounts-hidden"));
    const button = document.getElementById("hide-amounts-toggle");
    if (!button) return;
    // A toggle button keeps one name; "pressed" says whether it is on.
    button.setAttribute("aria-label", "Hide amounts");
    button.addEventListener("click", () => {
      const hidden = !root.classList.contains("amounts-hidden");
      try {
        localStorage.setItem(KEY, hidden ? "1" : "0");
      } catch (e) {
        // storage blocked: the choice lasts for this page only
      }
      apply(hidden);
    });
  });
})();
