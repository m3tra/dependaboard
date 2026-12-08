(function () {
  "use strict";

  const SEVERITY_COLORS = {
    critical: "#8f0b24",
    high: "#a33b00",
    medium: "#6e4e00",
    low: "#0a5a8c",
    unknown: "#57606a",
  };
  const NEUTRAL_COLOR = "#0b5cad";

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
      return SEVERITY_COLORS[label] || NEUTRAL_COLOR;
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
        backgroundColor: SEVERITY_COLORS[severity] || NEUTRAL_COLOR,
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
    barChart(
      "chart-severity",
      data.severity.labels,
      data.severity.counts,
      colorsFor(data.severity.labels)
    );
    repoChart(data.repos);
    barChart("chart-ecosystems", data.ecosystems.labels, data.ecosystems.counts, NEUTRAL_COLOR);
    barChart("chart-age", data.age.labels, data.age.counts, NEUTRAL_COLOR);
  }

  init();
})();
