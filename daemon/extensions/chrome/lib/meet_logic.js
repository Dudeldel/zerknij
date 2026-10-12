// Meet auto-join logic (§8.1, task 8): recognizing the join button
// and the microphone and camera toggles, plus the `runAutojoin` state machine. A classic script
// (decision 9): content scripts do not support `import`, so the module sets
// `globalThis.ZerknijMeet` and `content/meet.js` loads after it. No DOM and no
// browser API: element descriptions, clicks, settings and timers come
// in parameters, so everything runs in `node --test` via `node:vm`.
//
// Safety (Review Focus 4): the join button is clicked only when
// both toggles are recognized and their state matches `browser.meet`. The result is only
// constants (`kind`, `reason`), never page content.
(() => {
  const MARKER = "#zerknij-autojoin";
  const AUTOJOIN_WAIT_MS = 20000;
  const POLL_MS = 250;
  const TOGGLE_CONFIRM_MS = 2000;
  // Longest wait for the `meet_settings` response; after that both devices are off.
  const SETTINGS_WAIT_MS = 2000;
  // Join button texts (decision 8). Exact match only: "Przełącz tutaj"
  // / "Switch here" would move the call from another device, so they are not on the list.
  const JOIN_TEXTS = Object.freeze([
    "Dołącz teraz",
    "Join now",
    "Poproś o dołączenie",
    "Ask to join",
    "Chcę dołączyć",
    "Dołącz", // Polish screen of a signed-in account in the K2 recording (decision 20)
  ]);
  const REASONS = Object.freeze({
    noPrejoin: "no_prejoin",
    noJoinButton: "no_join_button",
    toggleFailed: "toggle_failed",
  });
  const JOINED = "meet_joined";
  const FAILED = "meet_autojoin_failed";
  const MIC_RE = /mikrofon|microphone/i;
  const CAMERA_RE = /kamer|camera/i;
  // Label consistent with the state (decision 21): a disabled device has "Włącz …", an enabled one "Wyłącz …".
  const LABEL_ON = /^(włącz|turn on) /i;
  const LABEL_OFF = /^(wyłącz|turn off) /i;

  /** Whitespace (including non-breaking space) collapsed to a single space, trimmed at the ends. */
  function normalizeText(text) {
    return String(text ?? "").replace(/\s+/g, " ").trim();
  }

  /** Index of the first enabled button whose text or `aria-label` is in JOIN_TEXTS, otherwise -1. */
  function findJoinButton(elements) {
    return elements.findIndex(
      (element) =>
        !element.disabled &&
        (JOIN_TEXTS.includes(normalizeText(element.text)) ||
          JOIN_TEXTS.includes(normalizeText(element.ariaLabel))),
    );
  }

  /** Index of the first element with `data-is-muted` and a device label (without checking the state). */
  function toggleCandidate(elements, re, other) {
    return elements.findIndex((element) => {
      if (element.muted !== "true" && element.muted !== "false") return false;
      const label = normalizeText(element.ariaLabel);
      // A label matching both devices is ambiguous: it counts as neither.
      return re.test(label) && !other.test(label);
    });
  }

  function readToggle(elements, re, other) {
    const index = toggleCandidate(elements, re, other);
    if (index === -1) return null;
    const muted = elements[index].muted === "true";
    // State inconsistent with the label (e.g. no permission for the device): toggle not recognized.
    if (!(muted ? LABEL_ON : LABEL_OFF).test(normalizeText(elements[index].ariaLabel))) return null;
    return { index, muted };
  }

  function hasToggleCandidates(elements) {
    return toggleCandidate(elements, MIC_RE, CAMERA_RE) !== -1 || toggleCandidate(elements, CAMERA_RE, MIC_RE) !== -1;
  }

  /**
   * Toggles by `data-is-muted` and `aria-label`; `muted: true` is a disabled device.
   * An element whose state is inconsistent with its label yields `null` (decision 21).
   */
  function readToggles(elements) {
    return {
      mic: readToggle(elements, MIC_RE, CAMERA_RE),
      camera: readToggle(elements, CAMERA_RE, MIC_RE),
    };
  }

  /** Toggles to click so the state matches the settings (order: mic, camera). */
  function plannedClicks(toggles, settings) {
    const clicks = [];
    if (!toggles.mic.muted !== settings.microphone) clicks.push("mic");
    if (!toggles.camera.muted !== settings.camera) clicks.push("camera");
    return clicks;
  }

  function settingsOf(value) {
    return {
      microphone: value !== null && typeof value === "object" && value.microphone === true,
      camera: value !== null && typeof value === "object" && value.camera === true,
    };
  }

  function wanted(key, settings) {
    return key === "mic" ? settings.microphone : settings.camera;
  }

  /**
   * Auto-join state machine (requirement 6): waits for the join button, sets
   * the toggles according to the settings, checks them once more and only then clicks join.
   * `finish(kind, reason)` is called at most once.
   */
  async function runAutojoin({ describe, click, loadSettings, timers, finish }) {
    let finished = false;
    const end = (kind, reason) => {
      if (finished) return;
      finished = true;
      try {
        if (reason === undefined) finish(kind);
        else finish(kind, reason);
      } catch {
        // a failure to send the result does not change the flow
      }
    };
    const sleep = (ms) => new Promise((resolve) => timers.setTimeout(resolve, ms));

    let settled = false;
    let settings = settingsOf(null);
    try {
      Promise.resolve(loadSettings()).then(
        (value) => {
          settings = settingsOf(value);
          settled = true;
        },
        () => {
          settled = true;
        },
      );
    } catch {
      settled = true;
    }

    let phase = "wait";
    try {
      let elements = describe();
      let waited = 0;
      while (findJoinButton(elements) === -1) {
        if (waited >= AUTOJOIN_WAIT_MS) {
          end(FAILED, hasToggleCandidates(elements) ? REASONS.noJoinButton : REASONS.noPrejoin);
          return;
        }
        await sleep(POLL_MS);
        waited += POLL_MS;
        elements = describe();
      }

      phase = "toggles";
      for (let w = 0; !settled && w < SETTINGS_WAIT_MS; w += POLL_MS) await sleep(POLL_MS);
      const target = settings; // without a response: both off

      // Toggles are often recognized later than the join button (device
      // loading, M4 verification step 10): wait within the same AUTOJOIN_WAIT_MS limit,
      // without clicking, until the label matches the state (decision 21).
      let toggles = readToggles(describe());
      while (!toggles.mic || !toggles.camera) {
        if (waited >= AUTOJOIN_WAIT_MS) {
          end(FAILED, REASONS.toggleFailed);
          return;
        }
        await sleep(POLL_MS);
        waited += POLL_MS;
        toggles = readToggles(describe());
      }
      for (const key of plannedClicks(toggles, target)) {
        click(toggles[key].index);
        let confirmed = false;
        for (let w = 0; w < TOGGLE_CONFIRM_MS && !confirmed; w += POLL_MS) {
          await sleep(POLL_MS);
          const toggle = readToggles(describe())[key];
          confirmed = toggle !== null && !toggle.muted === wanted(key, target);
        }
        if (!confirmed) {
          end(FAILED, REASONS.toggleFailed);
          return;
        }
        toggles = readToggles(describe());
        if (!toggles.mic || !toggles.camera) {
          end(FAILED, REASONS.toggleFailed);
          return;
        }
      }

      // Final check on a fresh description: both toggles match the settings.
      elements = describe();
      toggles = readToggles(elements);
      if (!toggles.mic || !toggles.camera || plannedClicks(toggles, target).length > 0) {
        end(FAILED, REASONS.toggleFailed);
        return;
      }
      phase = "join";
      const index = findJoinButton(elements);
      if (index === -1) {
        end(FAILED, REASONS.noJoinButton);
        return;
      }
      click(index);
      end(JOINED);
    } catch {
      const reason =
        phase === "wait" ? REASONS.noPrejoin : phase === "join" ? REASONS.noJoinButton : REASONS.toggleFailed;
      end(FAILED, reason);
    }
  }

  globalThis.ZerknijMeet = Object.freeze({
    MARKER,
    AUTOJOIN_WAIT_MS,
    POLL_MS,
    TOGGLE_CONFIRM_MS,
    JOIN_TEXTS,
    REASONS,
    normalizeText,
    findJoinButton,
    readToggles,
    plannedClicks,
    runAutojoin,
  });
})();
