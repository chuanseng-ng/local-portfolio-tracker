// The export page: while a file is being made, its button says so and no second
// export is asked for, as the browser would drop the first one's file. Without
// this both buttons always work, and the server turns a second export away.
(function () {
  "use strict";

  // A download tells the page nothing when it arrives, so the buttons come back
  // after a while.
  const BACK_AFTER_MS = 10000;
  const buttons = Array.from(document.querySelectorAll("form[data-export] button"));
  const labels = buttons.map((button) => button.textContent);
  let timer;

  function restore() {
    clearTimeout(timer);
    buttons.forEach((button, n) => {
      button.disabled = false;
      button.textContent = labels[n];
    });
  }

  document.addEventListener("submit", (event) => {
    if (!event.target.matches("form[data-export]")) return;
    buttons.forEach((button) => {
      button.disabled = true;
      if (button.form === event.target) button.textContent = "Preparing…";
    });
    timer = setTimeout(restore, BACK_AFTER_MS);
  });
  // A page brought back by the back button is as it was left.
  window.addEventListener("pageshow", restore);
})();
