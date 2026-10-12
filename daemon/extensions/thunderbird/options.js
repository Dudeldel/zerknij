// Options page: connects the form to `lib/options_logic.js`.
import { loadOptions, saveOptions } from "./lib/options_logic.js";

const storage = messenger.storage.local;
const urlInput = document.getElementById("daemon-url");
const tokenInput = document.getElementById("token");
const status = document.getElementById("status");

loadOptions(storage).then(({ daemonUrl, token }) => {
  urlInput.value = daemonUrl;
  tokenInput.value = token;
});

document.getElementById("save").addEventListener("click", async () => {
  status.textContent = "";
  await saveOptions(storage, { daemonUrl: urlInput.value, token: tokenInput.value });
  status.textContent = "Zapisano";
});
