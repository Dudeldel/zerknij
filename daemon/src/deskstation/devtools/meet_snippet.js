// Deskstation: nagranie ekranu przed dołączeniem do Google Meet (plan M4, krok K2).
//
// Wklej całość w konsoli DevTools na ekranie przed dołączeniem i naciśnij Enter. Skrypt
// niczego nie wysyła: przez 60 s zapisuje przyciski i zmiany ich stanu, a wynik (napis JSON)
// zostawia w zmiennej window.deskstationMeet. Skopiuj go poleceniem konsoli copy z argumentem
// deskstationMeet (Console Utilities API działa tylko wpisane ręcznie, nie z timera).
(() => {
  const DURATION_MS = 60000;
  const MAX_TEXT = 200;
  const MAX_CHILDREN = 5;
  const SELECTOR = 'button, [role="button"], [data-is-muted]';
  const WATCHED_ATTRS = ["data-is-muted", "aria-label", "aria-pressed", "disabled", "aria-disabled"];
  const started = performance.now();

  const squeeze = (value) => String(value ?? "").replace(/\s+/g, " ").trim().slice(0, MAX_TEXT);
  const known = new Map(); // element → indeks z pierwszego opisu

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

  // querySelectorAll z listą selektorów daje elementy bez powtórzeń, w kolejności dokumentu.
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
  console.log("Deskstation: nagrywanie przez 60 s, przełącz mikrofon i kamerę dwa razy");

  setTimeout(() => {
    observer.disconnect();
    result.elements_end = snapshot();
    window.deskstationMeet = JSON.stringify(result);
    // Napis sklejony, żeby w pliku nie było wywołania funkcji copy (skrypt jej nie woła).
    console.log("Deskstation: gotowe, wpisz copy" + "(deskstationMeet)");
  }, DURATION_MS);
})();
