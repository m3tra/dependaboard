(function () {
  "use strict";

  const POLL_MS = 500;
  const MAX_POLL_FAILURES = 5;

  const form = document.getElementById("refresh-form");
  const region = document.getElementById("refresh-status");
  const bar = document.getElementById("refresh-progress");
  const text = document.getElementById("refresh-text");
  if (!window.fetch || !form || !region || !bar || !text) {
    return;
  }
  const button = form.querySelector("button");

  function show(message) {
    text.textContent = message;
  }

  function fail(message) {
    show(message);
    if (button) {
      button.disabled = false;
    }
  }

  function render(status) {
    const total = Number(status.total) || 0;
    const done = Number(status.done) || 0;
    bar.max = Math.max(total, 1);
    bar.value = Math.min(done, bar.max);
    show(total > 0 ? "Refreshing: " + done + " / " + total + " repos" : "Refreshing…");
  }

  function poll(failures) {
    window
      .fetch("/refresh/status", { headers: { Accept: "application/json" } })
      .then(function (response) {
        if (!response.ok) {
          throw new Error("status " + response.status);
        }
        return response.json();
      })
      .then(function (status) {
        if (status.state === "done") {
          window.location.reload();
        } else if (status.state === "error") {
          fail("Refresh failed: " + (status.message || "unknown error"));
        } else if (status.state === "running") {
          render(status);
          window.setTimeout(function () {
            poll(0);
          }, POLL_MS);
        } else {
          fail("Refresh lost, reload and retry");
        }
      })
      .catch(function () {
        if (failures + 1 >= MAX_POLL_FAILURES) {
          fail("Refresh failed, check the server");
          return;
        }
        window.setTimeout(function () {
          poll(failures + 1);
        }, POLL_MS);
      });
  }

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    if (button) {
      button.disabled = true;
    }
    region.hidden = false;
    bar.max = 1;
    bar.value = 0;
    show("Starting refresh…");
    window
      .fetch("/refresh/start", { method: "POST", headers: { Accept: "application/json" } })
      .then(function (response) {
        if (response.status !== 202) {
          throw new Error("start " + response.status);
        }
        poll(0);
      })
      .catch(function () {
        fail("Refresh failed, check the server");
      });
  });
})();
