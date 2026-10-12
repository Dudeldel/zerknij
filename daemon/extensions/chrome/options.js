// Options page: loads the token and address from storage.local, saves after validation
// by settingsFromForm. The token is in a password field; neither address nor token is logged.

import { settingsFromForm } from "./lib/options_logic.js";
import { SETTINGS_KEYS } from "./lib/daemon_link.js";

const tokenInput = document.getElementById("token");
const urlInput = document.getElementById("daemon-url");
const statusLine = document.getElementById("status");

async function load() {
  const stored = await chrome.storage.local.get([SETTINGS_KEYS.token, SETTINGS_KEYS.daemonUrl]);
  tokenInput.value = stored[SETTINGS_KEYS.token] ?? "";
  urlInput.value = stored[SETTINGS_KEYS.daemonUrl] ?? "";
}

async function save() {
  const outcome = settingsFromForm({ token: tokenInput.value, daemonUrl: urlInput.value });
  if (outcome.error) {
    statusLine.textContent = outcome.error;
    return;
  }
  if (outcome.set) await chrome.storage.local.set(outcome.set);
  if (outcome.remove && outcome.remove.length > 0) await chrome.storage.local.remove(outcome.remove);
  statusLine.textContent = "Zapisano";
}

document.getElementById("save").addEventListener("click", () => {
  void save();
});

void load();
