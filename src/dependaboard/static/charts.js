(function () {
  "use strict";

  const SEVERITY_TOKENS = {
    critical: "--sev-critical",
    high: "--sev-high",
    medium: "--sev-medium",
    low: "--sev-low",
    unknown: "--sev-unknown",
  };

  // Empty string (tokens not loaded) becomes undefined so Chart.js uses its defaults.
  function token(name) {
    const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return value === "" ? undefined : value;
  }

  function severityColor(severity) {
    if (!Object.prototype.hasOwnProperty.call(SEVERITY_TOKENS, severity)) {
      return token("--accent");
    }
    return token(SEVERITY_TOKENS[severity]);
  }

  function applyTheme() {
    const defaults = window.Chart.defaults;
    const muted = token("--muted");
    const border = token("--border");
    if (muted !== undefined) {
      defaults.color = muted;
    }
    const text = token("--text");
    if (text !== undefined) {
      defaults.plugins.legend.labels.color = text;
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

  function colorsFor(labels) {
    return labels.map(function (label) {
      return severityColor(label);
    });
  }

  function barChart(id, labels, counts, colors) {
    const target = canvas(id);
    if (target === null) {
      return;
    }
    new window.Chart(target, {
      type: "bar",
      data: {
        labels: labels,
        datasets: [{ label: "Alerts", data: counts, backgroundColor: colors }],
      },
      options: {
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: { y: { beginAtZero: true, ticks: { precision: 0 } } },
      },
    });
  }

  function capitalize(word) {
    return word.charAt(0).toUpperCase() + word.slice(1);
  }

  // Object key order is not reliable (the server's JSON sorts keys), so stack in
  // the fixed severity order: critical first.
  function severitiesIn(series) {
    return Object.keys(SEVERITY_TOKENS).filter(function (severity) {
      return Array.isArray(series[severity]);
    });
  }

  function repoChart(repos) {
    const target = canvas("chart-repos");
    if (target === null) {
      return;
    }
    const datasets = severitiesIn(repos.series).map(function (severity) {
      return {
        label: capitalize(severity),
        data: repos.series[severity],
        backgroundColor: severityColor(severity),
      };
    });
    new window.Chart(target, {
      type: "bar",
      data: { labels: repos.labels, datasets: datasets },
      options: {
        indexAxis: "y",
        maintainAspectRatio: false,
        scales: {
          x: { stacked: true, beginAtZero: true, ticks: { precision: 0 } },
          y: { stacked: true },
        },
      },
    });
  }

  const TREND_RANGES = [30, 90, 180, 365];
  const TREND_DEFAULT = 90;
  const CHART_IDS = ["chart-severity", "chart-repos", "chart-ecosystems", "chart-age", "chart-trend"];
  // The trend range survives the in-place swap that filters.js does.
  let rememberedRange = null;

  function trendRange(select) {
    const days = Number(select.value);
    return TREND_RANGES.indexOf(days) === -1 ? TREND_DEFAULT : days;
  }

  function lastN(values, days) {
    return values.slice(Math.max(0, values.length - days));
  }

  function trendChart(trend) {
    const target = canvas("chart-trend");
    const select = canvas("trend-range");
    if (trend === undefined || trend === null || target === null || select === null) {
      return;
    }
    if (!Array.isArray(trend.labels) || typeof trend.series !== "object" || trend.series === null) {
      return;
    }
    const severities = severitiesIn(trend.series);
    const datasets = severities.map(function (severity) {
      const color = severityColor(severity);
      return {
        label: capitalize(severity),
        data: lastN(trend.series[severity], trendRange(select)),
        fill: true,
        backgroundColor: color,
        borderColor: color,
        borderWidth: 1,
        pointRadius: 0,
      };
    });
    if (rememberedRange !== null && TREND_RANGES.indexOf(rememberedRange) !== -1) {
      select.value = String(rememberedRange);
    }
    const chart = new window.Chart(target, {
      type: "line",
      data: { labels: lastN(trend.labels, trendRange(select)), datasets: datasets },
      options: {
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        scales: {
          x: { ticks: { autoSkip: true, maxTicksLimit: 8 } },
          y: { stacked: true, beginAtZero: true, ticks: { precision: 0 } },
        },
      },
    });
    select.addEventListener("change", function () {
      const days = trendRange(select);
      rememberedRange = days;
      chart.data.labels = lastN(trend.labels, days);
      chart.data.datasets.forEach(function (dataset, index) {
        dataset.data = lastN(trend.series[severities[index]], days);
      });
      chart.update();
    });
  }

  // Chart.js keeps a registry per canvas; free it before filters.js replaces the DOM.
  function destroyAll() {
    if (typeof window.Chart !== "function" || typeof window.Chart.getChart !== "function") {
      return;
    }
    CHART_IDS.forEach(function (id) {
      const existing = window.Chart.getChart(id);
      if (existing) {
        existing.destroy();
      }
    });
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
    barChart(
      "chart-severity",
      data.severity.labels,
      data.severity.counts,
      colorsFor(data.severity.labels)
    );
    repoChart(data.repos);
    barChart("chart-ecosystems", data.ecosystems.labels, data.ecosystems.counts, token("--accent"));
    barChart("chart-age", data.age.labels, data.age.counts, token("--accent"));
    trendChart(data.trend);
  }

  document.addEventListener("dependaboard:before-swap", destroyAll);
  document.addEventListener("dependaboard:swapped", init);
  init();
})();
