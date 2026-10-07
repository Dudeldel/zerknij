# Weryfikacja ręczna

Lista kontrolna wykonywana na koniec każdego etapu na docelowej maszynie (spec §15). W kolumnie „Wynik” wpisz datę i ✔ albo opis problemu.

## M1: rdzeń + blokada

Przygotowanie: usługa zainstalowana (`uv run deskstation install-service`), w osobnym terminalu działa `uv run deskstation watch session`.

| # | Krok | Oczekiwane | Wynik (pc30) | Wynik (jdud-Latitude-5420) |
|---|---|---|---|---|
| 1 | `uv run deskstation doctor` | wszystkie pozycje z ✔ | 2026-10-01 ✔ (logind=ok, gnome=ok w usłudze) | 2026-10-01 ✔ (pierwszy `doctor` tuż po `install-service`: ✘ „API daemona” z logind=unavailable, gnome=unavailable przy sesji `active`, bo `health` sprzed pierwszego odczytu; po kilku s ✔ logind=ok, gnome=ok) |
| 2 | `uv run deskstation state` | `session.data.state = "active"`; `clock` z bieżącą minutą i dniem tygodnia po polsku; `weather` z temperaturą; `health.session_detection = {"logind": "ok", "gnome": "ok"}` | 2026-10-01 ✔ (czwartek, 20,1 °C, `{logind: ok, gnome: ok}`) | 2026-10-01 ✔ (czwartek 18:15, 18,3 °C pochmurno, `{logind: ok, gnome: ok}`) |
| 3 | Super+L | w `watch` snapshot z `"state": "locked"` w ≤ 1 s od naciśnięcia | 2026-10-01 ✔ (sygnał `LockedHint` → snapshot `locked`: 1 ms) | 2026-10-01 ✔ (GNOME 46: `LockedHint` 18:16:23.858 → snapshot `locked` 23.859, ok. 1 ms; `ActiveChanged(true)` 0,77 s po `LockedHint`) |
| 4 | `sleep 15; uv run deskstation action source.refresh '{"topic": "weather"}' > /tmp/ds-locked.json`, w ciągu 15 s Super+L, po 20 s odblokuj, potem `cat /tmp/ds-locked.json` | `"code": "locked"` | 2026-10-01 ✔ (`"code": "locked"`, kod wyjścia 1; akcja wywołana po wykryciu blokady zamiast `sleep 15`) | 2026-10-01 ✔ (`"code": "locked"`, kod wyjścia 1; akcja wywołana po wykryciu blokady zamiast `sleep 15`) |
| 5 | Po odblokowaniu z kroku 4 | w `watch` snapshot z `"state": "active"`; w `journalctl --user -u deskstation` nowe odczyty zaraz po odblokowaniu | 2026-10-01 ✔ (`active`, pogoda odświeżona 0,14 s po odblokowaniu) | 2026-10-01 ✔ (`active` 3 ms po `LockedHint: false`, pogoda odświeżona 0,20 s po odblokowaniu) |
| 6 | `systemctl suspend`, wybudzenie, odblokowanie | kolejno `suspending`, `locked`, `active` | 2026-10-01 ✔ (`suspending` → `locked` → `active`; odświeżenie pogody tuż po wybudzeniu: `ConnectError`, sieć jeszcze nie wstała, uratowało je odświeżenie po odblokowaniu) | nie wykonano na tej maszynie (wymaga obecności przy laptopie; ścieżka logind ta sama co na pc30) |
| 7 | Wylogowanie i ponowne zalogowanie | `watch` pokazuje `logging_out`, potem `# rozłączono, kod 4001`; po zalogowaniu `systemctl --user is-active deskstation` daje `active` | 2026-10-01 ✔ (wylogowanie 16:00:54: `logging_out` i stop w 13 ms; po zalogowaniu 16:01:03 `active` bez ręcznego startu. 4001 w `watch` potwierdzone przy restarcie w kroku 8, ta sama ścieżka SIGTERM) | nie wykonano na tej maszynie (wylogowanie kończy sesję; ścieżka SIGTERM potwierdzona w kroku 8: `logging_out` i kod 4001) |
| 8 | `systemctl --user restart deskstation` i od razu `uv run deskstation state weather` | `stale` z komunikatem „Dane z poprzedniego uruchomienia”, po chwili `ok` | 2026-10-01 ✔ (`stale` „Dane z poprzedniego uruchomienia” po 0,15 s, `ok` po 0,31 s; przy restarcie `watch` dostał `logging_out` i kod 4001) | 2026-10-01 ✔ (`stale` „Dane z poprzedniego uruchomienia” po 0,42 s, `ok` po 0,62 s; `watch` dostał `logging_out` i kod 4001) |

## M2: Atlassian

Przygotowanie (kroki użytkownika U1–U4 z planu M2, opisane w `docs/setup.md`, sekcja „Atlassian (M2)”): tokeny Atlassian, `~/.config/deskstation/secrets.yaml` (0600), sekcje `jira`, `bitbucket`, `dev_repo` i `branch` w `config.yaml`, potem `systemctl --user restart deskstation` i w osobnym terminalu `uv run deskstation watch jira bitbucket`. Najpierw maszyna deweloperska (usługa z worktree M2), po scaleniu do `main` pc30.

| # | Krok | Oczekiwane | Wynik (deweloperska) | Wynik (pc30) |
|---|---|---|---|---|
| 1 | `uv run deskstation doctor` | wszystkie pozycje ✔, w tym `sekrety`, `Jira: statusy`, `Jira`, `dev_repo`, `Bitbucket` | | ✔ 2026-10-02: wszystkie pozycje ✔ (Jira przez api.atlassian.com, token z zakresami) |
| 2 | `uv run deskstation doctor --discover-repos` | pozycja `Bitbucket: repo z review (30 dni)`; repo spoza configu dopisane do `bitbucket.repos` albo świadomie pominięte (zanotuj które) | | ✔ 2026-10-02: repo z review tylko `wfirma`, wszystkie w `bitbucket.repos` |
| 3 | `uv run deskstation state jira` i w Jirze wyszukiwanie `assignee = currentUser() AND status IN ("Draft", "To Dev", "In Dev") ORDER BY updated DESC` | te same klucze w tej samej kolejności (pierwsze 20), te same statusy; `counts` zgodne z liczbą wyników w Jirze | | ✔ 2026-10-02: 20 kluczy w tej samej kolejności i z tymi samymi statusami co wyszukiwanie w Jirze; `counts` 29/3/0 = 32 wyniki |
| 4 | `uv run deskstation state bitbucket` i w Bitbuckecie „Pull requests → Reviewing” | te same PR-y dla repo z `bitbucket.repos`; `my_state` zgodny z tym, czy PR jest przez Ciebie zatwierdzony albo ma „Request changes” | | ✔ 2026-10-02: te same 2 PR-y, `my_state: approved` zgodny |
| 5 | W `config.yaml` tymczasowo `statuses: ["Draft", "ToDev", "In Dev"]`, `systemctl --user restart deskstation`, `uv run deskstation state jira`, `uv run deskstation doctor`; potem przywróć nazwę i zrestartuj | `error.kind = "config"`, komunikat z `"ToDev" (najbliższe: "To Dev")`; w `doctor` ✘ `Jira: statusy` z tym samym komunikatem; po przywróceniu `ok` | | ✔ 2026-10-02: `stale`, `error.kind = "config"`, `"ToDev" (najbliższe: "To Dev", "To Do")`; ✘ `Jira: statusy` w `doctor`; po przywróceniu `ok` |
| 6 | `uv run deskstation action jira.open '{"key": "<klucz z kroku 3>"}'` | Chrome otwiera ten ticket | | ✔ 2026-10-02 |
| 7 | `uv run deskstation action bitbucket.open '{"id": "<id z kroku 4>"}'` | Chrome otwiera ten PR | | ✔ 2026-10-02 |
| 8 | W `dev_repo` na gałęzi z kluczem ticketu: `uv run deskstation action branch.open_ticket` i `uv run deskstation action branch.open_pr` | otwiera się ticket z gałęzi; PR tej gałęzi albo strona „nowy PR” z wybraną gałęzią | | ✔ 2026-10-02: `dev_repo` tymczasowo na worktree z gałęzią ticketu (gałąź zajęta przez worktree); otwarty ticket i istniejący PR gałęzi |
| 9 | Na testowym tickecie: `uv run deskstation action jira.transitions '{"key": "<klucz>"}'`, potem `uv run deskstation action jira.transition '{"key": "<klucz>", "transition_id": "<id>"}'`; na koniec cofnij przejście w Jirze | nowy status widoczny w Jirze (kryterium M2); zanotuj, po ilu sekundach `watch` pokazał nowy status w temacie `jira` (do 60 s jest w normie) | | ✔ 2026-10-02: nowy status w Jirze, w temacie `jira` po 3,3 s |
| 10 | `sleep 15; uv run deskstation action jira.open '{"key": "<klucz>"}' > /tmp/ds-m2-locked.json`, w ciągu 15 s Super+L, po 20 s odblokuj, potem `cat /tmp/ds-m2-locked.json` | w `watch` `jira` i `bitbucket` jako `redacted` z `{"count": N}` (N = liczba ticketów i PR-ów); akcja z `"code": "locked"`; nic się nie otworzyło | | ✔ 2026-10-02: akcja `locked`, nic się nie otworzyło; `jira` `{"count": 32}` (wszystkie pasujące tickety, nie 20 z tematu), `bitbucket` `{"count": 2}`; w wiadomości brak `summary`, `title`, `url` i kluczy ticketów |
| 11 | `read -rs T` (wklej pierwsze 12 znaków tokenu Jiry, Enter), `journalctl --user -u deskstation --since today \| grep -cF "$T"`; to samo dla tokenu Bitbucketa; `unset T` | `0` dla obu | | ✔ 2026-10-02: `0` dla obu |
| 12 | `chmod 644 ~/.config/deskstation/secrets.yaml && systemctl --user restart deskstation; sleep 2; systemctl --user status deskstation`, potem `chmod 600 ~/.config/deskstation/secrets.yaml && systemctl --user restart deskstation` | przy 644 usługa `failed`, w logu `ma uprawnienia 644; wymagane 600`; po 600 `active` | | nie wykonano (użytkownik uznał za działający) |
| 13 | (gdy się zdarzy w trakcie weryfikacji) nowy ticket przypisany do Ciebie albo dodanie Cię jako recenzenta | w `watch` zdarzenie `new_item` z `topic: jira` albo `bitbucket` w ciągu jednego interwału (60 s / 120 s) | | ✔ 2026-10-02: ticket przypisany w trakcie, `new_item` z `topic: jira` po ok. 35 s |

## M3: Google

Na obu maszynach, na każdej po przełączeniu usługi na M3: najpierw na maszynie deweloperskiej, potem na pc30 po scaleniu M3 do `main`. Wszystkie tematy Google na koncie `work`. Przygotowanie: w osobnym terminalu `uv run deskstation watch chat calendar tasks`.

| # | Krok | Oczekiwane | Wynik (deweloperska) | Wynik (pc30) |
|---|---|---|---|---|
| 1 | `uv run deskstation doctor` | ✔ dla `google (work)`, `kalendarz`, `chat`, `tasks` | | ✔ 2026-10-02: `google (work)`, `kalendarz`, `chat` (173 przestrzenie), `tasks` (1 lista) ✔ |
| 2 | `uv run deskstation state chat` i Google Chat w przeglądarce | `unread_total` i liczby przy rozmowach zgodne z Chatem; nadawcy z nazwami (albo `Nieznany` tam, gdzie nagranie z zadania 3 pokazało puste pola) | | ✔ 2026-10-02: `unread_total` 8, dwa pokoje po 4, zgodne z Chatem; nadawcy z nazwami |
| 3 | Ktoś wysyła wiadomość na DM | w `watch` w ≤ 60 s zdarzenie `new_item` z `topic: chat` i rozmowa w `spaces`; po przeczytaniu w Chacie znika w ≤ 60 s | | ✔ 2026-10-02: wiadomości w pokoju dały `new_item` z `topic: chat`; po przeczytaniu pokój zniknął przy następnym odczycie. DM przeczytany przed upływem 60 s nie pojawił się (zgodne z interwałem odczytu) |
| 4 | `uv run deskstation state calendar` i Google Calendar | spotkania z Meet z najbliższych 24 h; odrzucone i całodniowe nieobecne; `ongoing` przy trwającym | | ✔ 2026-10-02: testowe spotkanie z Meet widoczne (`accepted`, `meet_url`), poza nim brak spotkań z Meet w 24 h |
| 5 | Testowe spotkanie z Meet za ok. 7 min, potem `uv run deskstation action source.refresh '{"topic": "calendar"}'` | `meeting.soon` z `starts_in_s ≈ 300` w T−5 min i `≈ 60` w T−1 min, każde raz; przy Super+L zdarzenie ma samo `starts_in_s` | | ✔ 2026-10-02: `starts_in_s` 300 o T−5 i 60 o T−1, każde raz. Wariant przy Super+L niesprawdzony (blokada kilka s po T−1) |
| 6 | `uv run deskstation state tasks` i tasks.google.com | te same zadania, terminy rosnąco, bez terminu na końcu | | ✔ 2026-10-02: 4 zadania, terminy rosnąco, bez terminu na końcu |
| 7 | `uv run deskstation action tasks.complete '{"id": "<id ze state>"}'` | `{}`; zadanie od razu znika z `state tasks`; w tasks.google.com odhaczone | | ✔ 2026-10-02 |
| 8 | `uv run deskstation action tasks.uncomplete '{"id": "<to samo id>"}'` | `{}`; zadanie wraca w `state tasks` i w tasks.google.com | | ✔ 2026-10-02 |
| 9 | `uv run deskstation action chat.open '{"id": "<id przestrzeni ze state chat>"}'` | Chrome otwiera tę rozmowę | | ✔ 2026-10-02 |
| 10 | Super+L | snapshot: `chat`, `calendar`, `tasks` mają `redacted` z `{count: N}`; `tasks.complete` daje `locked` | | ✔ 2026-10-02: `chat` `{count: 0}`, `calendar` `{count: 1}`, `tasks` `{count: 4}`, w wiadomości brak tytułów, nazw i treści; `tasks.complete` daje `locked` |
| 11 | https://myaccount.google.com/permissions (konto służbowe) → usuń dostęp „Deskstation”, potem `source.refresh` dla `tasks` | `tasks` `stale` z `error.kind: auth` i komunikatem `… uruchom deskstation auth google --account work` (`calendar` i `chat` tak samo przy następnym odczycie); po `uv run deskstation auth google --account work` i `source.refresh` znowu `ok`, bez restartu daemona | | nie wykonano (decyzja użytkownika) |
| 12 | `systemctl suspend`, wybudzenie, odblokowanie | `calendar`, `chat`, `tasks` odświeżone po odblokowaniu (`ok`) | | ✔ 2026-10-02: po wybudzeniu `ConnectError` (DNS jeszcze nie działał), po odblokowaniu wszystkie trzy `ok` w ok. 1 s |

Rozbieżność w kroku 2 (np. Chat liczy inaczej wiadomości w wątkach) wpisz do „Wyniku” i zgłoś jako pytanie.

## M6: Claude

Przygotowanie: kroki z `docs/setup.md` (sekcja „M6: Claude”: ccusage, sekcja `claude` w configu, `claude-hooks install`), `systemctl --user restart deskstation`, w osobnym terminalu `uv run deskstation watch claude_sessions claude_usage`. `NODE` i `CCUSAGE` to ścieżki `node` i `ccusage` tej maszyny.

| # | Krok | Oczekiwane | Wynik (deweloperska) | Wynik (pc30) |
|---|---|---|---|---|
| 1 | `uv run deskstation doctor` | wszystkie pozycje z ✔, w tym `claude: limity`, `claude: ccusage`, `claude: hooki` | | ✔ 2026-10-02: wszystkie ✔ (po poprawce `ccusage claude daily`, b724ec9) |
| 2 | `uv run deskstation action source.refresh '{"topic": "claude_usage"}'`, potem `uv run deskstation state claude_usage` i w tej samej minucie claude.ai/settings/usage | `session_5h.used_pct` i `weekly.used_pct` („All models”) zgodne w ±1 pp; czasy resetu zgodne | | ✔ 2026-10-02: 5 h 52 % (reset 13:00), tydzień 38 % (reset wt 13:00), zgodne z claude.ai |
| 3 | `"$NODE" "$CCUSAGE" claude daily --since "$(date +%Y%m01)" --timezone Europe/Warsaw` | `stats.today` i `stats.month` zgodne z wierszem dzisiejszym i sumą miesiąca (z dokładnością do odświeżenia co 10 min) | | ✔ 2026-10-02: zgodne z `ccusage claude daily` z dokładnością do odświeżenia co 10 min |
| 4 | Nowa sesja `claude` w dowolnym repo, prompt „odpowiedz jednym słowem: ok” | w `watch`: sesja `idle` → `working` → `done`, `project` to nazwa repo, zdarzenie `claude.finished` z `session_id` i `project`; przez ok. 90 s po odpowiedzi żadnego `claude.needs_input` (powiadomienie `idle_prompt` po ok. 60 s jest ignorowane), sesja zostaje `done` | | ✔ 2026-10-02: `idle` → `working` → `done`, `project` = nazwa repo, `claude.finished` z `session_id` i `project`. Brak `idle_prompt` nie sprawdzany ręcznie (decyzja użytkownika) |
| 5 | Pomiar opóźnienia: `uv run deskstation watch \| while IFS= read -r l; do printf '%s %s\n' "$(date +%T.%3N)" "$l"; done` i porównanie z `jq -r 'select(.type == "assistant") \| .timestamp' ~/.claude/projects/<katalog projektu>/<session_id>.jsonl \| tail -1` | `claude.finished` najwyżej 1 s po końcu odpowiedzi | | ✔ 2026-10-02: `claude.finished` 23–33 ms po ostatniej odpowiedzi w transkrypcie (5 odpowiedzi) |
| 6 | Prośba o polecenie wymagające zgody (np. `touch /tmp/ds-test`) | `waiting_input` i `claude.needs_input`; po zgodzie `working`, na końcu `done` | | nie wykonano: w trybie accept edits Claude nie pytał o zgodę |
| 7 | Super+L w trakcie odpowiedzi, odblokowanie po jej końcu | przy blokadzie `claude_sessions` ma `{"count": N}`, `claude_usage` `data: null`, a `claude.finished` przychodzi z `data: {}`; po odblokowaniu pełne dane | | ✔ 2026-10-02: przy blokadzie `claude_sessions` `{count: 7}`, `claude_usage` `redacted`, `claude.finished` z `data: {}`; po odblokowaniu pełne dane |
| 8 | Prompt z unikalnym znacznikiem (np. `DS-ZNACZNIK-7f3a`), potem `grep -c DS-ZNACZNIK-7f3a ~/.local/state/deskstation/state.db*` i `journalctl --user -u deskstation --since -10min \| grep -c DS-ZNACZNIK-7f3a` | `0` w każdym pliku bazy i `0` w journalu | | ✔ 2026-10-02: `0` w `state.db`, `-wal`, `-shm` i w journalu (znacznik 3× w transkrypcie) |
| 9 | `/exit` w sesji z kroku 4 | sesja znika z tematu | | ✔ 2026-10-02 |
| 10 | Otwarta sesja Claude, `systemctl --user restart deskstation`, potem `uv run deskstation state claude_sessions` | sesja dalej jest (z SQLite); następny prompt zmienia jej stan | | ✔ 2026-10-02: sesja odtworzona z SQLite po restarcie |
| 11 | `systemctl --user stop deskstation`, w Claude prompt z użyciem narzędzia, potem `systemctl --user start deskstation` | Claude działa bez komunikatów o błędach hooków i bez odczuwalnego opóźnienia | | ✔ 2026-10-02: przy zatrzymanym daemonie skrypt hooka: kod 0, 6 ms, pusty stdout i stderr; wywołania narzędzi bez opóźnień |
| 12 | `uv run deskstation claude-hooks install` drugi raz; potem `uninstall` i `diff <(jq -S . "$(ls -t ~/.claude/settings.json.bak-* \| head -1)") <(jq -S . ~/.claude/settings.json)`; na koniec znowu `install` | „już zainstalowane”, bez nowej kopii; po `uninstall` różnica to wyłącznie wpisy Deskstation; po ponownym `install` `doctor` ✔ | | ✔ 2026-10-02: „już zainstalowane”, `uninstall` usuwa 6 wpisów (cudzy hook przy `Stop` zostaje), różnica tylko we wpisach Deskstation, po `install` `doctor` ✔ |

## Fundament rozszerzeń: kontrola po scaleniu

Fundament nie ma części widocznej dla użytkownika (żadnego konkretnego rozszerzenia), więc wystarcza krótka kontrola usługi. Wykonuje ją użytkownik na każdej maszynie po scaleniu do `main` (agent nie restartuje usługi).

| # | Krok | Oczekiwane | Wynik (pc30) | Wynik (jdud-Latitude-5420) |
|---|---|---|---|---|
| 1 | `git pull`, `uv sync`, `systemctl --user restart deskstation`, po 10 s `uv run deskstation doctor` | te same pozycje co przed scaleniem, bez pozycji `rozszerzenie …` (żaden hub nie jest jeszcze zarejestrowany) | | |
| 2 | `systemctl --user restart deskstation`, potem `journalctl --user -u deskstation --since "-1 min" \| grep -E "daemon_stopped\|shutdown_timeout\|extension_close_failed"` | jest `daemon_stopped`, nie ma `shutdown_timeout` ani `extension_close_failed` | | |

## M4: Chrome

Przygotowanie: K3 z planu M4 (usługa z worktree `.worktrees/m4-chrome`, odświeżone rozszerzenie z tokenem w opcjach), karty Messengera (`https://www.facebook.com/messages/`) i WhatsAppa otwarte, w osobnym terminalu `uv run deskstation watch messengers calendar health`. Fizyczne działania (Chrome, Super+L, uśpienie, wiadomości od drugiej osoby) wykonuje użytkownik.

Chrome: pc30 154.0.8037.57 (2026-10-05, połączenie rozszerzenia z daemonem od razu, bez zgody „Dostęp do sieci lokalnej”: decyzja 10 potwierdzona); `jdud-Latitude-5420`: do sprawdzenia przy K4.

| # | Krok | Oczekiwane | Wynik (pc30) | Wynik (jdud-Latitude-5420) |
|---|---|---|---|---|
| 1 | `uv run deskstation doctor` | wszystkie pozycje ✔, w tym `rozszerzenie chrome: połączone, wersja 0.1.0` | ✔ 2026-10-05 (pierwszy przebieg: claude HTTP 429, chwilowe, potem ✔) | |
| 2 | Po jednej karcie Messengera i WhatsAppa, po załadowaniu `uv run deskstation state messengers` | `messenger.unread` i `whatsapp.unread` równe liczbom w nawiasach z tytułów kart (0 bez liczby), oba `open: true` (kryterium M4: liczniki zgodne z tytułami kart) | ✔ | |
| 3 | Karta Messengera w tle, druga osoba wysyła wiadomość | w `watch` `new_item` z `{"topic": "messengers", "id": "messenger", "title": "Messenger"}` w kilka sekund od zmiany tytułu; `unread` jak w tytule | niewykonany (decyzja użytkownika) | |
| 4 | F5 na karcie Messengera, potem zamknięcie karty i `uv run deskstation action messengers.open '{"app": "messenger"}'` | żadnego `new_item` przy przeładowaniu i ponownym otwarciu (liczba bez zmian); po zamknięciu `open: false` | ✔ bez `new_item`, `open: false` po zamknięciu | |
| 5 | Przeczytaj wszystko na Messengerze, odczekaj 1 min, druga osoba wysyła wiadomość | `unread` spada do 0, potem `new_item` dla `messenger` | niewykonany (decyzja użytkownika) | |
| 6 | Kroki 3–5 dla WhatsAppa (jeśli możliwe, decyzja 17: bez nagrania, format tytułu niesprawdzony) | jak wyżej, z `id: whatsapp` i `title: WhatsApp` | niewykonany (decyzja użytkownika) | |
| 7 | `uv run deskstation action messengers.open '{"app": "whatsapp"}'` dwa razy | pierwsze: przełączenie na kartę WhatsAppa (albo nowa karta, gdy jej nie ma); drugie: ta sama karta, bez nowej (kryterium M4: ponowne otwarcie przełącza na istniejącą kartę) | ✔ ta sama karta | |
| 8 | `jira.open` (klucz z `state jira`), `bitbucket.open` (id ze `state bitbucket`), `chat.open` (id ze `state chat`), `branch.open_ticket`, `branch.open_pr`: każde dwa razy | drugie wywołanie przełącza na kartę z pierwszego; gdy otwiera nową, zanotuj adres karty po załadowaniu (przekierowanie) | ✔ Jira, Bitbucket, PR i nowy PR po jednej karcie; Chat ✘ (`/room/{id}` → `/app/chat/{id}`), poprawione w `ebc3131` (szablony `/app/chat/{id}`); `branch.open_ticket`: `no_ticket_in_branch` dla `test/WF-40311` (wzorzec z configu `^…`, bez zmian) | |
| 9 | Przy krokach 7–8 okno Chrome schowane za innym oknem | karta przełączona; zanotuj, czy okno wyszło na wierzch, czy GNOME pokazał „Chrome jest gotowy” (znane ograniczenie §9) | „Chrome is ready”, okno nie wyszło na wierzch (znane ograniczenie §9) | |
| 10 | Utwórz albo przesuń testowe wydarzenie z Meet w kalendarzu `work` na „teraz, 30 min”, `uv run deskstation action source.refresh '{"topic": "calendar"}'`, `uv run deskstation state calendar`, potem `uv run deskstation action meet.join '{"event_id": "<id>"}'` | wynik `{"autojoin": true}`; nowa karta Meet; mikrofon i kamera według `browser.meet` (domyślnie oba wyłączone); dołączenie bez klikania (kryterium M4: jednym dotknięciem); druga osoba w spotkaniu jest słyszalna, a ona widzi mikrofon i kamerę zgodnie z `browser.meet` | ✔ po poprawce `e0328f8` (przełączniki rozpoznane później niż „Dołącz” → `toggle_failed`; teraz czekanie do 20 s); `meet_joined` ok. 1 s po otwarciu, mikrofon i kamera włączone (`browser.meet` true/true). Wcześniej rozszerzenie sprzed Z8 (bez przeładowania) → `no_result` po 60 s | |
| 11 | W trakcie spotkania drugie `meet.join` z tym samym `event_id` | `{"autojoin": false}`, przełączenie na kartę spotkania bez przeładowania i bez wyjścia z rozmowy | ✔ `{autojoin: false}`, rozmowa bez przerwy | |
| 12 | Opuść spotkanie i zamknij kartę; `meet.join` i w ciągu 2 s zamknij nową kartę | po ok. 60 s w `watch` `meet.autojoin_failed` z tym `event_id` i `reason: "no_result"` | niewykonalny ręcznie: dołączenie ok. 1 s po otwarciu, szybciej niż zamknięcie karty; `no_result` widziany na żywo w kroku 10 (rozszerzenie bez content scriptu), pokryty testami | |
| 13 | `sleep 15; uv run deskstation action messengers.open '{"app": "messenger"}' > /tmp/ds-m4-locked.json`, w ciągu 15 s Super+L, po 20 s odblokuj, potem `cat /tmp/ds-m4-locked.json` | w `watch` przy blokadzie `messengers` `redacted` z `{"count": N}` (N = suma liczników); akcja z `"code": "locked"`; nic się nie otworzyło | ✔ `locked`, snapshot `redacted` `{count: 0}` | |
| 14 | `chrome://extensions` → wyłącz rozszerzenie; `uv run deskstation state messengers`; `uv run deskstation state health`; `uv run deskstation action jira.open '{"key": "<klucz>"}'`; `uv run deskstation action meet.join '{"event_id": "<id>"}'`; potem włącz rozszerzenie | `messengers` `stale` z `error.kind: unavailable` i `Chrome niepołączony`; `health.extensions.chrome.connected: false`; `jira.open` otwiera kartę przez `google-chrome` (może zdublować kartę); `meet.join` `{"autojoin": false}` i strona spotkania bez auto-dołączenia; po włączeniu w kilka sekund `connected: true` i `messengers` `ok` | ✔ `stale` `Chrome niepołączony`, `connected: false`, `jira.open` i `meet.join` (`autojoin: false`) przez `google-chrome`, po włączeniu `connected: true` w kilka s | |
| 15 | `systemctl --user restart deskstation`, po 10 s `uv run deskstation state messengers` | `ok`, liczby jak w tytułach; żadnego `new_item` po restarcie przy niezmienionych liczbach | ✔ bez `new_item` z `messengers` przez 45 s | |
| 16 | `systemctl suspend`, wybudzenie, odblokowanie | rozszerzenie połączone, `messengers` `ok` | niewykonany (decyzja użytkownika) | |
| 17 | `read -r T` (słowo z tytułu karty Messengera, np. imię nadawcy, Enter), `journalctl --user -u deskstation --since -2h \| grep -ciF "$T"`, `journalctl --user -u deskstation --since -2h \| grep -c "facebook.com/messages/"`; `unset T` | `0` w obu | ✔ `0` i `0` | |

## M5: Thunderbird

Na obu maszynach: najpierw na maszynie z worktree etapu (po krokach K3 z planu M5: `install-service` z worktree, potem kroki 3–7 sekcji „Thunderbird (M5)” w `docs/setup.md`), potem na drugiej po scaleniu M5 do `main`. Przed krokiem 5 oba konta Gmail mają być zalogowane w profilu Chrome, którego używa daemon. Wyniki bez treści poczty: tylko liczby, czasy, ✔/✘ i etykiety kont z configu, bez tematów, nadawców, adresów spoza configu i Message-ID. Przygotowanie: w osobnym terminalu `uv run deskstation watch mail health`.

| # | Krok | Oczekiwane | Wynik (pc30) | Wynik (jdud-Latitude-5420) |
|---|---|---|---|---|
| 1 | `uv run deskstation doctor` | ✔ `rozszerzenie thunderbird: połączone, wersja 0.1.0`, pozostałe pozycje bez zmian względem stanu sprzed M5 (✘ niezwiązane z M5 zanotować) | ✔ 2026-10-05 (✘ claude: limity HTTP 429, chwilowe, niezwiązane z M5) | |
| 2 | `uv run deskstation state mail` | `status: ok`; w `accounts` cztery konta z `mail.accounts` z etykietami z configu, w kolejności configu (kryterium „4 konta widoczne”); `unread` każdego równe licznikowi folderu Odebrane tego konta w Thunderbirdzie, `unread_total` to ich suma (decyzja 11) | ✔ cztery konta; czwarte to B&I Consulting (Microsoft 365 na własnej domenie) zamiast Outlook.com (decyzja użytkownika) | |
| 3 | Dla każdego konta Gmail w przeglądarce wyszukiwanie `in:inbox is:unread`, dla o2 i Outlooka ich skrzynka | każda pozycja `messages` to nieprzeczytany mail z Odebranych swojego konta (ten sam nadawca i temat), w kolejności dat; najnowszy nieprzeczytany każdego konta jest na liście, o ile mieści się w 20 najnowszych łącznie (`api.max_items`) | ✔ | |
| 4 | W Gmailu webowym otwórz nieprzeczytany mail z listy, stoper od otwarcia do zniknięcia z `messages` w `watch` (i spadku `unread`); po 3 próby na konto wFirma i prywatne | każdy czas ≤ 60 s (kryterium M5); zanotuj czasy; dłużej: wynik do użytkownika jako pytanie (decyzja 2) | ✔ 53 s (jedna próba, konto prywatne); wFirma niesprawdzone (decyzja użytkownika) | |
| 5 | `uv run deskstation action mail.open '{"id": "<id maila Gmail ze state mail>"}'` | `{}`; Chrome otwiera Gmail właściwego konta z wynikiem wyszukiwania z dokładnie tym jednym mailem, kliknięcie otwiera ten mail (kryterium M5, decyzja 1); gdy Gmail gubi wyszukiwanie albo otwiera inne konto mimo zalogowania, wynik do `docs/verification.md` i do użytkownika jako pytanie, bez nowej logiki | ✔ Gmail prywatnego konta, wyszukiwanie z jednym mailem | |
| 6 | `mail.open` dla maila z o2 i z Outlooka | otwiera się skrzynka webmaila tego konta (§17) | ✔ o2 (przełączenie na istniejącą kartę o2, także na stronie ustawień: dopasowanie po `https://poczta.o2.pl/`); B&I ✔ (`outlook.cloud.microsoft/mail/`) po przestawieniu konta w Thunderbirdzie z IMAP hostingu na `outlook.office365.com` (MX domeny w Microsoft 365) | |
| 7 | Z jednego konta na inne mail z tematem `DS-ZNACZNIK-<4 losowe znaki>` | w `watch` w ciągu interwału sprawdzania Thunderbirda zdarzenie `new_item` z `topic: mail` i `title` równym temu tematowi; mail na górze `messages` | ✔ `new_item` ok. 15 s po przeniesieniu ze spamu do Odebranych | |
| 8 | `journalctl --user -u deskstation --since -15min \| grep -c "DS-ZNACZNIK"` | `0` | ✔ `0` | |
| 9 | `sleep 15; uv run deskstation action mail.open '{"id": "<id z kroku 5>"}' > /tmp/ds-m5-locked.json`, w ciągu 15 s Super+L, po 20 s odblokuj, potem `cat /tmp/ds-m5-locked.json` | w `watch` `mail` jako `redacted` z `{"count": <unread_total>}`, bez tematów i nadawców; akcja z `"code": "locked"`, nic się nie otworzyło; po odblokowaniu pełne dane | niewykonany (decyzja użytkownika) | |
| 10 | Zamknij Thunderbirda, po 30 s `uv run deskstation state mail` i `uv run deskstation doctor`; potem uruchom Thunderbirda | `mail` `stale` z `error.message` „Thunderbird niepołączony”, `health.extensions.thunderbird.connected: false`, w `doctor` ✘ `rozszerzenie thunderbird: niepołączone od …`; po uruchomieniu w ciągu minuty `ok`, bez `new_item` dla maili widocznych wcześniej | ✔ `stale` „Thunderbird niepołączony”, ✘ w `doctor`; po uruchomieniu `ok` po ok. 40 s, bez `new_item` | |
| 11 | `systemctl --user restart deskstation`, od razu `uv run deskstation state mail` | `stale` z danymi sprzed restartu i komunikatem „Thunderbird niepołączony” (albo już `ok`, jeśli rozszerzenie zdążyło się połączyć); po ponownym połączeniu rozszerzenia (≤ 30 s) `ok`; w obu przypadkach bez `new_item` dla maili widocznych wcześniej | ✔ `stale` z 20 wiadomościami sprzed restartu, `ok` po ok. 25 s, bez `new_item` | |
| 12 | Wylogowanie i ponowne zalogowanie (albo restart komputera) | Thunderbird startuje sam (autostart), `mail` wraca do `ok` bez ręcznych kroków | niewykonany (decyzja użytkownika); autostart założony | |
| 13 | `systemctl suspend`, wybudzenie, odblokowanie | `mail` wraca do `ok` (rozszerzenie łączy się ponownie) | niewykonany (decyzja użytkownika) | |
| 14 | Ponowna instalacja tego samego XPI (krok 3 w `docs/setup.md`) | rozszerzenie łączy się bez ponownego wpisywania tokenu | niewykonany (decyzja użytkownika) | |

Rozbieżność albo czas ponad 60 s w kroku 4 wpisz do „Wyniku” i zgłoś jako pytanie (decyzja 2 w planie M5), tak samo wynik kroku 5, gdy Gmail gubi wyszukiwanie albo otwiera inne konto (decyzja 1).

## M7: Pulpit

Na obu maszynach: najpierw na maszynie z worktree etapu (po kroku K3 z planu M7: `install-service` z worktree, sekcje `standup` i `macros` w `config.yaml`, restart usługi), potem na drugiej po scaleniu M7 do `main` (K4). Przygotowanie: w osobnym terminalu `uv run deskstation watch media mic macros health`. Wyniki bez treści: bez tytułów utworów, treści ticketów i commitów; tylko ✔/✘, czasy, liczby i nazwy kroków. Kroki 3–6 zmieniają tylko stan odtwarzacza i mikrofonu, a 7–11 otwierają aplikacje: wykonuje je użytkownik albo agent na jego prośbę.

| # | Krok | Oczekiwane | Wynik (pc30) | Wynik (jdud-Latitude-5420) |
|---|---|---|---|---|
| 1 | `uv run deskstation doctor` | ✔ `media (spotify)`, ✔ `mic`, ✔ `makro startup`, ✔ `standup`; ✘ niezwiązane z M7 zanotować | ✔ 2026-10-05: media, mic, makro startup, standup (po usunięciu `origin/main` i `origin/develop` z `exclude_branches` w configu pc30: repo wfirma ich nie ma); ✘ niezwiązane: claude HTTP 429 (chwilowe), Thunderbird niepołączony (nieuruchomiony) | |
| 2 | W Spotify: odtwórz, pauza, następny utwór | w `watch` `media` ze `status` i tytułem zgodnymi z aplikacją w ≤ 1 s od każdej zmiany | ✔ każda zmiana w ok. 1 s | |
| 3 | `uv run deskstation action media.play_pause`, potem `media.next` i `media.previous` | `{}`; Spotify reaguje na każde | ✔ `play_pause` i `next`; `previous` wraca na początek bieżącego utworu (zachowanie Spotify, metadane bez zmian) | |
| 4 | Zamknij Spotify | `media` z `available: false` w ≤ 1 s; `media.play_pause` daje `unavailable` | ✔ `available: false`, akcja `unavailable` | |
| 5 | Wycisz mikrofon w GNOME (menu systemowe albo klawisz) i odcisz | `mic.muted` zgodne w ≤ 1 s | ✔ przez `pactl set-source-mute` w terminalu (GNOME 42 pokazuje suwak mikrofonu tylko przy nagrywaniu); zmiana w ok. 1 s | |
| 6 | `uv run deskstation action mic.toggle_mute`, potem `mic.set_mute '{"muted": false}'` | `{muted: true}` i `{muted: false}`; ikona mikrofonu w GNOME zgodna | ✔ `{muted: true}`, `{muted: false}` | |
| 7 | Startup od zera: zamknij Chrome, Discord, Spotify, KeePass i okna terminala z poprzedniego Startupu; `uv run deskstation action macro.run '{"id": "startup"}'`; potem w pierwszej karcie nowego okna terminala `echo $PATH` | `result.ok: true`, żaden krok `skipped`; Chrome z grupą „komunikacja” (niebieska) z kartami Gmaila konta służbowego, Chatu, Messengera (facebook.com/messages) i WhatsAppa; okna Discord, Spotify i KeePass; okno terminala z dwiema kartami w `/var/www/wfirma.pl`, w drugiej działa `claude` (kryterium M7: od zera otwiera wszystko); `PATH` karty (dziedziczony ze środowiska usługi, uzupełniony przez `.bashrc`) zawiera katalogi potrzebne na co dzień, w tym katalog `claude` (`command -v claude` w karcie coś wypisuje); brakujące katalogi zanotować | ✔ 2,6 s, wszystkie kroki bez `skipped`; `claude` w karcie działa (PATH karty z usługi wystarcza) | |
| 8 | Drugi raz `macro.run startup` | kroki `launch` i `terminal` z `skipped: true`, w Chrome żadnej nowej karty ani grupy, żadnego nowego okna (kryterium M7: niczego nie dubluje) | ✔ `launch` i `terminal` `skipped`; `tab_group` dołożył 1 kartę do grupy „komunikacja”, bo użytkownik ma własną grupę „Komunikacja” z tą kartą; w configu pc30 `title: Komunikacja` | |
| 9 | Zamknij kartę z `claude`, potem `macro.run startup` | nowe okno terminala tylko z kartą `claude`; reszta bez zmian | ✔ nowe okno tylko z kartą `claude` (`missing: 1`) | |
| 10 | `systemctl --user restart deskstation`, po 10 s sprawdź aplikacje | Chrome, Discord, Spotify, KeePass i okno terminala działają dalej (kryterium M7: przeżywają restart daemona) | ✔ wszystkie aplikacje i obie powłoki kart działają; `last_run` zostało | |
| 11 | Dwa naraz: `uv run deskstation action macro.run '{"id": "startup"}' & uv run deskstation action macro.run '{"id": "startup"}'; wait` | jedno kończy się wynikiem, drugie błędem `busy` | ✔ trzy jednoczesne wywołania (HTTP): jedno wynik, dwa `busy` | |
| 12 | `uv run deskstation action macro.run '{"id": "standup"}'` | `result.text` po polsku; „Zrobione” zgodne z filtrem Jiry z JQL z §10.3 (Jira → Filtry, ta sama data); „W toku” zgodne z `assignee = currentUser() AND status = "In Dev"`; „Pushe” zgodne z `git -C /var/www/wfirma.pl log --source --exclude=<wzorzec> … --remotes --no-merges --author='<ADRES>' --since=<result.since>`, gdzie przed `--remotes` idzie `--exclude=<wzorzec>` dla każdego wzorca z `standup.exclude_branches` (domyślnie sześć), `ADRES` to `standup.author_email`, a nawiasy ostre zostają (`--author` to wyrażenie regularne na `Imię <adres>`, sam adres łapałby też np. `ajdudek@…` dla `jdudek@…`), `<result.since>` to wartość z wyniku (kryterium M7: zgodny z Jirą i `git log`); `warnings` puste albo zanotowane | ✔ since pt 02.10; Zrobione 7, W toku 2, Pushe 8, bez ostrzeżeń; zgodne z Jirą i `git log` | |
| 13 | `uv run deskstation state macros` | `startup` i `standup` z `running: false` i `last_run` z kroków 7–12; po restarcie z kroku 10 `last_run` zostało | ✔ | |
| 14 | `sleep 15; uv run deskstation action macro.run '{"id": "startup"}' > /tmp/ds-m7-locked.json`, w ciągu 15 s Super+L, po 20 s odblokuj, `cat /tmp/ds-m7-locked.json` | w `watch` przy blokadzie `media`, `mic` i `macros` z `status: redacted` i `data: null`; akcja z `code: locked`; nic się nie otworzyło | ✔ `locked`, `media`/`mic`/`macros` `redacted` z `data: null` | |
| 15 | `read -r T` (słowo z tytułu bieżącego utworu, Enter), `journalctl --user -u deskstation --since -2h \| grep -ciF "$T"`; `unset T` | `0` | ✔ `0` | |
| 16 | `systemctl suspend`, wybudzenie, odblokowanie | `media` i `mic` wracają do `ok` (szyna i `pactl subscribe` ponownie) | niewykonany (decyzja użytkownika) | |

## Ekran (web)

Plan `docs/superpowers/plans/2026-10-06-display-web.md`. Przygotowanie: K3 z planu (build web, `ui.dir` w `config.yaml`, usługa z gałęzi `feat/ekran` przez `install-service` z jej worktree, restart). Okno ekranu otwarte, w terminalu `uv run deskstation watch`. Wyniki bez treści: bez tytułów maili, ticketów i utworów; tylko ✔/✘, czasy i liczby.

| # | Krok | Oczekiwane | Wynik (pc30) | Wynik (jdud-Latitude-5420) |
|---|---|---|---|---|
| 1 | `uv run deskstation ui` | okno Chrome bez pasków z ekranem 800×480, pasek z godziną i licznikami, ekran Start | ✔ | |
| 2 | Odczekaj 30 s, potem kliknij w ekran | po 15 s ekran Komunikacja, po 30 s Praca; po kliknięciu przewijanie stoi ok. 60 s | ✔ | |
| 3 | Porównaj liczniki paska i ekranów z `uv run deskstation state` | zgodne (poczta, Chat, komunikatory, Jira, PR-y) | ✔ | |
| 4 | Pogoda i spotkania na ekranie Start | zgodne z tematami `weather` i `calendar`; ikony pogody pasują do opisu | ✔ | |
| 5 | Kliknij mail, przestrzeń Chatu, kafel Messengera, ticket („Otwórz”), PR | każdy otwiera się w Chrome na komputerze | ✔ | |
| 6 | Ekran Start: dotknij wiersza spotkania Meet na liście „Dziś” (innego niż następne, a jeśli jest, także trwającego) | Chrome otwiera właśnie to spotkanie (`meet.join`, decyzja 12 w specu ekranu); wiersz bez Meet nie reaguje | ✔ | |
| 7 | Ticket: „Zmień status”, wybierz przejście | status zmieniony w Jirze (sprawdź w przeglądarce), ekran po chwili zgodny | ✔ | |
| 8 | Odhacz zadanie, potem „Cofnij” | zadanie odhaczone i przywrócone w tasks.google.com | ✔ | |
| 9 | Spotify gra | ekran Muzyka: okładka, tytuł, wykonawca; przyciski sterują Spotify; mikrofon przełącza wyciszenie (pasek i ekran zgodne) | ✔ | |
| 10 | Makra: „Standup” | okno z tekstem standupu | ✔ | |
| 11 | Wyślij sobie maila na konto z configu | powiadomienie „Poczta” z tytułem w ≤ 1 min | ✔ | |
| 12 | Super+L | w ≤ 1 s przyciemniony zegar, żadnej treści; po odblokowaniu wraca karuzela | ✔ | |
| 13 | `systemctl --user stop deskstation`, po 10 s `start` | „Brak połączenia z daemonem” od razu; po starcie ekran wraca sam (≤ 10 s) | ✔ | |
| 14 | DevTools okna ekranu: zakładka Application → Local Storage | pusto | ✔ | |
| 15 | `ps -ef \| grep -c "token="` w czasie, gdy ekran działa | `1` (tylko sam `grep`) | ✔ (agent: brak procesu z `token=` w argv) | |

Wyniki pc30 (2026-10-06): użytkownik sprawdził wszystkie kroki („Wszystko sprawdziłem”), krok 15 potwierdził też agent. Na Latitude niezweryfikowane.

## Ekran USB (ESP)

Plan `docs/superpowers/plans/2026-10-06-display-esp.md`. Przygotowanie: reguła udev i firmware wgrany (sekcja „Ekran USB (ESP32-S3)” w `docs/setup.md`; wgranie to E6 z planu), usługa z kodem etapu (`install-service`), w terminalu `uv run deskstation watch`. Wyniki bez treści: bez tytułów maili, ticketów i utworów; tylko ✔/✘, czasy i liczby.

| # | Krok | Oczekiwane | Wynik (jdud-Latitude-5420) | Wynik (pc30) |
|---|---|---|---|---|
| 1 | `uv run deskstation doctor` | „ekran USB: podłączony: /dev/ttyACM…, firmware …”; „ekran USB: ModemManager” ✔ | ✔ „podłączony: /dev/ttyACM0, firmware f89d7f0”, ModemManager ✔ (reguła udev) | |
| 2 | Wgranie według `docs/setup.md` (stop usługi, `idf.py flash`, start) | po starcie płytki ≤ 10 s pasek z godziną z daemona | ✔ od RST do połączenia 1,4 s (z `CONFIG_SPIRAM_MEMTEST`). Pierwsze wgranie: płytka miała inny firmware (`303a:4001`), więc BOOT+RST, a po wgraniu ręczny RST (zostaje w bootloaderze) | |
| 3 | Obraz | kolory jak w wersji web (porównanie ze zrzutem `shell_start_tile`), bez przesunięć i pływania; pasy w gradientach do akceptacji | ✔ kolory jak w web. Trwałe przesunięcie obrazu przy przewijaniu listy (do odłączenia zasilania) naprawione w f89d7f0: bez `CONFIG_LCD_RGB_RESTART_IN_VSYNC` | |
| 4 | Dotyk | przesunięcie karuzeli palcem, dotknięcie licznika przewija ekran, okno i „Zamknij” | ✔ | |
| 5 | Karuzela | sama co 15 s, animacja do akceptacji | ✔ | |
| 6 | Akcja | przytrzymanie kafla (odświeżenie) albo mikrofon: wynik na ekranie | ✔ | |
| 7 | Okładka (Spotify gra na komputerze) | ekran Muzyka z okładką ≤ 3 s po zmianie utworu; przyciski sterują Spotify | ✔ okładka i przyciski Spotify, także przy zmianie utworu w trakcie karuzeli | |
| 8 | Powiadomienie (jeśli jest źródło zdarzeń, np. hooki Claude) | kafelek powiadomienia | ✔ (hooki Claude) | |
| 9 | Super+L | ≤ 1 s przyciemniony zegar, żadnej treści; po odblokowaniu karuzela | ✔ | |
| 10 | `systemctl --user stop deskstation`, po 10 s `start` | „Brak połączenia z daemonem” od razu (`end`); po starcie połączenie samo ≤ 15 s | ✔ `end` 4001 od razu, połączenie 0,6 s po `start` | |
| 11 | `systemctl --user kill -s KILL deskstation` (usługa wstaje sama) | ≤ 6 s „Brak połączenia”, potem połączenie samo ≤ 20 s | ✔ usługa wstaje po 3 s, połączenie 4,6 s od `kill` | |
| 12 | `systemctl --user restart deskstation` | płytka się nie resetuje (bez ekranu startowego), tylko „Brak połączenia” i powrót | ✔ bez resetu płytki, połączenie po 1,2 s | |
| 13 | Przycisk RST na płytce | ponowne połączenie bez restartu usługi | ✔ połączenie bez restartu usługi. Znany problem: po obu RST 2–3 sesje kończone `no_pong` dokładnie 7,0 s po połączeniu (pierwszy ping), potem stabilnie; w logu jądra bez rozłączeń i resetów USB. Użytkownik wiąże to z ruszanym kablem (płytka wyjmowana z obudowy do RST); do sprawdzenia z lepszym kablem i logami z `UART` | |
| 14 | Odłączenie i ponowne wpięcie kabla | ekran gaśnie; `health.display_usb.state = searching`; po wpięciu połączenie samo | ✔ `gone`, po wpięciu połączenie po 1,9 s | |
| 15 | Wersja web otwarta jednocześnie (`uv run deskstation ui`) | oba ekrany pokazują te same dane | ✔ | |
| 16 | `journalctl --user -u deskstation \| grep usb_display` | tylko zdarzenia łącza ze stałymi, bez treści | ✔ tylko pola `code`, `firmware`, `kind`, `port`, `reason` | |
| 17 | Uśpienie komputera (można pominąć) | po 5 s bez pulsu „Brak połączenia”; po wybudzeniu połączenie samo | pominięty (decyzja użytkownika) | |

Lista z przeglądów E5 (plan, zadanie E6, punkt 5) na `jdud-Latitude-5420`, 2026-10-06 (bez kabla w porcie `UART`, więc bez logów płytki):

- integralność łącza i przeciążenie odbioru: po stronie daemona 0 złych ramek i 0 zamknięć 1011, także przy zmianie utworu w trakcie karuzeli; licznik złych ramek po stronie płytki niesprawdzony;
- obraz: kolejność bajtów RGB565 ✔; trwałe przesunięcie przy przewijaniu naprawione (krok 3);
- CH422G: podświetlenie i resety ✔; w logu jądra żadnych rozłączeń USB poza przyciskami i przepięciami (EXIO5 nie odłącza USB);
- dotyk ✔ (adres 0x5D i brak „touch unavailable” na `UART` niesprawdzone);
- czas startu 1,4 s od RST do połączenia (z testem PSRAM), przy działającym daemonie;
- pamięć (wolna PSRAM, największy blok, minimum sterty) i ostrzeżenia LVGL: niesprawdzone (`UART`);
- płynność: karuzela i animacja zaakceptowane przez użytkownika, bez pomiaru;
- wgrywanie przez natywny USB przy działającej aplikacji resetuje płytkę bez BOOT ✔;
- błąd `ds_board_init`: zostaje bez `esp_restart()` (decyzja użytkownika 2026-10-06).

## Macro board

Spec `docs/superpowers/specs/2026-10-06-macro-board-design.md`, plan `docs/superpowers/plans/2026-10-06-macro-board.md`. Przygotowanie: w configu `macro_board`, ikony i kolory makr oraz makro-link (wzór w `config.example.yaml`, sekcja „Macro board” w `docs/setup.md`), usługa z kodem etapu (`install-service`), płytka z firmware etapu i `deskstation ui` (wersja web). Wyniki bez treści: bez tytułów maili, ticketów i utworów; tylko ✔/✘, czasy i liczby.

| # | Krok | Oczekiwane | Wynik (jdud-Latitude-5420) | Wynik (pc30) |
|---|---|---|---|---|
| 1 | Przed wgraniem: zrzuty ekranu Makra i popupu | użytkownik akceptuje zrzuty | ✔ zaakceptowane bez zmian | |
| 2 | `uv run deskstation doctor` | ✔ „ulubione makra” | ✔ „ulubione makra: startup, lock, standup” | |
| 3 | Ekran Makra | Startup, Zablokuj, Podsumowanie wczoraj i „Wszystkie” z liczbą makr | ✔ (na Latitude „Wszystkie”: 4, po makrach-linkach 8 makr) | |
| 4 | „Wszystkie” | popup na cały ekran, wszystkie makra z ikonami i kolorami z configu | ✔ | |
| 5 | Makro-link z popupu | popup się zamyka, Chrome przełącza na kartę albo ją otwiera | ✔ 4 makra-linki (lokalna wFirma, beta, tablica Jiry, gałęzie Bitbucketa) | |
| 6 | Makro w trakcie (np. Startup) | w popupie wskaźnik, makro nie reaguje na dotyk | ✔ | |
| 7 | Super+L przy otwartym popupie | popup znika, przyciemniony zegar; po odblokowaniu ekran Makra bez popupu | ✔ | |
| 8 | Wersja web (`deskstation ui`) | pokazuje to samo co płytka | ✔ | |
| 9 | Nieznana ikona w configu (na kopii configu) | usługa nie startuje, komunikat podaje dozwolone nazwy; po przywróceniu configu działa | ✔ sprawdzone `load_config` na kopii `config.example.yaml` z `icon: kłódka`: `macros.1.icon: nieznana ikona kłódka; dozwolone: …`; config użytkownika nietknięty | |

## Komputer

Plan `docs/superpowers/plans/2026-10-07-staty-komputera.md` (temat `system`, ekran „Komputer”). Przygotowanie: usługa z kodem etapu (`install-service`), płytka z firmware etapu i `deskstation ui` (wersja web). Config bez zmian. Wyniki bez treści: bez nazw procesów; tylko ✔/✘, czasy i liczby.

| # | Krok | Oczekiwane | Wynik (jdud-Latitude-5420) | Wynik (pc30) |
|---|---|---|---|---|
| 1 | Zrzuty z K1 | zaakceptowane przez użytkownika | ✔ 2026-10-07 | |
| 2 | `uv run deskstation doctor` | ✔ „statystyki komputera: temperatura CPU: coretemp: Package id 0; sieć: …; dysk /: …%” | ✔ (coretemp: Package id 0; sieć: 3 interfejsy; dysk /: 62%) | |
| 3 | Ekran „Komputer” (między Claude a Muzyką) zaraz po restarcie usługi | wykresy wypełniają się od prawej, pełne po ok. 2 min; CPU i sieć `—` tylko przez pierwsze 2 s | ✔ (przez ekran) | |
| 4 | Wartości wobec poleceń | RAM ≈ `free -h` (total − available), swap jak w `free -h`; dysk = `df -h /` (Użyte, Rozmiar, Uż%); temperatura ≈ `sensors coretemp-isa-0000` (Package id 0) | ✔ (przez ekran) | |
| 5 | Zwykła praca, np. przebudowa `build-web` w display | skok wykresu CPU, kompilator na liście top CPU, temperatura rośnie | ✔ (przez ekran) | |
| 6 | Film w Chrome | ruch na wykresie sieci, skala rośnie, a po filmie wraca w ciągu 2 min | ✔ (przez ekran) | |
| 7 | Top RAM wobec Monitora systemu | ta sama kolejność największych (suma procesów o tej samej nazwie) | ✔ (przez ekran) | |
| 8 | Super+L, potem odblokowanie | przy blokadzie przyciemniony zegar; po odblokowaniu wykresy bez przerwy z okresu blokady | ✔ (przez ekran) | |
| 9 | Restart usługi | wykresy zaczynają od pustych (bez danych sprzed restartu) | ✔ (przez ekran) | |
| 10 | Wersja web (`uv run deskstation ui`) | to samo co płytka | ✔ (przez ekran) | |
| 11 | Płytka na ekranie „Komputer” przez kilka minut | przewijanie karuzeli i dotyk płynne, bez zacięć co 2 s, bez zerwań łącza | ✔ (przez ekran) | |

Latitude 2026-10-07: firmware 444dee6, weryfikacja przez ekran (decyzja użytkownika z 2026-10-06), wynik „Działa”. Przy weryfikacji kolejność zmieniona na życzenie użytkownika: „Komputer” między Claude a Muzyką.

## Discord

Plan `docs/superpowers/plans/2026-10-07-discord.md` (temat `discord`, kafel „Czaty”, wyciszone przestrzenie Chat). Przygotowanie: usługa z kodem etapu (`install-service`), sekcja `discord` w configu, nowy zakres Google (`auth google --account work`), płytka z firmware etapu i `deskstation ui` (wersja web). Wyniki bez treści: bez nazw rozmów, nadawców i tekstów z Discorda ani z Chatu; tylko ✔/✘, czasy i liczby. Kroki 3–6, 10 i 12 czekają na prawdziwe wiadomości.

| # | Krok | Oczekiwane | Wynik (jdud-Latitude-5420) | Wynik (pc30) |
|---|---|---|---|---|
| 1 | Zrzuty z K2 | zaakceptowane przez użytkownika | ✔ (2026-10-07, wraz z logo marek i kartą błędu Chatu przy zamkniętym Discordzie) | |
| 2 | `uv run deskstation auth google --account work`, restart usługi, `uv run deskstation doctor` | logowanie bez błędu; ✔ dla konta Google `work`; ✔ „Discord: Discord uruchomiony” | ✔ (2026-10-07): ✔ google (work), uprawnienia OK; ✔ „Discord: Discord uruchomiony”; firmware 8cb6a4f na płytce | |
| 3 | DM przy zminimalizowanym oknie Discorda | wiersz na kaflu „Czaty”, toast „Discord” z nazwą rozmowy | ✔ uznany przez użytkownika bez wykonania (2026-10-07) | |
| 4 | Wiadomość w grupie, potem kolejna | osobny wiersz z „nadawca: tekst”, pigułka rośnie | ✔ uznany przez użytkownika bez wykonania (2026-10-07) | |
| 5 | Wiadomość w Google Chat po wiadomości z Discorda | nowsza wiadomość wyżej, niezależnie od źródła | ✔ uznany przez użytkownika bez wykonania (2026-10-07) | |
| 6 | Przeczytanie rozmowy w Discordzie (przy dwóch nieprzeczytanych rozmowach najpierw starszej) | jej wiersz znika, liczba w nagłówku maleje; jeśli znika wiersz nowszej rozmowy albo żaden, zapisać jako znane ograniczenie z Z3 („Ustalenia z sondy” w planie) | ✔ uznany przez użytkownika bez wykonania (2026-10-07) | |
| 7 | Licznik czatu na pasku przy wierszach z obu źródeł | suma z Chatu i Discorda, ta sama co w nagłówku kafla „Czaty” | ✔ uznany przez użytkownika bez wykonania (2026-10-07) | |
| 8 | Dotknięcie wiersza Discorda | okno Discorda na wierzchu (albo powiadomienie GNOME „gotowy”, znane ograniczenie) | ✔ uznany przez użytkownika bez wykonania (2026-10-07) | |
| 9 | Super+L, potem odblokowanie | przy blokadzie przyciemniony zegar; po odblokowaniu wiersze wracają | ✔ uznany przez użytkownika bez wykonania (2026-10-07) | |
| 10 | Zamknięcie Discorda, potem uruchomienie i wiadomość | wiersze Discorda znikają; po wiadomości wiersz wraca | ✔ uznany przez użytkownika bez wykonania (2026-10-07) | |
| 11 | Restart usługi | brak wierszy Discorda do następnej wiadomości (znane ograniczenie) | ✔ uznany przez użytkownika bez wykonania (2026-10-07) | |
| 12 | Nowa wiadomość w wyciszonej przestrzeni Chat (np. zgłoszonej, wyciszonej i ukrytej) | brak wiersza, toastu i liczby na pasku | ✔ uznany przez użytkownika bez wykonania (2026-10-07) | |
| 13 | `journalctl --user -u deskstation` z czasu weryfikacji | brak nazw i tekstów z Discorda | ✔ (2026-10-07, bez wiadomości z Discorda w czasie weryfikacji): tylko `discord_monitor_started` (liczba połączeń) i `discord_running` | |
