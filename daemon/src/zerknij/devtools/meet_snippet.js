// Zerknij: recording of the screen before joining Google Meet (plan M4, step K2).
//
// Paste the whole thing into the DevTools console on the screen before joining and press
// Enter. The script sends nothing: for 60 s it records the buttons and changes of their state,
// and leaves the result (a JSON string) in the variable window.zerknijMeet. Copy it with the
// console command copy with the argument zerknijMeet (the Console Utilities API works only
// when typed by hand, not from a timer).
(() => {
  const DURATION_MS = 60000;
  const MAX_TEXT = 200;
  const MAX_CHILDREN = 5;
  const SELECTOR = 'button, [role="button"], [data-is-muted]';
  const WATCHED_ATTRS = ["data-is-muted", "aria-label", "aria-pressed", "disabled", "aria-disabled"];
  const started = performance.now();

  const squeeze = (value) => String(value ?? "").replace(/\s+/g, " ").trim().slice(0, MAX_TEXT);
  const known = new Map(); // element → index from the first description

  const describe = (element, i) => ({
    i,
    tag: element.tagName.toLowerCase(),
    role: element.getAttribute("role"),
    text: squeeze(element.innerText),
    text_content: squeeze(element.textContent),
    child_texts: Array.from(element.children)
      .slice(0, MAX_CHILDREN)
      .map((child) => squeeze(child.innerText ?? child.textContent)),
    aria_label: element.getAttribute("aria-label"),
    muted: element.getAttribute("data-is-muted"),
    jsname: element.getAttribute("jsname"),
    disabled: element.hasAttribute("disabled") || element.getAttribute("aria-disabled") === "true",
    attrs: element.getAttributeNames(),
  });

  // querySelectorAll with a selector list gives elements without repeats, in document order.
  const snapshot = () =>
    Array.from(document.querySelectorAll(SELECTOR)).map((element) => {
      if (!known.has(element)) known.set(element, known.size);
      return describe(element, known.get(element));
    });

  const result = {
    kind: "meet_snapshot",
    href: location.href,
    title: document.title,
    elements: snapshot(),
    elements_end: [],
    changes: [],
  };
  const initial = new Set(known.keys());

  const observer = new MutationObserver((records) => {
    for (const record of records) {
      if (!initial.has(record.target)) continue;
      result.changes.push({
        t_ms: Math.round(performance.now() - started),
        i: known.get(record.target),
        attr: record.attributeName,
        old: record.oldValue,
        new: record.target.getAttribute(record.attributeName),
      });
    }
  });
  observer.observe(document, {
    subtree: true,
    attributes: true,
    attributeOldValue: true,
    attributeFilter: WATCHED_ATTRS,
  });
  console.log("Zerknij: nagrywanie przez 60 s, przełącz mikrofon i kamerę dwa razy");

  setTimeout(() => {
    observer.disconnect();
    result.elements_end = snapshot();
    window.zerknijMeet = JSON.stringify(result);
    // Concatenated so that the file has no call of the copy function (the script never calls it).
    console.log("Zerknij: gotowe, wpisz copy" + "(zerknijMeet)");
  }, DURATION_MS);
})();
