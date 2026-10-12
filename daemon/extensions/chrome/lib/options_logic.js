// Options page logic: turns form fields into a set of changes for `storage.local`.
// No browser APIs (so it can be tested with node --test).

/**
 * Builds `{set, remove}` for `storage.local` from the `token` and `daemonUrl` fields,
 * or `{error}` with a message in Polish. Both fields are trimmed.
 */
export function settingsFromForm({ token, daemonUrl }) {
  const trimmedToken = (token ?? "").trim();
  const trimmedUrl = (daemonUrl ?? "").trim();
  if (trimmedToken === "") {
    return { error: "Token nie może być pusty" };
  }
  if (trimmedUrl === "") {
    return { set: { token: trimmedToken }, remove: ["daemon_url"] };
  }
  if (!/^wss?:\/\//.test(trimmedUrl)) {
    return { error: "Adres musi zaczynać się od ws:// albo wss://" };
  }
  return { set: { token: trimmedToken, daemon_url: trimmedUrl } };
}
