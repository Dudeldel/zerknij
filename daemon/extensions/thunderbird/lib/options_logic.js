// Logika strony opcji: adres daemona i token w `storage.local` (spec §8: token w opcjach).
// `storage` to wstrzykiwany `messenger.storage.local`.

import { SETTINGS_KEYS, normalizeSettings } from "./daemon_link.js";

/** Zapisane ustawienia z wartościami domyślnymi (pusty adres daje `ws://127.0.0.1:8765`). */
export async function loadOptions(storage) {
  return normalizeSettings(await storage.get([SETTINGS_KEYS.daemonUrl, SETTINGS_KEYS.token]));
}

/** Zapis ustawień po `trim()`; tło łączy się od nowa przez `storage.onChanged`. */
export async function saveOptions(storage, { daemonUrl, token }) {
  await storage.set({
    [SETTINGS_KEYS.daemonUrl]: String(daemonUrl ?? "").trim(),
    [SETTINGS_KEYS.token]: String(token ?? "").trim(),
  });
}
