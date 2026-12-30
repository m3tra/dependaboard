(function () {
  "use strict";

  // The page with the code: reload once GitHub has answered, so the server shows
  // what came of it.
  const POLL_MS = 2000;
  const MAX_FAILURES = 5;
  const text = document.getElementById("login-status");
  if (!window.fetch || !text) {
    return;
  }

  function wait(failures) {
    window.setTimeout(function () {
      ask(failures);
    }, POLL_MS);
  }

  function ask(failures) {
    window
      .fetch("/login/status", { headers: { Accept: "application/json" } })
      .then(function (response) {
        if (!response.ok) {
          throw new Error("status " + response.status);
        }
        return response.json();
      })
      .then(function (status) {
        if (status.state === "waiting") {
          wait(0);
        } else {
          window.location.reload();
        }
      })
      .catch(function () {
        if (failures + 1 >= MAX_FAILURES) {
          text.textContent = "dependaboard does not answer. Start it and reload this page.";
          return;
        }
        wait(failures + 1);
      });
  }

  wait(0);
})();
