// When to send the full `mail_state` (spec §8.2): after events with a 500 ms batching delay
// counted from the first event, on demand (after `config` from the daemon) and every 5 min.
// At most one collection at a time; events during it trigger one further collection.

export const BATCH_DELAY_MS = 500;
export const RESYNC_INTERVAL_MS = 300000;

export class StateSync {
  #collect;
  #send;
  #isConnected;
  #timers;
  #onError;

  #batchTimer = null;
  #resyncTimer = null;
  #running = false;
  #rerun = false;
  #stopped = false;

  constructor({ collect, send, isConnected, timers = globalThis, onError = () => {} }) {
    this.#collect = collect;
    this.#send = send;
    this.#isConnected = isConnected;
    this.#timers = timers;
    this.#onError = onError;
  }

  /** Full resync every `RESYNC_INTERVAL_MS`. Idempotent. */
  start() {
    if (this.#stopped || this.#resyncTimer !== null) return;
    const tick = () => {
      this.#resyncTimer = this.#timers.setTimeout(tick, RESYNC_INTERVAL_MS);
      this.runNow();
    };
    this.#resyncTimer = this.#timers.setTimeout(tick, RESYNC_INTERVAL_MS);
  }

  /** Cancels the timers; afterwards `schedule()` and `runNow()` do nothing. */
  stop() {
    this.#stopped = true;
    this.#clearBatch();
    if (this.#resyncTimer !== null) {
      this.#timers.clearTimeout(this.#resyncTimer);
      this.#resyncTimer = null;
    }
  }

  /** Collection in `BATCH_DELAY_MS`; an already scheduled one is not postponed. */
  schedule() {
    if (this.#stopped) return;
    if (this.#running) {
      this.#rerun = true;
      return;
    }
    if (this.#batchTimer !== null) return;
    this.#batchTimer = this.#timers.setTimeout(() => {
      this.#batchTimer = null;
      this.#run();
    }, BATCH_DELAY_MS);
  }

  /** Collection right away (cancels a scheduled one). */
  runNow() {
    if (this.#stopped) return;
    if (this.#running) {
      this.#rerun = true;
      return;
    }
    this.#clearBatch();
    this.#run();
  }

  #clearBatch() {
    if (this.#batchTimer !== null) {
      this.#timers.clearTimeout(this.#batchTimer);
      this.#batchTimer = null;
    }
  }

  async #run() {
    if (this.#stopped || !this.#isConnected()) return;
    this.#running = true;
    try {
      const state = await this.#collect();
      if (!this.#stopped && this.#isConnected()) this.#send(state);
    } catch (error) {
      this.#onError(error);
    } finally {
      this.#running = false;
    }
    if (this.#rerun) {
      this.#rerun = false;
      this.schedule();
    }
  }
}
