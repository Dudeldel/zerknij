// Adresy: ta sama semantyka co `deskstation.hubs.watch` w Pythonie (wektory w
// tests/fixtures/chrome/url_vectors.json). Bez API przeglądarki.

export const MARKER = "#deskstation-autojoin";
export const BOUNDARY_CHARS = "/?#&";

const WATCH_PATTERN_RE = /^https:\/\/(\*\.)?[a-z0-9-]+(\.[a-z0-9-]+)+\/[^\s#]*$/;
const CONTROL_RE = /[\u0000-\u001f\u007f]/;

/** http(s) z niepustym hostem, bez znaków sterujących i bez niczego przed schematem. */
export function isWebUrl(url) {
  if (typeof url !== "string" || !/^https?:\/\//i.test(url) || CONTROL_RE.test(url)) return false;
  try {
    return new URL(url).hostname !== "";
  } catch {
    return false;
  }
}

/** `new URL(url).href` albo `null`, gdy adres jest niepoprawny. */
export function normalizeUrl(url) {
  try {
    return new URL(url).href;
  } catch {
    return null;
  }
}

/** `origin + pathname` (bez zapytania i fragmentu); `null` dla nie-adresu. */
export function defaultMatch(url) {
  try {
    const parsed = new URL(url);
    return parsed.origin + parsed.pathname;
  } catch {
    return null;
  }
}

function escapeRegExp(text) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function globToRegExp(pathPattern) {
  const parts = pathPattern.split("*").map(escapeRegExp);
  return new RegExp(`^${parts.join(".*")}$`, "s");
}

/** Czy adres pasuje do wzorca `watch` (host, ścieżka+zapytanie, glob `*`, port pomijany). */
export function patternMatches(url, pattern) {
  if (!WATCH_PATTERN_RE.test(pattern)) return false;
  const rest = pattern.slice("https://".length);
  const slash = rest.indexOf("/");
  const hostspec = rest.slice(0, slash);
  const pathPattern = rest.slice(slash);
  let parsed;
  try {
    parsed = new URL(url);
  } catch {
    return false;
  }
  if (parsed.protocol !== "https:" || parsed.hostname === "") return false;
  const host = parsed.hostname.toLowerCase();
  if (hostspec.startsWith("*.")) {
    const base = hostspec.slice(2);
    if (host !== base && !host.endsWith(`.${base}`)) return false;
  } else if (host !== hostspec) {
    return false;
  }
  const target = (parsed.pathname || "/") + parsed.search;
  return globToRegExp(pathPattern).test(target);
}

/** Czy któryś wzorzec którejś tablicy w `watch` pasuje (wartości niebędące tablicą pomijane). */
export function isWatched(url, watch) {
  if (watch === null || typeof watch !== "object") return false;
  for (const patterns of Object.values(watch)) {
    if (!Array.isArray(patterns)) continue;
    for (const pattern of patterns) {
      if (typeof pattern === "string" && patternMatches(url, pattern)) return true;
    }
  }
  return false;
}

/** Czy adres karty trafia w `match` otwieranej akcji (decyzja 1). */
export function tabMatches(tabUrl, match) {
  const t = normalizeUrl(tabUrl);
  const m = normalizeUrl(match);
  if (t === null || m === null) return false;
  if (t === m) return true;
  if (!t.startsWith(m)) return false;
  if (m.endsWith("/")) return true;
  return BOUNDARY_CHARS.includes(t[m.length]);
}

/** Adres z dopiskiem znacznika auto-dołączania, bez poprzedniego fragmentu; `null` dla nie-adresu. */
export function withMarker(url) {
  let parsed;
  try {
    parsed = new URL(url);
  } catch {
    return null;
  }
  parsed.hash = "";
  return parsed.href + MARKER;
}
