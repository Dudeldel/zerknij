// Logika auto-dołączania w Meet (§8.1, zadanie 8): rozpoznanie przycisku dołączenia
// i przełączników mikrofonu i kamery oraz automat `runAutojoin`. Skrypt klasyczny
// (decyzja 9): content scripty nie obsługują `import`, więc moduł ustawia
// `globalThis.DeskstationMeet`, a `content/meet.js` ładuje się po nim. Bez DOM i bez
// API przeglądarki: opisy elementów, kliknięcia, ustawienia i timery przychodzą
// w parametrach, więc całość działa w `node --test` przez `node:vm`.
//
// Bezpieczeństwo (Review Focus 4): przycisk dołączenia jest klikany dopiero wtedy, gdy
// oba przełączniki są rozpoznane i ich stan zgadza się z `browser.meet`. Wynik to tylko
// stałe (`kind`, `reason`), nigdy treść strony.
(() => {
  const MARKER = "#deskstation-autojoin";
  const AUTOJOIN_WAIT_MS = 20000;
  const POLL_MS = 250;
  const TOGGLE_CONFIRM_MS = 2000;
  // Najdłuższe czekanie na odpowiedź `meet_settings`; potem oba urządzenia wyłączone.
  const SETTINGS_WAIT_MS = 2000;
  // Teksty przycisku dołączenia (decyzja 8). Tylko dokładne dopasowanie: „Przełącz tutaj”
  // / „Switch here” przeniosłoby rozmowę z innego urządzenia, więc nie ma ich na liście.
  const JOIN_TEXTS = Object.freeze([
    "Dołącz teraz",
    "Join now",
    "Poproś o dołączenie",
    "Ask to join",
    "Chcę dołączyć",
    "Dołącz", // polski ekran zalogowanego konta w nagraniu z K2 (decyzja 20)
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
  // Etykieta zgodna ze stanem (decyzja 21): wyłączone urządzenie ma „Włącz …”, włączone „Wyłącz …”.
  const LABEL_ON = /^(włącz|turn on) /i;
  const LABEL_OFF = /^(wyłącz|turn off) /i;

  /** Białe znaki (także twarda spacja) ściśnięte do jednej spacji, obcięte na końcach. */
  function normalizeText(text) {
    return String(text ?? "").replace(/\s+/g, " ").trim();
  }

  /** Indeks pierwszego włączonego przycisku z tekstem albo `aria-label` z JOIN_TEXTS, inaczej -1. */
  function findJoinButton(elements) {
    return elements.findIndex(
      (element) =>
        !element.disabled &&
        (JOIN_TEXTS.includes(normalizeText(element.text)) ||
          JOIN_TEXTS.includes(normalizeText(element.ariaLabel))),
    );
  }

  /** Indeks pierwszego elementu z `data-is-muted` i etykietą urządzenia (bez sprawdzania stanu). */
  function toggleCandidate(elements, re, other) {
    return elements.findIndex((element) => {
      if (element.muted !== "true" && element.muted !== "false") return false;
      const label = normalizeText(element.ariaLabel);
      // Etykieta pasująca do obu urządzeń jest niejednoznaczna: nie jest żadnym z nich.
      return re.test(label) && !other.test(label);
    });
  }

  function readToggle(elements, re, other) {
    const index = toggleCandidate(elements, re, other);
    if (index === -1) return null;
    const muted = elements[index].muted === "true";
    // Stan niezgodny z etykietą (np. brak zgody na urządzenie): przełącznik nierozpoznany.
    if (!(muted ? LABEL_ON : LABEL_OFF).test(normalizeText(elements[index].ariaLabel))) return null;
    return { index, muted };
  }

  function hasToggleCandidates(elements) {
    return toggleCandidate(elements, MIC_RE, CAMERA_RE) !== -1 || toggleCandidate(elements, CAMERA_RE, MIC_RE) !== -1;
  }

  /**
   * Przełączniki po `data-is-muted` i `aria-label`; `muted: true` to wyłączone urządzenie.
   * Element ze stanem niezgodnym z etykietą daje `null` (decyzja 21).
   */
  function readToggles(elements) {
    return {
      mic: readToggle(elements, MIC_RE, CAMERA_RE),
      camera: readToggle(elements, CAMERA_RE, MIC_RE),
    };
  }

  /** Przełączniki do kliknięcia, żeby stan zgadzał się z ustawieniami (kolejność mic, camera). */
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
   * Automat auto-dołączania (wymaganie 6): czeka na przycisk dołączenia, ustawia
   * przełączniki według ustawień, sprawdza je jeszcze raz i dopiero wtedy klika dołączenie.
   * `finish(kind, reason)` jest wołane najwyżej raz.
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
        // błąd wysyłki wyniku nie zmienia przebiegu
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
      const target = settings; // bez odpowiedzi: oba wyłączone

      // Przełączniki rozpoznawane są często później niż przycisk dołączenia (ładowanie
      // urządzeń, weryfikacja M4 krok 10): czekanie w tym samym limicie AUTOJOIN_WAIT_MS,
      // bez klikania, dopóki etykieta nie zgadza się ze stanem (decyzja 21).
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

      // Ostatnie sprawdzenie na świeżym opisie: oba przełączniki zgodne z ustawieniami.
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

  globalThis.DeskstationMeet = Object.freeze({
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
