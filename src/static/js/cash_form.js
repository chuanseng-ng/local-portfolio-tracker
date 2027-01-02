// The cash entry form: "What for" offers only the chosen direction's choices.
// Without this all are listed, each with its direction, and the server checks.
(function () {
  "use strict";

  const select = document.getElementById("sub_flow");
  if (!select) return;
  const form = select.form;
  const all = Array.from(select.options);

  function offer() {
    const flow = form.elements.namedItem("flow").value;
    const chosen = select.value;
    const kept = all.filter((option) => !option.value || option.dataset.flow === flow);
    kept.forEach((option) => {
      if (option.value) option.textContent = option.dataset.short;
    });
    select.replaceChildren(...kept);
    select.value = kept.some((option) => option.value === chosen) ? chosen : "";
  }

  form.addEventListener("change", (event) => {
    if (event.target.name === "flow") offer();
  });
  offer();
})();
