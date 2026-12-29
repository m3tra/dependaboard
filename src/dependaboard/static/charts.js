(function () {
  "use strict";

  // Empty string (tokens not loaded) becomes undefined so Chart.js uses its defaults.
  function token(name) {
    const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return value === "" ? undefined : value;
  }

  function applyTheme() {
    const defaults = window.Chart.defaults;
    const muted = token("--muted");
    const border = token("--border");
    if (muted !== undefined) {
      defaults.color = muted;
    }
    if (border !== undefined) {
      defaults.borderColor = border;
    }
  }

  function readData() {
    const element = document.getElementById("chart-data");
    if (element === null) {
      return null;
    }
    try {
      return JSON.parse(element.textContent);
    } catch (err) {
      return null;
    }
  }

  function canvas(id) {
    return document.getElementById(id);
  }

  const TREND_RANGES = [30, 90, 180, 365];
  const TREND_DEFAULT = 90;
  const TREND_ID = "chart-trend";
  const LINE_WIDTH = 1.5;
  // Appended to a #rrggbb color: about 30% opaque.
  const FAINT = "4d";
  // The trend range survives the in-place swap that filters.js does.
  let rememberedRange = null;

  function trendRange(select) {
    const days = Number(select.value);
    return TREND_RANGES.indexOf(days) === -1 ? TREND_DEFAULT : days;
  }

  function lastN(values, days) {
    return values.slice(Math.max(0, values.length - days));
  }

  // The server wrote one sentence per range.
  function showNote(days) {
    document.querySelectorAll(".trend-note").forEach(function (note) {
      note.hidden = note.dataset.days !== String(days);
    });
  }

  function dataset(label, line, fill) {
    return {
      label: label,
      data: [],
      fill: "origin",
      backgroundColor: fill,
      borderColor: line,
      borderWidth: LINE_WIDTH,
      pointRadius: 0,
    };
  }

  // The first dataset is drawn on top of the second.
  function datasets() {
    const serious = token("--sev-high");
    const all = token("--accent");
    return [
      dataset("Critical and high", serious, serious),
      dataset("All", all, all === undefined ? undefined : all + FAINT),
    ];
  }

  function trendChart(trend) {
    const target = canvas(TREND_ID);
    const select = canvas("trend-range");
    if (target === null || select === null) {
      return;
    }
    if (![trend.labels, trend.serious, trend.all].every(Array.isArray)) {
      return;
    }
    // Before any data is read, or the labels and the data show different days.
    if (rememberedRange !== null) {
      select.value = String(rememberedRange);
    }
    const data = { labels: [], datasets: datasets() };

    function cut(days) {
      data.labels = lastN(trend.labels, days);
      data.datasets[0].data = lastN(trend.serious, days);
      data.datasets[1].data = lastN(trend.all, days);
      showNote(days);
    }

    cut(trendRange(select));
    const chart = new window.Chart(target, {
      type: "line",
      data: data,
      options: {
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        plugins: { legend: { display: false } },
        scales: {
          x: { grid: { display: false }, ticks: { maxTicksLimit: 3, maxRotation: 0 } },
          y: { beginAtZero: true, ticks: { precision: 0, maxTicksLimit: 4 } },
        },
      },
    });
    select.addEventListener("change", function () {
      rememberedRange = trendRange(select);
      cut(rememberedRange);
      chart.update();
    });
  }

  // Chart.js keeps a registry per canvas; free it before filters.js replaces the DOM.
  function destroyChart() {
    if (typeof window.Chart !== "function" || typeof window.Chart.getChart !== "function") {
      return;
    }
    const existing = window.Chart.getChart(TREND_ID);
    if (existing) {
      existing.destroy();
    }
  }

  function init() {
    if (typeof window.Chart !== "function") {
      return;
    }
    const data = readData();
    if (data === null) {
      return;
    }
    applyTheme();
    trendChart(data);
  }

  document.addEventListener("dependaboard:before-swap", destroyChart);
  document.addEventListener("dependaboard:swapped", init);
  init();
})();
