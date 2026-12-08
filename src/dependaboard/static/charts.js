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

  function repoChart(repos) {
    const target = canvas("chart-repos");
    if (target === null) {
      return;
    }
    const datasets = Object.keys(repos.series).map(function (severity) {
      return {
        label: severity.charAt(0).toUpperCase() + severity.slice(1),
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
  }

  init();
})();
