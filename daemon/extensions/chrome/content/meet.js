// Content script on https://meet.google.com/* (§8.1, task 8), a classic script loaded
// at `document_start` after `lib/meet_logic.js`. A thin DOM layer: works only in a tab
// opened by `meet_join` (marker in the URL checked once, at document start),
// describes buttons for `runAutojoin`, clicks the chosen elements and sends the result.
//
// Privacy: the DOM is read only locally. Only constants (`type`, `kind`, `reason`)
// go to the service worker, and nothing goes to the console.
(() => {
  const M = globalThis.ZerknijMeet;
  if (!M || location.hash !== M.MARKER) return;

  const SELECTOR = 'button, [role="button"]';
  let current = []; // elements from the last description: `click(index)` refers to them
  let finished = false;

  function describe() {
    current = Array.from(document.querySelectorAll(SELECTOR));
    return current.map((element) => ({
      text: element.innerText ?? "",
      ariaLabel: element.getAttribute("aria-label"),
      muted: element.getAttribute("data-is-muted"),
      disabled: element.hasAttribute("disabled") || element.getAttribute("aria-disabled") === "true",
    }));
  }

  function click(index) {
    const element = current[index];
    if (!element || !element.isConnected) throw new Error("element disappeared");
    element.click();
  }

  function loadSettings() {
    return chrome.runtime.sendMessage({ type: "meet_settings" });
  }

  function finish(kind, reason) {
    if (finished) return;
    finished = true;
    try {
      // Without the marker, a reload by the user does not join again.
      history.replaceState(history.state, "", location.pathname + location.search);
    } catch {
      // the URL stays; the result goes to the service worker anyway
    }
    const message = { type: "meet_result", kind };
    if (reason !== undefined) message.reason = reason;
    try {
      Promise.resolve(chrome.runtime.sendMessage(message)).catch(() => {});
    } catch {
      // service worker unavailable: the daemon will report no_result after the timeout (decision 16)
    }
  }

  M.runAutojoin({
    describe,
    click,
    loadSettings,
    timers: { setTimeout: (fn, ms) => setTimeout(fn, ms), clearTimeout: (id) => clearTimeout(id) },
    finish,
  });
})();
