(function () {
  "use strict";

  // "Copy fix" buttons. Delegated on document, since filters.js replaces them.
  const RESET_MS = 2000;

  function showCopied(button) {
    const label = button.querySelector(".copy-label");
    label.textContent = "Copied";
    window.setTimeout(function () {
      label.textContent = "Copy fix";
    }, RESET_MS);
  }

  document.addEventListener("click", function (event) {
    const button = event.target.closest ? event.target.closest("button.copy-fix") : null;
    if (!button) {
      return;
    }
    const command = button.dataset.command;
    const clipboard = window.navigator.clipboard;
    const copied = clipboard ? clipboard.writeText(command) : Promise.reject(new Error("no clipboard"));
    copied.then(
      function () {
        showCopied(button);
      },
      function () {
        window.prompt("Copy this command:", command);
      }
    );
  });
})();
