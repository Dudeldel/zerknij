// The panel's session value, the second half of its session next to the cookie.
//
// Browsers send the session cookie to every port on 127.0.0.1, so the settings API also wants
// `X-Zerknij-Session`, which never travels in a cookie. The login page hands it over in the URL
// fragment (`/settings/#s=<value>`); `adoptFragment` moves it into `sessionStorage` (per origin,
// so per port, and per tab) and drops it from the URL. `createApi` gives a `fetch` that adds the
// header to requests to the settings API of the panel's own origin, and to nothing else.
//
// Every browser object is passed in, so the module runs under `node --test`.

export const STORAGE_KEY = "zerknij.session";
export const SESSION_HEADER = "X-Zerknij-Session";
export const API_PREFIX = "/api/v1/settings/";
const FRAGMENT_PARAM = "s";
const VALUE = /^[A-Za-z0-9_-]{43}$/;

function read(storage) {
  try {
    const value = storage?.getItem(STORAGE_KEY);
    return typeof value === "string" && VALUE.test(value) ? value : null;
  } catch {
    return null; // storage blocked: the API answers 401 and the panel says to log in again
  }
}

// Moves `#s=<value>` from the URL into `storage`; true when the fragment carried a value.
export function adoptFragment({ location, history, storage }) {
  const hash = location.hash.startsWith("#") ? location.hash.slice(1) : location.hash;
  const params = new URLSearchParams(hash);
  if (!params.has(FRAGMENT_PARAM)) {
    return false;
  }
  const value = params.get(FRAGMENT_PARAM);
  history.replaceState(history.state, "", location.pathname + location.search);
  if (!VALUE.test(value) || !storage) {
    return false;
  }
  try {
    storage.setItem(STORAGE_KEY, value);
  } catch {
    return false;
  }
  return true;
}

// The stored session value, or null.
export function sessionValue(storage) {
  return read(storage);
}

// `api(path, init)`: `fetch` with the session header on the panel's own settings API requests.
export function createApi({ location, storage, fetch }) {
  return function api(path, init = {}) {
    const url = new URL(path, location.href);
    const headers = new Headers(init.headers);
    headers.delete(SESSION_HEADER);
    const value = read(storage);
    if (url.origin === location.origin && url.pathname.startsWith(API_PREFIX) && value !== null) {
      headers.set(SESSION_HEADER, value);
    }
    return fetch(url.href, { ...init, headers, credentials: "same-origin" });
  };
}

// On load: adopt the fragment, then the `api` helper.
export function startSession({ location, history, storage, fetch }) {
  adoptFragment({ location, history, storage });
  return createApi({ location, storage, fetch });
}

// `window.sessionStorage`, or null where reading it throws (blocked storage).
export function windowStorage(window) {
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}
