// Kiedy wysłać pełny `mail_state` (spec §8.2): po zdarzeniach z opóźnieniem zbiorczym 500 ms
// liczonym od pierwszego zdarzenia, na żądanie (po `config` od daemona) i co 5 min.
// Najwyżej jedno zbieranie naraz; zdarzenia w trakcie dają jedno kolejne zbieranie.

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

  /** Pełna resynchronizacja co `RESYNC_INTERVAL_MS`. Idempotentne. */
  start() {
    if (this.#stopped || this.#resyncTimer !== null) return;
    const tick = () => {
      this.#resyncTimer = this.#timers.setTimeout(tick, RESYNC_INTERVAL_MS);
      this.runNow();
    };
    this.#resyncTimer = this.#timers.setTimeout(tick, RESYNC_INTERVAL_MS);
  }

  /** Odwołuje timery; potem `schedule()` i `runNow()` nic nie robią. */
  stop() {
    this.#stopped = true;
    this.#clearBatch();
    if (this.#resyncTimer !== null) {
      this.#timers.clearTimeout(this.#resyncTimer);
      this.#resyncTimer = null;
    }
  }

  /** Zbieranie za `BATCH_DELAY_MS`; zaplanowanego nie przesuwa. */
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

  /** Zbieranie od razu (odwołuje zaplanowane). */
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
