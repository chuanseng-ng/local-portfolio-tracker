// The add/edit form: instrument type-ahead, live preview, "Sell all" and the
// units held for a dividend. Saving works without any of it.
(function () {
  "use strict";

  const form = document.getElementById("txn-form");
  if (!form) return;
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const field = (name) => form.elements.namedItem(name);
  const part = (name) => form.querySelector('[data-p="' + name + '"]');
  const units = field("units");
  const panel = document.getElementById("preview");
  const select = document.getElementById("instrument_id"); // absent when editing
  const save = form.querySelector('button[type="submit"]');
  let sent = false; // the form has been sent

  // A sale of more than is held cannot be sent; the server refuses it too.
  function block(oversold) {
    if (sent) return; // stays disabled, as one save to a click
    save.disabled = oversold;
    if (oversold) save.setAttribute("aria-disabled", "true");
    else save.removeAttribute("aria-disabled");
  }

  // --- preview --------------------------------------------------------------

  let latest = 0;
  let timer = 0;

  function values() {
    const body = Object.fromEntries(new FormData(form));
    delete body.csrf_token;
    return body;
  }

  // A preview not answered in this long counts as failed.
  const PREVIEW_WAIT = 4000;

  async function ask() {
    const stop = new AbortController();
    const waiting = setTimeout(() => stop.abort(), PREVIEW_WAIT);
    try {
      const response = await fetch(form.dataset.previewUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
        body: JSON.stringify(values()),
        signal: stop.signal,
      });
      if (!response.ok) throw new Error("preview failed");
      return await response.json();
    } finally {
      clearTimeout(waiting);
    }
  }

  // Without an answer, say nothing of what is held and let the form be sent:
  // saving still checks everything.
  function forget() {
    panel.hidden = true;
    const live = part("units_live");
    live.textContent = "";
    live.hidden = true;
    if (!document.getElementById("units-error")) {
      describe(units, "");
      units.classList.remove("is-invalid");
    }
    block(false);
  }

  // An error is worth showing once the field it is about has been typed in, and
  // only if the page does not already say it: "units" has its own line beside
  // the field, and a refused save has marked the others.
  function problem(errors) {
    const name = Object.keys(errors).find((key) => {
      if (key === "units" || document.getElementById(key + "-error")) return false;
      if (key === "form") {
        const shown = document.getElementById("form-error");
        return !shown || shown.textContent.trim() !== errors.form;
      }
      const input = field(key);
      return input && input.value !== "";
    });
    return name ? errors[name] : "";
  }

  // One line of the entry: "Now 400 units at S$ 32.5789".
  function entry(key, data, figures) {
    const known = Boolean(figures && figures.avg_cost !== "–");
    part(key + "_units").textContent = figures ? figures.units : "–";
    part(key + "_word").textContent = !figures ? "" : figures.units === "1" ? "unit" : "units";
    part(key + "_at").hidden = !known;
    part(key + "_avg").textContent = known ? data.symbol + " " + figures.avg_cost : "";
  }

  function show(data) {
    part("hint").hidden = Boolean(data.before);
    part("lines").hidden = !data.before;
    const message = problem(data.errors);
    part("error").textContent = message;
    part("error").hidden = !message;
    entry("before", data, data.before);
    entry("after", data, data.after);
    part("realised_row").hidden = !data.realised;
    part("realised").textContent = data.realised || "";
    part("realised_way").className =
      "figure-change preview-way " + (data.realised_trend || "");
    part("total_row").hidden = !data.total;
    part("total_label").textContent = data.total_label;
    part("total").textContent = data.total || "";
    cashLines(data);
    part("held_hint").textContent = data.held === null ? "" : "Held on this date: " + data.held;
    // Also beside the field: on a phone the panel may be off the screen.
    const refused = document.getElementById("units-error"); // by the last save
    const tooMany = (units.value && !refused && data.errors.units) || "";
    const live = part("units_live");
    // Written only when it changes, so that it is announced once.
    if (live.textContent !== tooMany) live.textContent = tooMany;
    live.hidden = !tooMany;
    if (!refused) describe(units, tooMany ? live.id : "");
    units.classList.toggle("is-invalid", Boolean(data.errors.units && units.value));
    block(data.oversell);
  }

  // "This records S$ 1,234.56 out of cash."
  function cashLines(data) {
    // Both ways at once is a buy paid with new money.
    const pair = Boolean(data.cash_in && data.cash_out);
    part("cash_row").hidden = !(data.cash_in || data.cash_out);
    part("cash_in_part").hidden = pair || !data.cash_in;
    part("cash_out_part").hidden = pair || !data.cash_out;
    part("cash_end").hidden = pair;
    part("cash_pair").hidden = !pair;
    part("cash_same").hidden = Boolean(data.cash_change);
    part("cash_in").textContent = data.cash_in || "";
    part("cash_out").textContent = data.cash_out || "";
    part("cash_pair_amount").textContent = pair ? data.cash_in : "";
    part("cash_nil_row").hidden = !data.cash_nil;
    part("cash_removed_row").hidden = !data.cash_removed;
    part("cash_removed").textContent = data.cash_removed || "";
    part("cash_kept").hidden = Boolean(data.cash_change);
    part("cash_change_row").hidden = !data.cash_change;
    part("cash_way").textContent = data.cash_way || "";
    part("cash_change").textContent = data.cash_change || "";
  }

  // Mark a field as wrong, and say where it is explained; or neither.
  function describe(input, messageId) {
    if (messageId) {
      input.setAttribute("aria-invalid", "true");
      input.setAttribute("aria-describedby", messageId);
    } else {
      input.removeAttribute("aria-invalid");
      input.removeAttribute("aria-describedby");
    }
  }

  // A dividend is usually paid on everything held, so offer that figure. Once the
  // user has typed there, leave it to them until the instrument or date changes,
  // and never write into the field they are in.
  let ownUnits = false;

  function offerUnits(held) {
    if (field("type").value !== "Div" || ownUnits || document.activeElement === units) {
      return false;
    }
    if (units.value && !units.dataset.auto) return false;
    const offered = held && held !== "0" ? held : "";
    if (units.value === offered) return false;
    units.value = offered;
    units.dataset.auto = "1";
    return true;
  }

  async function refresh() {
    const turn = ++latest;
    try {
      const data = await ask();
      if (turn !== latest) return;
      if (offerUnits(data.held)) {
        refresh();
        return;
      }
      show(data);
      panel.hidden = false;
    } catch (e) {
      if (turn !== latest) return;
      forget();
    }
  }

  function later() {
    clearTimeout(timer);
    timer = setTimeout(refresh, 200);
  }

  // The option that says which market's money the trade is in, if any yet.
  function market() {
    if (select.value === "new") return field("new_market").selectedOptions[0];
    return select.value ? select.selectedOptions[0] : null;
  }

  // Whose rate the cash ledger's field holds: at first, that of whatever the
  // page came with chosen, which the server has filled in or refused.
  let rateCurrency = null;

  // Another currency has its own rate: offer the one on file.
  function exchangeRate(option) {
    const rate = field("cash_rate");
    const offeredFor = field("cash_rate_for");
    if (rateCurrency === null) {
      rateCurrency = option ? option.dataset.currency : "";
      return;
    }
    if (!rate || !option) return;
    const now = option.dataset.currency;
    if (now === rateCurrency) return;
    rateCurrency = now;
    rate.value = option.dataset.rate;
    offeredFor.value = rate.value ? now : "";
    const note = part("rate_note");
    note.dataset.rate = option.dataset.rate;
    note.dataset.date = option.dataset.date || "";
    note.dataset.from = option.dataset.from || "";
    part("rate_from").textContent = "Latest rate on file, from " + note.dataset.from + ".";
    unmark(rate);
  }

  // Where the rate came from is said while the field still holds it, and a rate
  // from more than a week off the trade's date is warned about.
  const NEAR_DAYS = 7;

  function rateNote() {
    const rate = field("cash_rate");
    const note = part("rate_note");
    if (!rate || !note) return;
    const shown = Boolean(note.dataset.rate) && rate.value.trim() === note.dataset.rate;
    note.hidden = !shown;
    // No date typed gives NaN, which is not more than anything.
    const apart = Math.abs(Date.parse(field("date").value) - Date.parse(note.dataset.date));
    part("rate_warning").hidden = Boolean(note.dataset.saved) || !(apart / 86400000 > NEAR_DAYS);
    if (document.getElementById("cash_rate-error")) return;
    if (shown) rate.setAttribute("aria-describedby", note.id);
    else rate.removeAttribute("aria-describedby");
  }

  function currency() {
    if (!select) return;
    const option = market();
    const symbol = option ? option.dataset.symbol : "";
    form.querySelectorAll(".cur").forEach((span) => {
      span.textContent = symbol ? "(" + symbol + ")" : "";
    });
    exchangeRate(option);
  }

  // The message from the last save is about what was there before.
  function unmark(input) {
    input.classList.remove("is-invalid");
    const message = document.getElementById(input.id + "-error");
    if (message) {
      message.remove();
      describe(input, "");
    }
  }

  form.addEventListener("input", (event) => {
    const input = event.target;
    if (input.id === "instrument-search") return;
    if (input === units) {
      delete units.dataset.auto;
      if (field("type").value === "Div") ownUnits = true;
    }
    unmark(input);
    // Unticked, no rate is wanted.
    if (input === field("cash_record") && field("cash_rate")) unmark(field("cash_rate"));
    rateNote();
    later();
  });

  form.addEventListener("change", (event) => {
    if (event.target === select || event.target === field("date")) ownUnits = false;
    if (event.target.name === "type" && units.dataset.auto) {
      units.value = "";
      delete units.dataset.auto;
    }
    currency();
    rateNote();
    later();
  });

  // --- sell all -------------------------------------------------------------

  const sellAll = document.getElementById("sell-all");
  sellAll.hidden = false;
  sellAll.addEventListener("click", async () => {
    try {
      const data = await ask(); // for the date as it is now
      if (data.held !== null) {
        units.value = data.held;
        document.getElementById("units-error")?.remove();
        describe(units, "");
        refresh();
      } else {
        part("error").textContent = "Choose an instrument and a date first";
        part("error").hidden = false;
        panel.hidden = false;
      }
    } catch (e) {
      forget();
    }
  });

  // --- one save to a click --------------------------------------------------

  // The server ignores a repeat too: this only saves sending it.
  document.querySelectorAll('input[name="submission_id"]').forEach((input) => {
    input.form.addEventListener("submit", () => {
      sent = true;
      input.form.querySelector('button[type="submit"]').disabled = true;
    });
  });
  // Brought back by "Back" after saving: fetch a form that can be used.
  window.addEventListener("pageshow", (event) => {
    if (event.persisted && sent) location.reload();
  });

  // --- instrument type-ahead ------------------------------------------------

  function typeahead() {
    const box = form.querySelector(".typeahead");
    const search = document.getElementById("instrument-search");
    const list = document.getElementById("instrument-options");
    let items = []; // what is listed: {value, name}
    let active = -1;
    let turn = 0;

    const optionFor = (value) => Array.from(select.options).find((o) => o.value === value);

    function close() {
      turn += 1; // drop any answer still on its way
      list.hidden = true;
      search.setAttribute("aria-expanded", "false");
      search.removeAttribute("aria-activedescendant");
      active = -1;
    }

    // What the box says for the instrument that is chosen.
    function shown() {
      if (select.value === "new") return field("new_name").value.trim();
      return select.value ? optionFor(select.value).dataset.name : "";
    }

    function choose(value, name) {
      select.value = value;
      if (value === "new") {
        field("new_name").value = name;
      } else if (value) {
        search.value = optionFor(value).dataset.name;
      }
      search.classList.remove("is-invalid");
      select.dispatchEvent(new Event("change", { bubbles: true }));
    }

    function line(entry, index) {
      const item = document.createElement("li");
      item.id = "instrument-option-" + index;
      item.setAttribute("role", "option");
      item.setAttribute("aria-selected", "false");
      const name = document.createElement("span");
      name.textContent = entry.label;
      item.append(name);
      if (entry.note) {
        const note = document.createElement("small");
        note.textContent = entry.note;
        item.append(note);
      }
      item.addEventListener("click", () => {
        close();
        choose(entry.value, entry.name);
      });
      return item;
    }

    async function find() {
      const mine = ++turn;
      const typed = search.value.trim();
      // While the box only names the chosen one, offer the others too.
      const query = select.value && typed === shown() ? "" : typed;
      const url = form.dataset.searchUrl + "?q=" + encodeURIComponent(query);
      let found = [];
      try {
        const response = await fetch(url);
        if (response.ok) found = await response.json();
      } catch (e) {
        // offline: only "add new" is offered
      }
      if (mine !== turn || document.activeElement !== search) return;
      items = found.map((hit) => {
        const option = optionFor(String(hit.id));
        const market = option ? option.dataset.market : hit.market_code;
        return { value: String(hit.id), label: hit.name, note: market + ", " + hit.units + " held" };
      });
      items.push({
        value: "new",
        name: query,
        label: query ? "Add “" + query + "” as a new instrument" : "Add a new instrument",
      });
      list.replaceChildren(...items.map(line));
      list.hidden = false;
      search.setAttribute("aria-expanded", "true");
      active = -1;
    }

    function highlight(index) {
      active = index;
      Array.from(list.children).forEach((item, at) => {
        item.setAttribute("aria-selected", String(at === active));
      });
      if (active < 0) {
        search.removeAttribute("aria-activedescendant");
        return;
      }
      search.setAttribute("aria-activedescendant", list.children[active].id);
      list.children[active].scrollIntoView({ block: "nearest" });
    }

    function move(step) {
      if (!items.length) return;
      // From nothing highlighted, "up" goes to the last entry.
      const from = active < 0 && step < 0 ? 0 : active;
      highlight((from + step + items.length) % items.length);
    }

    search.addEventListener("focus", () => {
      search.select();
      find();
    });
    // Typing changes nothing by itself: only picking an entry does.
    search.addEventListener("input", () => {
      highlight(-1); // it was for the list of what was typed before
      find();
    });
    search.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        if (list.hidden) find();
        else move(event.key === "ArrowDown" ? 1 : -1);
      } else if (event.key === "Enter" && !list.hidden) {
        event.preventDefault();
        const pick = items[active]; // only one the user has highlighted
        if (!pick) return;
        close();
        choose(pick.value, pick.name);
      } else if (event.key === "Escape") {
        close();
        if (select.value) search.value = shown();
      }
    });
    // Keeps the focus (and so the list) while an entry is being tapped.
    list.addEventListener("mousedown", (event) => event.preventDefault());
    search.addEventListener("blur", () => {
      close();
      const typed = search.value.trim().toLowerCase();
      if (select.value && typed === shown().toLowerCase()) return;
      const same = Array.from(select.options).filter(
        (o) => typed && (o.dataset.name || "").toLowerCase() === typed,
      );
      // A name typed in full picks it; anything less leaves the choice alone.
      if (same.length === 1) choose(same[0].value);
      else if (select.value) search.value = shown();
    });

    if (select.value === "new") search.value = field("new_name").value;
    else if (select.value) search.value = optionFor(select.value).dataset.name;
    // A refused save focuses the field at fault: the box now stands for it.
    const refused = select.hasAttribute("autofocus");
    select.hidden = true;
    box.hidden = false;
    document.getElementById("instrument-label").htmlFor = search.id;
    if (refused) {
      search.focus();
      close(); // no list over the message
    }
  }

  if (select) typeahead();
  currency();
  rateNote(); // the date may have been brought back by the browser
  refresh();
})();
