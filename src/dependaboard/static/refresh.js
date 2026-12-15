(function () {
  "use strict";

  const POLL_MS = 500;
  const MAX_POLL_FAILURES = 5;

  const form = document.getElementById("refresh-form");
  const region = document.getElementById("refresh-status");
  const bar = document.getElementById("refresh-progress");
  const text = document.getElementById("refresh-text");
  // The loading page (no form) and a dashboard whose data expired: the server
  // already started the fetch, so the script only follows it and reloads, letting
  // the server show the outcome.
  const resume = Boolean(region && region.dataset && region.dataset.resume === "true");
  if (!window.fetch || !region || !bar || !text || (!form && !resume)) {
    return;
  }
  const button = form ? form.querySelector("button") : null;
  const cancel = document.getElementById("refresh-cancel");

  function show(message) {
    text.textContent = message;
  }

  function setCancel(visible) {
    if (cancel) {
      cancel.hidden = !visible;
      cancel.disabled = false;
    }
  }

  // Set once the UI has reported a failure, so a poll still in flight cannot
  // overwrite that message; cleared when a new refresh starts.
  let stopped = false;

  function fail(message) {
    stopped = true;
    show(message);
    setCancel(false);
    if (button) {
      button.disabled = false;
    }
  }

  // Resume mode defers every outcome to the server; otherwise report it inline.
  function finish(message) {
    if (resume) {
      window.location.reload();
    } else {
      fail(message);
    }
  }

  function render(status) {
    const total = Number(status.total) || 0;
    const done = Number(status.done) || 0;
    bar.max = Math.max(total, 1);
    bar.value = Math.min(done, bar.max);
    const label = resume && !form ? "Loading" : "Refreshing";
    show(total > 0 ? label + ": " + done + " / " + total + " repos" : label + "…");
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
        if (stopped) {
          return;
        }
        if (status.state === "done") {
          window.location.reload();
        } else if (status.state === "error") {
          finish("Refresh failed: " + (status.message || "unknown error"));
        } else if (status.state === "cancelled") {
          finish("Refresh cancelled");
        } else if (status.state === "running") {
          render(status);
          window.setTimeout(function () {
            poll(0);
          }, POLL_MS);
        } else {
          finish("Refresh lost, reload and retry");
        }
      })
      .catch(function () {
        if (stopped) {
          return;
        }
        if (failures + 1 >= MAX_POLL_FAILURES) {
          fail("Refresh failed, check the server");
          return;
        }
        window.setTimeout(function () {
          poll(failures + 1);
        }, POLL_MS);
      });
  }

  if (cancel) {
    cancel.addEventListener("click", function () {
      cancel.disabled = true;
      window
        .fetch("/refresh/cancel", { method: "POST", headers: { Accept: "application/json" } })
        .then(function (response) {
          if (!response.ok) {
            throw new Error("cancel " + response.status);
          }
        })
        .catch(function () {
          fail("Cancel failed, check the server");
        });
    });
  }

  if (resume) {
    poll(0);
    return;
  }

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    if (button) {
      button.disabled = true;
    }
    stopped = false;
    region.hidden = false;
    setCancel(true);
    bar.max = 1;
    bar.value = 0;
    show("Starting refresh…");
    window
      .fetch("/refresh/start", { method: "POST", headers: { Accept: "application/json" } })
      .then(function (response) {
        if (response.status === 429) {
          return response.json().then(function (body) {
            const wait = Number(body.retry_after) || 60;
            fail("Refresh is limited to once a minute. Try again in " + wait + " s.");
          });
        }
        if (response.status !== 202) {
          throw new Error("start " + response.status);
        }
        poll(0);
        return undefined;
      })
      .catch(function () {
        fail("Refresh failed, check the server");
      });
  });
})();
