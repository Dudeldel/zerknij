// URLs: the same semantics as `zerknij.hubs.watch` in Python (vectors in
// tests/fixtures/chrome/url_vectors.json). No browser APIs.

export const MARKER = "#zerknij-autojoin";
export const BOUNDARY_CHARS = "/?#&";

const WATCH_PATTERN_RE = /^https:\/\/(\*\.)?[a-z0-9-]+(\.[a-z0-9-]+)+\/[^\s#]*$/;
const CONTROL_RE = /[\u0000-\u001f\u007f]/;

/** http(s) with a non-empty host, no control characters and nothing before the scheme. */
export function isWebUrl(url) {
  if (typeof url !== "string" || !/^https?:\/\//i.test(url) || CONTROL_RE.test(url)) return false;
  try {
    return new URL(url).hostname !== "";
  } catch {
    return false;
  }
}

/** `new URL(url).href`, or `null` when the URL is invalid. */
export function normalizeUrl(url) {
  try {
    return new URL(url).href;
  } catch {
    return null;
  }
}

/** `origin + pathname` (without query and fragment); `null` for a non-URL. */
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

/** Whether the URL matches a `watch` pattern (host, path+query, `*` glob, port ignored). */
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

/** Whether any pattern in any array in `watch` matches (non-array values are skipped). */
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

/** Whether the tab URL falls under the `match` of the action being opened (decision 1). */
export function tabMatches(tabUrl, match) {
  const t = normalizeUrl(tabUrl);
  const m = normalizeUrl(match);
  if (t === null || m === null) return false;
  if (t === m) return true;
  if (!t.startsWith(m)) return false;
  if (m.endsWith("/")) return true;
  return BOUNDARY_CHARS.includes(t[m.length]);
}

/** URL with the auto-join marker appended, without the previous fragment; `null` for a non-URL. */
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
