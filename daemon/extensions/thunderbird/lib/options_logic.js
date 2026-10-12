// Options page logic: daemon address and token in `storage.local` (spec §8: token in the options).
// `storage` is the injected `messenger.storage.local`.

import { SETTINGS_KEYS, normalizeSettings } from "./daemon_link.js";

/** Saved settings with defaults applied (an empty address gives `ws://127.0.0.1:8765`). */
export async function loadOptions(storage) {
  return normalizeSettings(await storage.get([SETTINGS_KEYS.daemonUrl, SETTINGS_KEYS.token]));
}

/** Saves the settings after `trim()`; the background reconnects via `storage.onChanged`. */
export async function saveOptions(storage, { daemonUrl, token }) {
  await storage.set({
    [SETTINGS_KEYS.daemonUrl]: String(daemonUrl ?? "").trim(),
    [SETTINGS_KEYS.token]: String(token ?? "").trim(),
  });
}
