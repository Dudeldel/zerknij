// Waiting for the daemon after a save that restarts it: `GET schema` every second until it
// answers with another `instance`, for at most 60 s. No DOM: time and the request are passed in.

export const RESTART_POLL_MS = 1000;
export const RESTART_TIMEOUT_MS = 60000;

// `fetchInstance()` gives the answering daemon's instance (or throws, or gives nothing, while it
// is down). Resolves "restarted" or "timeout".
export async function waitForRestart({
  instance,
  fetchInstance,
  sleep,
  now,
  interval = RESTART_POLL_MS,
  timeout = RESTART_TIMEOUT_MS,
}) {
  const start = now();
  for (;;) {
    await sleep(interval);
    let current = null;
    try {
      current = await fetchInstance();
    } catch {
      current = null;
    }
    if (typeof current === "string" && current !== "" && current !== instance) return "restarted";
    if (now() - start >= timeout) return "timeout";
  }
}
