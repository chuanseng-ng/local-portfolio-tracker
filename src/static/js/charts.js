// The allocation ring. Its figures arrive as strings in a JSON block; amounts
// are listed on the page itself, so the chart shows shares only.
(function () {
  "use strict";

  const canvas = document.getElementById("allocation-chart");
  const source = document.getElementById("allocation-data");
  if (!canvas || !source || !window.Chart) return;
  const rows = JSON.parse(source.textContent);

  function token(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function colours() {
    return rows.map((row) => token("--series-" + row.slot));
  }

  const chart = new window.Chart(canvas, {
    type: "doughnut",
    data: {
      labels: rows.map((row) => row.label),
      datasets: [
        {
          data: rows.map((row) => Number(row.value)),
          backgroundColor: colours(),
          borderColor: token("--ft-surface"),
          borderWidth: 3,
        },
      ],
    },
    options: {
      maintainAspectRatio: false,
      cutout: "68%",
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: { label: (item) => " " + rows[item.dataIndex].share },
        },
      },
    },
  });

  // Follow the light/dark switch.
  new MutationObserver(() => {
    chart.data.datasets[0].backgroundColor = colours();
    chart.data.datasets[0].borderColor = token("--ft-surface");
    chart.update("none");
  }).observe(document.documentElement, { attributeFilter: ["data-bs-theme"] });
})();
