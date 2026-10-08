// Logika strony opcji: zamiana pól formularza na zestaw zmian w `storage.local`.
// Bez API przeglądarki (żeby testować w node --test).

/**
 * Z pól `token` i `daemonUrl` buduje `{set, remove}` dla `storage.local`
 * albo `{error}` z komunikatem po polsku. Oba pola są przycinane.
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
