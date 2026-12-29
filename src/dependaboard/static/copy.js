(function () {
  "use strict";

  // Boxes with a command or version to copy. Delegated on document, since
  // filters.js replaces them.
  const RESET_MS = 2000;
  const ANNOUNCE_ID = "announce";
  let marked = null;
  let timer = null;

  function announce(text) {
    const status = document.getElementById(ANNOUNCE_ID);
    if (status) {
      status.textContent = text;
    }
  }

  function clear() {
    window.clearTimeout(timer);
    if (marked) {
      marked.classList.remove("copied");
      marked = null;
      announce("");
    }
  }

  // The icon turns into a check mark; the text stays, so nothing moves.
  function showCopied(button) {
    clear();
    marked = button;
    button.classList.add("copied");
    announce("Copied");
    timer = window.setTimeout(clear, RESET_MS);
  }

  document.addEventListener("click", function (event) {
    const button = event.target.closest ? event.target.closest("button.copy") : null;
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
