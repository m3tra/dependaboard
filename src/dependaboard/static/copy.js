(function () {
  "use strict";

  // "Copy fix" and "Copy version" buttons. Delegated on document, since filters.js replaces them.
  const RESET_MS = 2000;

  function showCopied(button) {
    const label = button.querySelector(".copy-label");
    // Kept from the first click, in case of another before the reset.
    button.dataset.label = button.dataset.label || label.textContent;
    label.textContent = "Copied";
    window.setTimeout(function () {
      label.textContent = button.dataset.label;
    }, RESET_MS);
  }

  document.addEventListener("click", function (event) {
    const button = event.target.closest ? event.target.closest("button.copy-fix") : null;
    if (!button) {
      return;
    }
    const text = button.dataset.copy;
    const clipboard = window.navigator.clipboard;
    const copied = clipboard ? clipboard.writeText(text) : Promise.reject(new Error("no clipboard"));
    copied.then(
      function () {
        showCopied(button);
      },
      function () {
        window.prompt("Copy this text:", text);
      }
    );
  });
})();
