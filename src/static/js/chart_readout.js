// The value-and-cost charts: one day read under the pointer, the finger or the
// arrow keys. The server writes every day it may show, as the page writes money;
// this only chooses a day, copies it into the readout and marks it on the
// drawing. Without it the page is as the server sent it.
(function () {
  "use strict";

  const SVG = "http://www.w3.org/2000/svg";
  // The width of the drawing's box, and its height (domain.history).
  const WIDTH = 1000;
  const HEIGHT = 300;
  // A press that has moved this far is a drag, not a click.
  const DRAG = 8;

  function draw(parent, tag, name) {
    const element = document.createElementNS(SVG, tag);
    element.setAttribute("class", name);
    parent.appendChild(element);
    return element;
  }

  function points(plot, line) {
    const found = plot.querySelector(line).getAttribute("points");
    return found.split(" ").map((point) => point.split(","));
  }

  function setUp(readout) {
    const plot = readout.parentElement.querySelector(".chart-plot");
    const days = readout.querySelectorAll(".chart-days > li");
    const day = readout.querySelector(".chart-readout-day");
    const live = readout.querySelector(".chart-readout-live");
    const value = points(plot, "polyline.chart-value");
    const cost = points(plot, "polyline.chart-cost");
    // Where the chart is itself a link, the keys are the link's.
    const link = plot.closest("a");
    const target = link || plot;

    const cursor = draw(plot, "g", "chart-cursor");
    const rule = draw(cursor, "line", "chart-cursor-line");
    rule.setAttribute("y1", "0");
    rule.setAttribute("y2", String(HEIGHT));
    // A line of no length with round ends is a dot that is not stretched.
    const costDot = draw(cursor, "path", "chart-cursor-cost");
    const costHole = draw(cursor, "path", "chart-cursor-hole");
    const valueDot = draw(cursor, "path", "chart-cursor-value");

    let shown = null;
    let press = null;
    let dragged = false;

    const copy = (n) => Array.from(days[n].childNodes, (node) => node.cloneNode(true));

    function show(n, announce) {
      if (n === shown && !announce) return;
      shown = n;
      const [x, y] = value[n];
      rule.setAttribute("x1", x);
      rule.setAttribute("x2", x);
      valueDot.setAttribute("d", `M${x},${y}h0`);
      costDot.setAttribute("d", `M${x},${cost[n][1]}h0`);
      costHole.setAttribute("d", `M${x},${cost[n][1]}h0`);
      cursor.removeAttribute("hidden");
      day.replaceChildren(...copy(n));
      readout.classList.add("reading");
      // Said aloud for the keys only: a moving pointer would never stop talking.
      live.replaceChildren(...(announce ? copy(n) : []));
    }

    function rest() {
      shown = null;
      cursor.setAttribute("hidden", "");
      readout.classList.remove("reading");
      live.replaceChildren();
    }

    function nearest(clientX) {
      const box = plot.getBoundingClientRect();
      const x = ((clientX - box.left) / box.width) * WIDTH;
      let best = 0;
      value.forEach((point, n) => {
        if (Math.abs(point[0] - x) < Math.abs(value[best][0] - x)) best = n;
      });
      return best;
    }

    plot.addEventListener("pointerdown", (event) => {
      press = { x: event.clientX, y: event.clientY };
      dragged = false;
      show(nearest(event.clientX));
    });
    plot.addEventListener("pointermove", (event) => {
      if (press && event.buttons) {
        const far = Math.hypot(event.clientX - press.x, event.clientY - press.y);
        if (far > DRAG) dragged = true;
      }
      show(nearest(event.clientX));
    });
    // A finger leaves as it is lifted, and the day it left is there to be read.
    plot.addEventListener("pointerleave", (event) => {
      if (event.pointerType !== "touch") rest();
    });
    // The page has taken the touch to scroll with.
    plot.addEventListener("pointercancel", rest);
    document.addEventListener("pointerdown", (event) => {
      if (!plot.contains(event.target)) rest();
    });

    if (link) {
      link.addEventListener("dragstart", (event) => event.preventDefault());
      link.addEventListener("click", (event) => {
        // "detail" is 0 for Enter, which is never the end of a drag.
        if (dragged && event.detail) event.preventDefault();
        dragged = false;
      });
    } else {
      plot.setAttribute("tabindex", "0");
    }
    target.setAttribute(
      "aria-describedby",
      readout.querySelector(".chart-readout-hint").id,
    );
    target.addEventListener("blur", rest);
    target.addEventListener("keydown", (event) => {
      if (event.altKey || event.ctrlKey || event.metaKey) return;
      const last = value.length - 1;
      let n;
      if (event.key === "ArrowLeft") n = shown === null ? last : Math.max(shown - 1, 0);
      else if (event.key === "ArrowRight") n = shown === null ? last : Math.min(shown + 1, last);
      else if (event.key === "Home") n = 0;
      else if (event.key === "End") n = last;
      else if (event.key === "Escape" && shown !== null) {
        event.preventDefault();
        rest();
        return;
      } else return;
      event.preventDefault();
      show(n, true);
    });

    rest();
    plot.classList.add("chart-readable");
    // Held out of sight, a day keeps the readout's room, so nothing jumps.
    day.replaceChildren(...copy(days.length - 1));
    readout.hidden = false;
  }

  document.querySelectorAll("[data-chart-readout]").forEach(setUp);
})();
