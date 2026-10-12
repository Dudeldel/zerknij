# Zerknij: daemon

Daemon w tle (Ubuntu 22.04, GNOME 42 na Waylandzie) zbierający dane i wykonujący akcje dla stacji biurkowej. Najpierw daemon ma działać bezbłędnie, prezentacja (web/desktop, potem Waveshare ESP32-S3-Touch-LCD-7) przyjdzie później.

- Spec: `docs/superpowers/specs/2026-09-29-deskstation-daemon-design.md` (etapy M1–M7 w §16)
- Plan M1: `docs/superpowers/plans/2026-09-29-m1-rdzen-i-blokada.md`
- Plany M2, M3, M6 (bez kodu, decyzje użytkownika w sekcjach „Decyzje użytkownika (2026-10-01)”): `docs/superpowers/plans/2026-10-01-m2-atlassian.md`, `2026-10-01-m3-google.md`, `2026-10-01-m6-claude.md`
- Plany fundamentu rozszerzeń, M4 i M5 (bez kodu, decyzje w sekcjach „Decyzje użytkownika (2026-10-02)”, wszystkie rekomendacje przyjęte): `docs/superpowers/plans/2026-10-02-fundament-rozszerzen.md`, `2026-10-02-m4-chrome.md`, `2026-10-02-m5-thunderbird.md`
- Plan M7 (bez kodu, decyzje w sekcji „Decyzje użytkownika (2026-10-05)”, wpisane też w spec §10.1 i §10.3): `docs/superpowers/plans/2026-10-05-m7-pulpit.md`
- Ekran (prezentacja): spec `docs/superpowers/specs/2026-10-06-display-web-design.md` (decyzje 1–11 z 2026-10-06: LVGL 9 w C przez Emscripten jako makieta ESP, karuzela z paskiem, styl jasny), plan `docs/superpowers/plans/2026-10-06-display-web.md` (bez kodu; nowe repo `~/Desktop/deskstationv2/display` plus zmiany w daemonie: `protocol/samples/`, `/ui/`, `deskstation ui`, `/api/v1/media/art`)
- Ekran na ESP32-S3 przez USB: spec `docs/superpowers/specs/2026-10-06-display-esp-design.md` (decyzje 1–5 z 2026-10-06: tylko kabel USB, transport szeregowy w daemonie, natywny port USB płytki, wgrywanie przy zatrzymanej usłudze, sprzęt w sesji na Latitude), plan `docs/superpowers/plans/2026-10-06-display-esp.md` (bez kodu; zadania D1–D5 w daemonie, E1–E6 w display; kontrakt łącza i „Uwagi wobec specu” w planie)
- Plan statystyk komputera (bez kodu, decyzje w sekcji „Decyzje użytkownika (2026-10-07)”): `docs/superpowers/plans/2026-10-07-staty-komputera.md`
- Discord na ekranie: spec `docs/superpowers/specs/2026-10-07-discord-design.md`, plan `docs/superpowers/plans/2026-10-07-discord.md` (bez nagrania K1, decyzja 2026-10-07)
- Maszyny (decyzja 2026-10-01: **obie docelowe**): **pc30** (Ubuntu 22.04.5, GNOME 42.9, Node 20 przez nvm, repo w `~/Desktop/zerknij/daemon` (od 2026-10-08, wcześniej `~/Desktop/deskstationv2/daemon`), tam usługa; spec §2 i §13) oraz **`jdud-Latitude-5420`** (Ubuntu 24.04, GNOME 46, systemd 255, Python 3.12, Node 22 przez nvm, repo w `~/Pulpit/deskstation-daemon`; tu agenci piszą kod i testy). Każda maszyna ma własny config, sekrety, `auth google` i `claude-hooks install`. Kroki użytkownika i nagrania na maszynie deweloperskiej (bez kopiowania plików); weryfikacja etapu najpierw tu, potem na pc30 po scaleniu do `main` (`git pull`). Na `jdud-Latitude-5420` usługa M1 zainstalowana 2026-10-01 z `~/Pulpit/deskstation-daemon` (pliki v1 przeniesione do `~/.config/deskstation-v1/`, config v2 z `config.example.yaml`, współrzędne pogody przykładowe: Warszawa). Lista M1 tam: kroki 1–5 i 8 ✔ (Super+L na GNOME 46: snapshot `locked` ok. 1 ms po `LockedHint`), kroki 6 (uśpienie) i 7 (wylogowanie) niewykonane. Obserwacja: `doctor` tuż po starcie usługi pokazuje ✘ „API daemona” (logind/gnome `unavailable` w `health` przy sesji `active`), po kilku s ✔.

## Stan prac

- **2026-10-08: jedno repo `zerknij`** (`~/Desktop/zerknij` na pc30, origin `Dudeldel/zerknij`, prywatne): daemon w `daemon/`, ekran w `display/` (domyślne `DS_PROTOCOL_DIR=../daemon/protocol` działa bez zmian). Historia od zera (decyzja użytkownika); dawne repo `Dudeldel/deskstation-daemon` i `Dudeldel/deskstation-display`, a hashe i gałęzie we wpisach niżej dotyczą tamtych repo. Commity wypychane na origin bez atrybucji Claude (bez `Co-Authored-By` i `Claude-Session`). Latitude dalej na dawnych repo (do przeniesienia). Niewypchnięty z Latitude etap Discorda (dawne repo: daemon do 5344660, display do 12c06a8) przeniesiony do `zerknij` ręcznie 2026-10-08; zamiast logo marek z dawnego `6d47da8` (`fit_brand_icons.py`, kody od U+ED60) logo Discorda dołożone do generatora z pc30 (`gen_brand_font.py`, `DS_ICON_DISCORD` U+10FF07), zrzuty przegenerowane z paskiem ekranów. Firmware ma teraz wersję z hashem nowego repo.

- M1 scalony do `main` 2026-10-01 (PR #1, fast-forward). Gałąź `feat/m1-rdzen` zostaje na życzenie użytkownika. Nowy etap: nowa gałąź od `main`.
- Plan M1 zrealizowano przez superpowers:subagent-driven-development, od zadania 19 w lżejszym trybie (sekcja „Tempo pracy”).
- **M1 ukończony 2026-10-01:** zadania 1–22 odhaczone, lista w `docs/verification.md` cała ✔, usługa działa pod systemd (pliki v1 w `~/.config/deskstation-v1/`). Końcowego przeglądu całej gałęzi nie robiono (każde zadanie miało własny przegląd).
- Pytania otwarte z przeglądów M1 rozstrzygnięte z użytkownikiem 2026-10-01. Zmiany w specu (§4.5, §7.1, §11), `docs/setup.md` i unicie (`RestartPreventExitStatus=2`). Bez zmian zostają: ponawianie szyny DBus dopiero po padnięciu drugiej, niepusty bufor WS przy blokadzie (bez zrywania), komunikat akcji po blokadzie, „Nieznany temat” dla wyłączonego tematu, `stale` po restarcie, ponawianie startu co 3 s przy kodzie 1, ✘ w `doctor` bez GNOME, pogoda po wybudzeniu (ratuje odświeżenie po odblokowaniu). Nie wracać do tych pytań.
- Zadania 2–20 mają w repo więcej testów, niż zakłada plan (poprawki po przeglądach). Liczby „Oczekiwane: N passed” w planie są już przesunięte o tę różnicę.
- Kod zadania 13 w repo odbiega od planu (poprawki z przeglądu, c6d081d): osobna pętla na źródło, limit 2 s na wywołanie DBus, sygnały tylko od właściciela nazwy, `after_loss` (utrata źródła nie zdejmuje zgłoszonej blokady). Publiczne API (`SessionSource`, `detection_status`, `mark_logging_out`, `fake_dbus`) zgodne z dalszymi zadaniami.
- Kod zadania 17 w repo odbiega od planu (poprawki z przeglądu): wiadomości WS budowane i rzutowane pod blokadą wysyłki (`ClientConnection.send(build)`), bez kompresji WS, wynik akcji po blokadzie to `locked` (HTTP 423), `close_all` zawsze redaguje, równolegle, limit 1 s, `AppRunner(shutdown_timeout=0.25)`. Budżet zatrzymania: `server.STOP_MAX_S` 1,5 s + `Supervisor.STOP_TIMEOUT_S` 3 s. Publiczne API bez zmian.
- Testy DBus: prywatny `dbus-daemon` z własną konfiguracją bez katalogów usług (`fake_dbus.BUS_CONFIG`). `--session` uruchamiał prawdziwe usługi pulpitu (gjs ScreenSaver, gvfsd). Nie wracać do `--session`.
- Do zadania 22: w `doctor` linia „API daemona” ma teraz postać `API daemona: http://127.0.0.1:8765, sesja: active, wykrywanie blokady: logind=ok, gnome=ok` (stan wykrywania w samej usłudze, z `health`).
- Na M2: `health` jest widoczny przy blokadzie i przekazuje `error.message` każdego źródła bez zmian. Każda nowa integracja buduje komunikaty błędów tylko ze stałych (usługa, kod HTTP, nazwa klasy wyjątku), z testem, że w `error.message` nie ma treści odpowiedzi.
- Kolejność etapów (decyzja 2026-10-01): najpierw fundament, potem M2, M3 i M6 równolegle w osobnych worktree, później M4, M5, M7.
- Fundament (gałąź `feat/fundament`, worktree `.worktrees/fundament`, 2026-10-01): `integrations/http_client.py` (`make_http_client`, klient na integrację przez `Daemon.new_http_client()`, w testach `http_factory`), `integrations/launcher.py` (`Launcher`, `LaunchError`: `systemd-run --user --scope`, okno 0,5 s na błąd startu, proces przeżywa daemona, zbierany przez pidfd), `integrations/chrome.py` (`UrlOpener`, `ChromeOpener` z walidacją URL-a: tylko http/https z hostem, bo flagi Chrome typu `--renderer-cmd-prefix` uruchamiają komendy), `Config.browser.chrome_command`, `sources/new_items.py` (`announce_new_items`), `tests/helpers/opener.py` (`RecordingOpener`), `make_daemon(…, **sections)`, autouse strażnik `HOME` w `tests/conftest.py`. `doctor.py` (`check_weather`) dalej tworzy własny `httpx.AsyncClient()` bez `User-Agent`: poprawić przy M2.

- 2026-10-02 (pc30): poprawka `Launcher` na `main` (035e189): Python 3.12 z uv na pc30 nie ma `os.pidfd_open`, zapasowo wywołanie systemowe 434 przez libc. `main` scalony do gałęzi M2, M3, M6.
- **M2 scalony do `main` 2026-10-02** (fast-forward): weryfikacja ręczna na pc30 kroki 1–11 i 13 ✔, krok 12 (`secrets.yaml` 644) niewykonany, użytkownik uznał za działający. Na Latitude weryfikacji M2 nie robiono. Usługa na pc30 z głównego checkoutu.
- **M3 scalony do `main` 2026-10-02** (fast-forward): wszystkie tematy Google na koncie `work`, projekt GCP z v1 `deskstationjdudek` jako Internal (decyzje 2026-10-02 w planie M3). Weryfikacja na pc30: kroki 1–10 i 12 ✔ (krok 5 bez wariantu przy blokadzie), krok 11 niewykonany (decyzja użytkownika). Na Latitude: ten sam plik klienta do `~/.config/deskstation/google/client-work.json` i `auth google --account work`. Decyzje z przeglądów: temat `chat` może przekroczyć 16 KB przy znakach wielobajtowych (zostaje), przestrzeń bez `lastActiveTime` pomijana (zostaje), `doctor` z logami od WARNING. `~/.config/deskstation-m3/` (katalog roboczy K2) można usunąć.
- **M6 scalony do `main` 2026-10-02** (fast-forward): `claude_usage` tylko `session_5h` i `weekly` (All models) oraz `stats` (decyzja 2026-10-02), ccusage wołany jako `ccusage claude daily` (ccusage 20 zmienił `daily`: wszystkie agenty, `period` zamiast `date`). Hooki zainstalowane w `~/.claude/settings.json` na pc30. Weryfikacja na pc30: kroki 1–5 i 7–12 ✔, krok 6 niewykonany (brak pytania o zgodę w trybie accept edits), `idle_prompt` nie sprawdzany ręcznie. Testy `doctor` z M2 uruchamiały prawdziwy ccusage (domyślne ścieżki pc30): poprawione przy scaleniu, nowe testy z configiem muszą podawać `claude.ccusage_command` z atrapą. Na Latitude: sekcja `claude` ze ścieżkami tej maszyny, `npm install -g ccusage`, `claude-hooks install`. Otwarte z Z5: `expiresAt: null` traktowany jak brak pola (zostaje).
- **Plany fundamentu rozszerzeń, M4 i M5 napisane 2026-10-02** (fundament ręcznie, M4 i M5 przez dwa osobne workflowy). Kolejność: fundament rozszerzeń (gałąź `feat/fundament-rozszerzen`; `ExtensionHub`, `/ext/{nazwa}`, `health.extensions`, `UrlOpener.open(url, match=…)`, JS `extensions/common/daemon_link.js` kopiowany do rozszerzeń), potem M4 i M5 równolegle, każdy we własnym worktree. M4 ma nagranie tytułów kart i ekranu Meet (K2) przed parserem licznika i auto-dołączaniem. Decyzje zmieniły spec §5.5, §7.6, §8.1, §9, §14 krok 5 i §16 (link Gmaila to wynik wyszukiwania z jednym mailem).
- **Fundament rozszerzeń scalony do `main` 2026-10-02** (PR #2, fast-forward, cc3669c), przez subagent-driven-development (zadania 1 i 3 równolegle w dwóch worktree). Odstępstwa od planu (z przeglądów): ramki tylko z aktywnego połączenia (`ext_stale_frame`), `request` przy zatrzymaniu od razu `unavailable`, `ExtCmdError.message: Any`, właściwość `ExtensionHub.closing`, `Daemon.stop` uruchamia `server.stop()` z `eager_start` (kolejność snapshot/4001 jak w M1), `self.extensions` na początku `Daemon.__init__`. Pełny zestaw: 1968 passed (1 skip: brak kopii `daemon_link.js`), 36 testów JS. Kontrola po scaleniu (`docs/verification.md`) na pc30 i Latitude do zrobienia przez użytkownika. Następne: M4 i M5 równolegle od `main`.
- **M4 scalony do `main` 2026-10-05** (fast-forward, d456809). Decyzje 17–25 w planie M4 (2026-10-05): WhatsApp bez nagrania, Messenger na `www.facebook.com/messages/` (messenger.com nie działa), licznik spada z opóźnieniem 5 s, odliczanie spadku wstrzymywane przy zamkniętej karcie, „Dołącz” w przyciskach Meet, przełączniki tylko z etykietą zgodną ze stanem. Weryfikacja na pc30: kroki 1, 2, 4, 7, 8, 10, 11, 13–15, 17 ✔; 3, 5, 6, 16 pominięte (decyzja użytkownika), 12 niewykonalny ręcznie, 9 znane ograniczenie. Poprawki z weryfikacji: szablony Chat `chat.google.com/app/chat/{id}` (stare `/room/`, `/dm/` przekierowywały), Meet czeka do 20 s na przełączniki. Rozszerzenie Chrome na pc30 załadowane z `.worktrees/m4-chrome/extensions/chrome` (K4 z planu: przeładować z głównego checkoutu). Na Latitude M4 niezweryfikowany. `main` scalony do `feat/m5-thunderbird` (e9631b3).
- **M5 scalony do `main` 2026-10-05** (fast-forward przez merge `main` do gałęzi, 59203cc). Konta w Thunderbirdzie na pc30: wFirma i prywatny Gmail (sprawdzanie co 1 min, `use_condstore`, `force_select_imap`), o2, B&I Consulting (`jakub.dudek@bniconsulting.pl`, Microsoft 365: IMAP `outlook.office365.com`, webmail `outlook.cloud.microsoft/mail/`) zamiast Outlook.com (decyzja użytkownika). Weryfikacja na pc30: kroki 1–8, 10, 11 ✔ (krok 4: 53 s, jedna próba), 9, 12–14 pominięte (decyzja użytkownika). XPI z `dist/`, autostart `~/.config/autostart/thunderbird.desktop`. Na Latitude M5 (K1–K3, weryfikacja) i M4 do zrobienia. Usługa na pc30 z głównego checkoutu. Zostaje M7.
- **M7 scalony do `main` 2026-10-05** (fast-forward, 6969758). Wykonanie subagent-driven (implementer + łączony przegląd na zadanie, głęboki dla Z4 i Z6; zadania 2–4 i 5–7 równolegle w worktree). Decyzje 1–8 w planie M7 i specu §10.1–§10.3:
  - karty terminala ze znacznikiem `DESKSTATION_TAB`, liczonym tylko z powłoki karty (rodzic `gnome-terminal-`); `<command>\nexec bash`; po otwarciu czekanie do 5 s na karty;
  - blokada przerywa makro;
  - `launch` przez `bash -lc 'exec "$@"'` (PATH jak w terminalu, Spotify ze snapa);
  - standup z częściowym wynikiem przy błędzie Jiry;
  - KeePass2 to proces `cli` (`skip_if_running: cli`).

  Ponad spec:
  - `git log --format` z `%S`, `--author=<email>`;
  - `git` we własnej grupie procesów;
  - `doctor` sprawdza programy makr z PATH usługi.

  Weryfikacja na pc30: kroki 1–15 ✔, 16 (uśpienie) pominięty. Config pc30:
  - `macros.startup` z grupą `Komunikacja` (istniejąca grupa użytkownika);
  - `standup.exclude_branches` bez `origin/main` i `origin/develop` (repo wfirma ich nie ma).

  Na Latitude M4, M5 i M7 niezweryfikowane (K4: K1, K2 na GNOME Terminal 3.52, config, `doctor`). Etapy M1–M7 w `main`. Usługa na pc30 z głównego checkoutu. Rozszerzenie Chrome na pc30 przeładowane z głównego checkoutu (`extensions/chrome`, token wpisany ponownie); worktree etapów M2–M6 usunięte 2026-10-05 (gałęzie zostają).
- **Ekran web scalony 2026-10-06** (fast-forward): daemon `main` e3ccb5b, display `main` 7d4366c (repo `~/Desktop/deskstationv2/display`, GitHub `Dudeldel/deskstation-display`, prywatne).
  - Wykonanie: subagent-driven w czterech falach, implementer i łączony przegląd na zadanie, głęboki przegląd dla Z4 (parser) i Z8 (połączenie).
  - K2a i K2b (zrzuty) zatwierdzone przez użytkownika. Kolory marek zostają, układ Startu z listą pod kartą, ucinane kolumny Pracy.
  - Decyzja 12 w specu: wiersze Meet na liście „Dziś” dołączają do spotkania.
  - Weryfikacja na pc30: wszystkie 15 kroków ✔ (`docs/verification.md`, sekcja „Ekran (web)”). Na Latitude niezweryfikowana.
  - W `config.yaml` pc30 jest `ui.dir` na `display/build-web`; kopia configu sprzed zmiany: `config.yaml.bak-2026-10-06-ekran`. Usługa działa z głównego checkoutu.
  - Następny etap według użytkownika: firmware ESP32-S3 (Waveshare 7"), bez specu. Najpierw decyzja, jak ESP łączy się z daemonem, który słucha tylko na 127.0.0.1 (spec ekranu, decyzja 10). Notatki o pamięci (model ok. 270 KB, dekodowanie okładek) są w `CLAUDE.md` repo display.
- **Ekran ESP przez USB scalony do `main` 2026-10-06** (fast-forward, oba repo; E6 na Latitude). Wykonanie subagent-driven, przerwane dwoma crashami maszyny (agenci wznowieni przez SendMessage).
  - Daemon: D1–D5 scalone w `feat/ekran-usb` (worktree `.worktrees/ekran-usb`), 3175 passed.
  - Display: E1–E5 scalone w `feat/esp` (91e2c7f), 16 ctest, firmware buduje się bez ostrzeżeń (obraz ok. 858 KB).
  - Zmiany kontraktu z przeglądów: plan, „Uwagi wobec specu” pkt 15. Lista rzeczy do sprawdzenia na sprzęcie: plan, zadanie E6, punkt 5.
  - Ważne z przeglądu E5: sterownik USB-Serial-JTAG gubi bajty bez przeciwciśnienia. Odbiór ustawia znacznik przepełnienia, a łącze zamyka się kodem 1011 i łączy od nowa. `g_usb_print = false` w `main_esp.c` jest jedyną ochroną łącza przed logami.
  - Instrukcja dla sesji na Latitude: repo display, `docs/sesja-latitude-e6.md` (gałąź `feat/esp`).
  - E6 na Latitude (2026-10-06):
    - K2: reguła udev; ESP-IDF w `~/esp/esp-idf` przełączone z v5.3 na v6.1 (decyzja użytkownika; firmware v1 w `~/Pulpit/desktopstation` wymaga powrotu do v5.3); display na `feat/esp`, daemon na `feat/ekran-usb` (usługa z tej gałęzi).
    - Pierwsze wgranie: płytka miała inny firmware (`303a:4001`), więc BOOT+RST, a po wgraniu ręczny RST (zostaje w bootloaderze). Dalej `idf.py flash` przy działającej aplikacji, bez przycisków.
    - Poprawka f89d7f0 (display): bez `CONFIG_LCD_RGB_RESTART_IN_VSYNC`. Z tą opcją sterownik w trybie bufora odbicia nie zeruje `bb_eof_count`, więc jeden zgubiony EOF trwale przesuwał obraz (przy przewijaniu listy, do odłączenia zasilania).
    - Weryfikacja (`docs/verification.md`, „Ekran USB (ESP)”): kroki 1–16 ✔, 17 pominięty. Znany problem: po RST 2–3 sesje kończą się `no_pong` dokładnie 7,0 s po połączeniu, bez błędów USB w jądrze; użytkownik wiąże to z ruszanym kablem, do sprawdzenia z lepszym kablem i logami z `UART`. Z listy z przeglądów bez logów płytki (brak kabla w `UART`): pamięć, licznik złych ramek po stronie płytki, adres dotyku.
    - Decyzja użytkownika: błąd `ds_board_init` bez `esp_restart()`.
  - Scalenie: daemon `main` 1600d13, display `main` 0d12ae1. Przed scaleniem dwie poprawki z testów na Latitude: limit testu COBS dla 2 MiB zer 1,0 s (Latitude ok. 0,77 s, pc30 ok. 0,5 s) i `ds_platform_host.c` bez `-Wformat-truncation` z GCC 13. Wyniki: 3175 passed, 16/16 ctest. Na płytce firmware f89d7f0 (kod firmware jak w `main`).
  - Gałęzie `stable` w obu repo (prośba użytkownika) wskazują `main`. Gałęzie etapu zostają.
  - Na pc30: `git pull` w obu repo, `uv sync`, `uv run deskstation install-service`, przebudowa `build-web`. Reguła udev i ESP-IDF v6.1 tylko, jeśli płytka ma być wpinana albo wgrywana na pc30. Worktree `usb-session`, `usb-doctor` (daemon) i `frames`, `link`, `firmware`, `art` (display) do usunięcia.
- **Latitude skonfigurowany 2026-10-06:** cały zakres M1–M7 i ekran web, usługa z `~/Pulpit/deskstation-daemon`, `doctor` bez ✘.
  - Po `git pull` usługa chodziła na kodzie M1 (start przed pullem) i bez zależności M2–M7. Po pullu: `uv sync` (albo dowolne `uv run`) i `systemctl --user restart deskstation`.
  - Integracje:
    - Jira z tokenem z zakresami (`jira.api_base` na bramkę `api.atlassian.com`) i Bitbucket;
    - Google `work` z tym samym plikiem klienta co pc30;
    - rozszerzenie Chrome z `extensions/chrome`;
    - ccusage w Node 22 z nvm, hooki Claude;
    - `pactl` z `pulseaudio-utils`, Spotify i Discord ze snapa.
  - Thunderbird ze snapa, profil w `~/snap/thunderbird/current/.config/thunderbird/`. Tylko wFirma i prywatny Gmail (o2 i B&I pominięte, decyzja użytkownika). Prefsy Gmaila (`check_time`, `use_idle`, `use_condstore`, `force_select_imap`) wpisane w `prefs.js` przy zamkniętym Thunderbirdzie.
  - Config jak na pc30: `macros.startup` z grupą `Komunikacja`, `standup.exclude_branches` bez `origin/main` i `origin/develop`. Kopia sprzed zmian: `config.yaml.bak-2026-10-06-latitude`.
  - Ekran: repo display w `~/Pulpit/deskstation-display`, emsdk 6.0.11 w `~/emsdk`, `ui.dir` na `build-web`. Domyślne `../daemon` tu nie istnieje, więc konfiguracja z `-DDS_PROTOCOL_DIR=/home/jdud/Pulpit/deskstation-daemon/protocol`.
  - Weryfikacja przez ekran (`deskstation ui`) zamiast listy z `docs/verification.md` (decyzja użytkownika): wszystko działa.
- **Etap „od ręki” scalony do `main` 2026-10-06** (fast-forward; daemon 9ea740a, display fcf674f), z listy uwag użytkownika po ekranie ESP:
  - daemon: `next_id` w `calendar` to pierwsze trwające albo przyszłe spotkanie; bez makra „PR z gałęzi” (akcja `branch.open_pr` zostaje); standup z etykietą „Podsumowanie wczoraj”; akcja `session.lock` (logind `Session.Lock`); nowy krok makra `browser.tabs` (karty bez grupy, `{url, title}` rozróżnia konta Gmail po e-mailu w tytule karty) i komenda rozszerzenia Chrome `open_tabs` (po aktualizacji przeładować rozszerzenie).
  - display: bez karty kosztu na ekranie Claude, ikona makr na pasku (prowadzi do ekranu Makra), ikona `lock` dla makra blokady. Data na pasku ma teraz ok. 191 px, dłuższe daty dostają wielokropek (do decyzji użytkownika: zostawić, mniejsze odstępy albo krótszy format).
  - Config Latitude: Startup jako `browser.tabs` z 7 kartami (Messenger, Gmail wFirma i prywatny, o2, WhatsApp, Outlook B&I, Tasks), bez Google Chat i bez grupy „Komunikacja” (decyzja 2026-10-06); makro `lock` „Zablokuj”. Thunderbird w autostarcie z `--headless` (synchronizuje się w tle, rozszerzenie łączy się z daemonem).
  - Na pc30: `git pull` w obu repo, `uv sync`, restart usługi, przebudowa `build-web` (i firmware, jeśli płytka tam), przeładowanie rozszerzenia Chrome, te same zmiany w `config.yaml` (Startup, makro `lock`) i `Exec=thunderbird --headless` w autostarcie.
  - Zostało z listy uwag (do planowania): staty komputera z wykresami, Discord jako kanał powiadomień, gradienty i nowocześniejszy wygląd, animowana ikonka Claude. Makro „Koniec na dziś” (zamknięcie wszystkich okien + Super+L) skreślone przez użytkownika 2026-10-06: na GNOME z Waylandem nie ma API do zamykania cudzych okien.
- **Macro board scalony do `main` 2026-10-06** (fast-forward, oba repo; spec `docs/superpowers/specs/2026-10-06-macro-board-design.md`, plan `docs/superpowers/plans/2026-10-06-macro-board.md`):
  - wykonanie subagent-driven: D1 i D2 w daemonie, E1 i E2 w display (D2 i E1 równolegle), przegląd na zadanie (głęboki dla E2), przegląd całości bez uwag w kodzie, poprawki dokumentacji;
  - rozstrzygnięcia: 53 ikony (21 + 32; „54” w pierwszej wersji specu to błąd liczenia), etykieta próbki bez nazwy firmy, jawne `favorites: []` = sam kafel „Wszystkie”, ekran pokazuje najwyżej 24 makra;
  - weryfikacja na Latitude: kroki 1–9 ✔ (`docs/verification.md`, „Macro board”); config Latitude: `macro_board.favorites: [startup, lock, standup]`, ikony Startup i Zablokuj, 4 makra-linki (`local`, `beta`, `jira-board`, `branches`); kopia: `config.yaml.bak-2026-10-06-macro-board`;
  - na pc30: `git pull` w obu repo, `uv sync`, `install-service`, przebudowa `build-web` (i firmware, jeśli płytka tam), config jak na Latitude.
- **Statystyki komputera scalone do `main` 2026-10-07** (fast-forward, oba repo; display `main` ef99c58):
  - wykonanie subagent-driven: D1, D2 w daemonie, E1, E2 w display; przegląd na zadanie (głęboki dla D2 i E2), przegląd całości bez uwag krytycznych ani ważnych;
  - daemon: `integrations/sysstats.py` (odczyt `/proc`, hwmon, `statvfs`), `sources/system.py` (temat `system` co 2 s, 60 punktów historii), tematy ulotne (`volatile`: bez zapisu w SQLite, bez odtwarzania, `health` nie budzi się na same dane), redakcja przy blokadzie, pozycja „statystyki komputera” w `doctor`;
  - display: ekran „Komputer” między Claude a Muzyką (zmiana użytkownika przy weryfikacji; w planie był po Makrach), wykresy z gradientem, oś sieci w kB/s (`lv_map` w int32);
  - weryfikacja na Latitude przez ekran: kroki 1–11 ✔ (`docs/verification.md`, „Komputer”), firmware 444dee6 na płytce;
  - odłożone drobne (do decyzji użytkownika, jeśli zechce): linia `swap` ucinana przy swapie ≥ 10 GiB, „1024 kB” tuż pod granicą jednostki, po uśpieniu historia bez przerwy, przycięta dolna linia podziału wykresu;
  - na pc30: `git pull` w obu repo, `uv sync`, `uv run deskstation install-service`, przebudowa `build-web` (i firmware, jeśli płytka tam), `doctor` z ✔ „statystyki komputera”.
- **Discord na ekranie scalony do `main` 2026-10-07** (fast-forward, oba repo; daemon 965608e, display 12c06a8; gałęzie `feat/discord` zostają, worktree usunięte, `stable` dalej na poprzednim etapie):
  - wykonanie subagent-driven: D1–D3 w daemonie, E1–E2 w display, przegląd na zadanie (głęboki dla D2 i E2), przegląd całości z poprawką (DM z nawiasem w nazwie, publikacja w `try`);
  - daemon: `sources/discord_logic.py` (rozbiór `summary`, `DiscordState`), `sources/discord.py` (monitor szyny sesji `BecomeMonitor` plus drugie połączenie do zapytań), temat ulotny `discord`, akcja `discord.open`, `doctor` „Discord”; Chat pomija wyciszone przestrzenie (`spaceNotificationSetting.muteSetting`, nowy zakres `chat.users.spacesettings`: na każdej maszynie ponowne `auth google --account work`);
  - display: kafel „Czaty” (Chat i Discord razem), licznik Chat na pasku liczy oba tematy;
  - z akceptacji zrzutów (K2, zadanie E3): logo marek z Simple Icons (Discord, Messenger, WhatsApp, Claude, Spotify); zamknięty Discord nie przykrywa błędu Chatu;
  - weryfikacja na Latitude: kroki 1, 2, 13 ✔, kroki 3–12 uznane przez użytkownika bez wykonania; firmware 8cb6a4f na płytce; config Latitude z sekcją `discord` (kopia `config.yaml.bak-2026-10-07-discord`); usługa z głównego checkoutu (`main`);
  - znany niestabilny test: `tests/usblink/test_frames.py::test_two_megabyte_frame_is_fast[zeros-1.0]` przechodzi osobno, w pełnym zestawie ok. 2 s (także na `main`);
  - na pc30: `git pull` w obu repo, `uv sync`, `install-service`, sekcja `discord` w configu, `auth google --account work`, przebudowa `build-web`.
- **pc30 zaktualizowany 2026-10-08** (daemon 5d3164e, display ef99c58): `uv sync`, `install-service`, przebudowa `build-web`, reguła udev, Thunderbird w autostarcie z `--headless`, `doctor` bez ✘. Worktree etapów ESP usunięte w obu repo (gałęzie zostają).
  - Config pc30 (kopia: `config.yaml.bak-2026-10-08-makra`): Start dnia jako `browser.tabs` z 7 kartami (`www.facebook.com/`, dwa Gmaile z `title`, o2, WhatsApp, Outlook, `tasks.google.com/tasks` wFirma), bez grupy „Komunikacja” i Google Chat; makro `lock` „Zablokuj”; makra-linki `jira-board` (tablica WF 114), `branches`, `beta`, `local`; `macro_board.favorites: [startup, lock, standup]`.
  - Błąd 2026-10-08: płytka (przeniesiona z Latitude) miała firmware `8cb6a4f`, nowszy niż `main`, z commita niewypchniętego z Latitude. Nadpisany wgraniem `ef99c58` z `main` bez pytania. Do przywrócenia: Discord już w `main` repo `zerknij` (przeniesiony 2026-10-08), zostało zbudować i wgrać firmware na pc30. **Przed wgraniem firmware zawsze porównać wersję z `doctor` z `main` i zapytać użytkownika, gdy nieznana.**
- Koszt workflowów planów (2026-10-02): szkic planu ok. 28 mln tokenów odczytu z cache (75 tur przy ok. 370 tys. kontekstu), cały workflow z 7 agentami ok. 65 mln. Wersja końcowa w trybie oszczędnym (`effort: medium`, czyta tylko plan i miejsca z uwag) ok. 120–150 tys. Przy następnych workflowach: mniej agentów rozpoznania, jeden przegląd, węższe czytanie.

## Tempo pracy (lżejszy tryb zatwierdzony przez użytkownika 2026-10-01)

Zadania 4–18 zajęły ok. 7 h czystej pracy (średnio ok. 28 min na zadanie; `session` na DBus 71 min, złożenie daemona 44 min, serwer WS 40 min). Czas zjadały: trzy etapy na zadanie (implementer, przegląd zgodności, przegląd jakości) plus ponowny przegląd po poprawkach, projektanci poprawek po 25–30 min, kod z planu z realnymi błędami w prawie każdym zadaniu, `/effort xhigh`. Dla blokady ekranu ten rygor był uzasadniony, a ta część jest już skończona.

Jak przyspieszyć:
- Lżejszy proces dla reszty M1 i dla M2–M7: jeden łączony przegląd na zadanie zamiast dwóch i ponownego; pięciokrotne przebiegi i sondy tylko tam, gdzie chodzi o prywatność albo czas.
- Plany na M2+ bez kodu w planie: wymagania i testy akceptacyjne, implementer pisze kod sam w TDD (bez schematu „wklej z planu, potem poprawiaj po przeglądzie”).
- Równoległe zadania: niezależne części (np. Jira i Bitbucket) w osobnych worktree.
- Niższy `/effort` dla zadań mechanicznych.

Szacunek (nie obietnica):
- Zadania 19–21 z M1: ok. 1 h, plus zadanie 22 z ok. 20 min czasu użytkownika przy komputerze.
- Każdy z etapów M2–M7: raczej kilka godzin pracy agentów niż tygodnie (nowe źródło to klient HTTP, parser i licznik dla bramki, wpięte w gotowy rdzeń). Do tego napisanie planu każdego etapu i kroki ręczne użytkownika (logowanie Google, instalacja rozszerzeń Chrome i Thunderbirda).

Decyzja: reszta M1 w lżejszym trybie (implementer, potem jeden łączony przegląd zgodności i jakości na zadanie; głęboki przegląd tylko dla CLI `run` i zatrzymania), `/effort high`. Potem użytkownik zdecyduje, które etapy M2–M7 w ogóle chce.

## Ustalenia z użytkownikiem

- Zakres to wyłącznie to, o co użytkownik poprosił lub co zaakceptował. Nie dopisuj do specyfikacji ani planu innych funkcji, nawet jako „poza zakresem”.
- v1 (`~/Desktop/desktopstation`) działała słabo. Nie jest wzorcem ani argumentem za decyzją, najwyżej źródłem wskazówek do sprawdzenia.
- Bitbucket przez REST API per repo, nie przez MCP Atlassian Rovo (koszt agenta).
- Blokada ekranu jest najważniejsza (w v1 nie działała): logind `LockedHint` jako źródło główne, `org.gnome.ScreenSaver.ActiveChanged` jako zapasowe.
- `~/.config/zerknij/` (do zmiany nazwy `~/.config/deskstation/`; druga maszyna może mieć jeszcze stary układ) zawiera sekrety v2 (`api_token`, od M2 `secrets.yaml`), a `~/.config/deskstation-v1/` kopię plików v1 z sekretami: nie odczytuj, nie nadpisuj, nie commituj.
- `sudo` wymaga hasła: polecenia uprzywilejowane użytkownik wykonuje sam.
- Na tej maszynie działa też minikube ze środowiskiem deweloperskim wfirma. Nie uruchamiaj testów obciążeniowych ani niczego pamięciożernego.
