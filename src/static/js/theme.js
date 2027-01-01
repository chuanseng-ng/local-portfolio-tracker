// Light or dark: the saved choice if there is one, else the device setting.
(function () {
  "use strict";

  const media = window.matchMedia("(prefers-color-scheme: dark)");

  function saved() {
    try {
      const theme = localStorage.getItem("theme");
      return theme === "light" || theme === "dark" ? theme : null;
    } catch (e) {
      return null; // storage blocked
    }
  }

  function apply(theme) {
    document.documentElement.setAttribute("data-bs-theme", theme);
    const button = document.getElementById("theme-toggle");
    if (button) button.setAttribute("aria-pressed", String(theme === "dark"));
  }

  function current() {
    return saved() || (media.matches ? "dark" : "light");
  }

  apply(current());
  media.addEventListener("change", () => apply(current()));

  document.addEventListener("DOMContentLoaded", () => {
    const button = document.getElementById("theme-toggle");
    if (!button) return;
    apply(document.documentElement.getAttribute("data-bs-theme"));
    button.addEventListener("click", () => {
      const dark = document.documentElement.getAttribute("data-bs-theme") === "dark";
      const next = dark ? "light" : "dark";
      try {
        localStorage.setItem("theme", next);
      } catch (e) {
        // storage blocked: the choice lasts for this page only
      }
      apply(next);
    });
  });
})();
