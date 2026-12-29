(function () {
  "use strict";

  // Filters and links with the class "swap" replace the #live region in place, so
  // the page keeps its scroll position. Without JS they stay plain GET links and
  // a form, and any unexpected response falls back to a normal navigation.
  const LIVE_ID = "live";
  const STATUS_ID = "refresh-status";
  const SEARCH_ID = "q";
  const ALERTS_ID = "alerts";
  const COUNT_ID = "result-count";
  const ANNOUNCE_ID = "announce";
  const CHARTS_ID = "charts";
  const CHART_DATA_ID = "chart-data";
  if (!window.fetch || !window.DOMParser || !document.getElementById(LIVE_ID)) {
    return;
  }

  let controller = null;
  let sequence = 0;
  let shown = window.location.pathname + window.location.search;

  function emit(name) {
    document.dispatchEvent(new window.CustomEvent(name));
  }

  function fallback(url) {
    window.location.assign(url);
  }

  // The data expired and the server began a refresh this page is not following.
  function refreshBegan(parsed) {
    const next = parsed.getElementById(STATUS_ID);
    const current = document.getElementById(STATUS_ID);
    return Boolean(
      next && next.dataset && next.dataset.resume === "true" && current && current.hidden
    );
  }

  function sameText(parsed, id) {
    const next = parsed.getElementById(id);
    const current = document.getElementById(id);
    return Boolean(next && current && next.textContent === current.textContent);
  }

  // Same numbers and same notes: the drawn charts can stay as they are.
  function sameCharts(parsed) {
    return sameText(parsed, CHARTS_ID) && sameText(parsed, CHART_DATA_ID);
  }

  // The charts must not leave the page, not even briefly, or they redraw.
  function replaceAroundCharts(current, next, parsed) {
    const kept = document.getElementById(CHARTS_ID);
    const fresh = parsed.getElementById(CHARTS_ID);
    Array.from(current.childNodes).forEach(function (node) {
      if (node !== kept) {
        node.remove();
      }
    });
    let before = kept;
    Array.from(next.childNodes).forEach(function (node) {
      if (node === fresh) {
        before = null;
        return;
      }
      current.insertBefore(document.importNode(node, true), before);
    });
    current.removeAttribute("aria-busy");
  }

  function replaceAll(current, next) {
    emit("dependaboard:before-swap");
    current.replaceWith(document.importNode(next, true));
    emit("dependaboard:swapped");
  }

  // One history entry per change of filters, so Back undoes the last one.
  function remember(url) {
    const parsed = new window.URL(url, window.location.href);
    const target = parsed.pathname + parsed.search;
    if (target === shown) {
      window.history.replaceState(null, "", url);
    } else {
      window.history.pushState(null, "", url);
    }
    shown = target;
  }

  function restoreFocus(control, previous, keepTyped) {
    // Without this, focus on a heading stuck to the top moves the page.
    control.focus({ preventScroll: true });
    if (control.type === "search" && keepTyped) {
      // Keep what was typed while the request was running.
      control.value = previous.value;
      control.setSelectionRange(control.value.length, control.value.length);
    }
  }

  // The used link can be gone, such as "Clear filters", or inside a closed list,
  // where it cannot take the focus.
  function focusAgain(id, previous, keepTyped) {
    const control = document.getElementById(id);
    if (control) {
      restoreFocus(control, previous, keepTyped);
    }
    const alerts = document.getElementById(ALERTS_ID);
    if (alerts && (!control || document.activeElement !== control)) {
      alerts.focus({ preventScroll: true });
    }
  }

  // The count is replaced with the page, which screen readers do not notice.
  function announceCount() {
    const count = document.getElementById(COUNT_ID);
    const status = document.getElementById(ANNOUNCE_ID);
    if (count && status) {
      status.textContent = count.textContent;
    }
  }

  function swap(html, url, fromHistory) {
    const parsed = new window.DOMParser().parseFromString(html, "text/html");
    const next = parsed.getElementById(LIVE_ID);
    const current = document.getElementById(LIVE_ID);
    if (!next || !current || refreshBegan(parsed)) {
      // Loading page, error page, anything else without the region, or a page
      // that must be loaded in full to follow the refresh.
      fallback(url);
      return;
    }
    const active = document.activeElement;
    const focusId = active && active.id ? active.id : "";
    const left = window.scrollX;
    const top = window.scrollY;
    if (sameCharts(parsed)) {
      replaceAroundCharts(current, next, parsed);
    } else {
      replaceAll(current, next);
    }
    if (fromHistory) {
      shown = url;
    } else {
      remember(url);
    }
    announceCount();
    if (focusId) {
      focusAgain(focusId, active, !fromHistory);
    }
    // The browser anchors its scroll position to what stayed, such as the chart.
    window.scrollTo(left, top);
  }

  function cancelLoad() {
    if (controller) {
      controller.abort();
      controller = null;
    }
    sequence += 1;
  }

  function load(url, fromHistory) {
    cancelLoad();
    controller = new window.AbortController();
    const mine = sequence;
    const live = document.getElementById(LIVE_ID);
    live.setAttribute("aria-busy", "true");
    window
      .fetch(url, { headers: { Accept: "text/html" }, signal: controller.signal })
      .then(function (response) {
        const type = response.headers.get("content-type") || "";
        if (!response.ok || type.indexOf("text/html") === -1) {
          throw new Error("unexpected " + response.status);
        }
        return response.text();
      })
      .then(function (html) {
        if (mine === sequence) {
          swap(html, url, fromHistory);
        }
      })
      .catch(function (err) {
        // A newer request superseded this one: not a failure.
        if (mine === sequence && !(err && err.name === "AbortError")) {
          fallback(url);
        }
      });
  }

  function formUrl(form) {
    const query = new window.URLSearchParams(new window.FormData(form)).toString();
    return form.getAttribute("action") + (query ? "?" + query : "");
  }

  // Links were made before the user typed, so add a search not yet submitted.
  function withTypedSearch(href) {
    const box = document.getElementById(SEARCH_ID);
    if (!box || box.value === box.defaultValue) {
      return href;
    }
    const url = new window.URL(href, window.location.href);
    url.searchParams.set("q", box.value);
    return url.pathname + url.search;
  }

  function isPlainClick(event) {
    return event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey;
  }

  // Back and Forward; links to a #part of the page also send this.
  window.addEventListener("popstate", function () {
    const url = window.location.pathname + window.location.search;
    if (url === shown) {
      cancelLoad();
      document.getElementById(LIVE_ID).removeAttribute("aria-busy");
    } else {
      load(url, true);
    }
  });

  // Delegated on document so the listeners survive each swap.
  document.addEventListener("change", function (event) {
    const form = event.target.closest ? event.target.closest("form.filters") : null;
    if (form) {
      load(formUrl(form));
    }
  });

  // Some browsers send this for the search box's clear button, which does not
  // send "change". They also send it for Enter, which already submits the form.
  document.addEventListener("search", function (event) {
    const form = event.target.closest ? event.target.closest("form.filters") : null;
    if (form && event.target.value === "") {
      load(formUrl(form));
    }
  });

  document.addEventListener("submit", function (event) {
    if (event.target.matches && event.target.matches("form.filters")) {
      event.preventDefault();
      load(formUrl(event.target));
    }
  });

  document.addEventListener("click", function (event) {
    if (event.defaultPrevented || !isPlainClick(event) || !event.target.closest) {
      return;
    }
    const link = event.target.closest("#" + LIVE_ID + " a.swap");
    if (link && link.getAttribute("href")) {
      event.preventDefault();
      load(withTypedSearch(link.getAttribute("href")));
    }
  });
})();
