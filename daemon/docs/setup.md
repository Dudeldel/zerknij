# Zerknij daemon: instalacja

Dokument rośnie z każdym etapem. Obecny zakres: **M1** (rdzeń, blokada ekranu, zegar, pogoda), **M2** (Jira, Bitbucket), **M3** (Google Calendar, Chat, Tasks), **M6** (Claude: limity, statystyki, sesje z hooków).

## Wymagania

- Ubuntu z GNOME (sesja Wayland albo X11) i `systemd --user`
- [uv](https://docs.astral.sh/uv/getting-started/installation/); Pythona 3.12 `uv` pobiera sam
- `dbus-daemon` (pakiet `dbus`, domyślnie w Ubuntu), potrzebny także testom

## Instalacja

1. Zależności:
   ```bash
   cd ~/Desktop/zerknij/daemon
   uv sync
   ```
2. Katalog konfiguracji i config:
   ```bash
   mkdir -p ~/.config/zerknij && chmod 700 ~/.config/zerknij
   cp -n config.example.yaml ~/.config/zerknij/config.yaml
   ```
   `cp -n` nie nadpisuje istniejącego pliku. Jeśli w `~/.config/zerknij/` są już pliki innej wersji (np. v1), przenieś je najpierw w inne miejsce.
   W `config.yaml` ustaw `weather.latitude` i `weather.longitude` na swoją lokalizację.
   Przykładowy config ma włączone sekcje `jira` i `bitbucket`, więc bez `~/.config/zerknij/secrets.yaml` krok 3 kończy się błędem „Brak pliku … secrets.yaml”. Przed krokiem 3 załóż `secrets.yaml` i uzupełnij te sekcje według kroków 1–3 z sekcji [Atlassian (M2)](#atlassian-m2) albo, na start bez Jiry i Bitbucketa, usuń z `config.yaml` sekcje `jira` i `bitbucket`.
3. Próbne uruchomienie na pierwszym planie (Ctrl+C kończy):
   ```bash
   uv run zerknij run
   ```
   Przy pierwszym starcie powstaje `~/.config/zerknij/api_token` (tryb 0600).
4. W drugim terminalu:
   ```bash
   uv run zerknij state session   # "state": "active"
   ```
5. Zakończ próbne uruchomienie z kroku 3 (Ctrl+C), bo usługa nie wystartuje na zajętym porcie. Potem usługa `systemd --user` (zapisuje `~/.config/systemd/user/zerknij.service`, włącza ją i uruchamia):
   ```bash
   uv run zerknij install-service
   ```
6. Kontrola:
   ```bash
   uv run zerknij doctor          # wszystkie pozycje z ✔
   ```

## Przejście z deskstation

Projekt nazywał się wcześniej `deskstation` (pakiet, polecenie, usługa, katalogi). Przy aktualizacji istniejącej instalacji:

1. Zatrzymaj starą usługę: `systemctl --user stop deskstation.service`.
2. `git pull`, potem w `daemon/`: `uv sync`.
3. `uv run zerknij install-service`. Polecenie zatrzymuje, wyłącza i usuwa starą usługę `deskstation.service`, przenosi `~/.config/deskstation` i `~/.local/state/deskstation` do `~/.config/zerknij` i `~/.local/state/zerknij` (tylko gdy nowych katalogów jeszcze nie ma; przy ustawionych `ZERKNIJ_CONFIG_DIR` i `ZERKNIJ_STATE_DIR` pomija przenoszenie), przepina hooki Claude Code na nowy skrypt, instaluje i uruchamia `zerknij.service`. Wypisuje, co przeniosło.
4. `uv run zerknij doctor`.
5. Chrome: odśwież rozszerzenie w `chrome://extensions` (identyfikator jest stały, token zostaje).
6. Thunderbird: usuń stare rozszerzenie „Deskstation”, zainstaluj `extensions/thunderbird` od nowa (nowy identyfikator, sekcja „Thunderbird (M5)”) i wpisz token w opcjach.
7. Karty `gnome-terminal` otwarte przed przejściem mają stary znacznik (`DESKSTATION_TAB`) i makra ich nie rozpoznają, dopóki nie zostaną otwarte od nowa.
8. Ekran web: jeśli `ui.dir` wskazuje na `build-web`, zbuduj go ponownie. Firmware nie wymaga wgrywania z powodu zmiany nazwy.

## Atlassian (M2)

Tematy `jira` (moje tickety) i `bitbucket` (PR-y do mojego review) oraz akcje `jira.*`, `bitbucket.open`, `branch.*`. Każda maszyna ma własny `config.yaml` i własny `secrets.yaml`.

1. **Tokeny** na https://id.atlassian.com/manage-profile/security/api-tokens (zalogowany jako właściciel konta):
   - Jira: „Create API token” (klasyczny) albo „Create API token with scopes” → aplikacja Jira, zakresy `read:jira-work`, `write:jira-work`, `read:jira-user`;
   - Bitbucket: „Create API token with scopes” → aplikacja Bitbucket, zakresy `read:repository:bitbucket`, `read:pullrequest:bitbucket`, `read:user:bitbucket`.
2. **`secrets.yaml`** (tryb 0600, inaczej daemon nie wystartuje). Polecenie nie nadpisuje istniejącego pliku:
   ```bash
   (umask 077 && touch ~/.config/zerknij/secrets.yaml) && chmod 600 ~/.config/zerknij/secrets.yaml
   nano ~/.config/zerknij/secrets.yaml
   ```
   Treść:
   ```yaml
   jira:
     email: <adres konta Atlassian>
     api_token: <token Jira>
   bitbucket:
     email: <adres konta Atlassian>
     api_token: <token Bitbucket z zakresami>
   ```
   Sekcja `jira` jest wymagana, gdy `config.yaml` ma sekcję `jira`, a `bitbucket`, gdy ma sekcję `bitbucket`. Tokeny i ich postać Basic są maskowane w logach.
3. **`config.yaml`:** dopisz z `config.example.yaml` sekcje `jira`, `bitbucket`, `dev_repo` (ścieżka repo roboczego tej maszyny) i `branch`. `jira.statuses` to nazwy statusów dokładnie jak w Jirze (wielkość liter i spacje). Przy tokenie Jiry z zakresami ustaw `jira.api_base: https://api.atlassian.com/ex/jira/96696ad9-9908-44b8-9aa6-01b3952ff26d` (bramka `api.atlassian.com`); `jira.site` zostaje adresem do linków.
4. **Restart i kontrola:**
   ```bash
   systemctl --user restart zerknij
   uv run zerknij doctor                    # ✔ także przy sekrety, Jira, Bitbucket
   uv run zerknij watch jira bitbucket
   ```

## Google (M3)

Tematy `calendar` (spotkania z Meet, zdarzenia `meeting.soon`), `chat` (nieprzeczytane w Google Chat) i `tasks` (Google Tasks) oraz akcje `chat.open`, `tasks.complete`, `tasks.uncomplete`. Wszystkie trzy tematy działają na koncie służbowym `work`. Plik klienta OAuth jest ten sam na każdej maszynie, a token (`auth google`) każda maszyna ma własny.

1. **Konsola Google Cloud** (raz, w przeglądarce zalogowanej na konto służbowe). Jeden projekt w organizacji wfirma:
   - projekt: istniejący albo nowy (https://console.cloud.google.com/projectcreate). Jeśli organizacja nie pozwala tworzyć projektów, potrzebny jest administrator Workspace;
   - włącz w nim Calendar API, Google Chat API i Tasks API (przycisk „Włącz” / „Enable”):
     - https://console.cloud.google.com/apis/library/calendar-json.googleapis.com
     - https://console.cloud.google.com/apis/library/chat.googleapis.com
     - https://console.cloud.google.com/apis/library/tasks.googleapis.com
   - ekran zgody: https://console.cloud.google.com/auth/overview → „Get started”, nazwa aplikacji `Zerknij`, e-mail pomocy: adres służbowy, **Audience: Internal** (bez publikacji; token nie wygasa po 7 dniach);
   - klient OAuth: https://console.cloud.google.com/auth/clients → „Create client” → typ **Desktop app** → „Create” → „Download JSON”;
   - **Chat App** (bez niej Chat API odpowiada 404): https://console.cloud.google.com/apis/api/chat.googleapis.com/hangouts-chat, nazwa `Zerknij`, awatar `https://developers.google.com/chat/images/quickstart-app-avatar.png`, opis `Odczyt nieprzeczytanych wiadomości`, **funkcje interaktywne wyłączone** („Enable Interactive features” odznaczone), „Save”. Pole „Utwórz tę aplikację do czatu jako dodatek do Workspace” zostaw zaznaczone (jego odznaczenia nie da się cofnąć; z tym wariantem działa pc30).
2. **Plik klienta** (na każdej maszynie; `~/Pobrane` albo `~/Downloads`):
   ```bash
   install -d -m 700 ~/.config/zerknij/google
   install -m 600 ~/Pobrane/client_secret_<id-klienta>.json ~/.config/zerknij/google/client-work.json
   ```
3. **`config.yaml`:** dopisz z `config.example.yaml` sekcje `google`, `calendar`, `chat` i `tasks`. `google.accounts.work.email` to adres konta, na które się logujesz. `tasks.lists` to `all` albo tytuły list dokładnie jak w Google Tasks.
4. **Logowanie** (na każdej maszynie, po kroku 3, bo polecenie czyta adres z configu):
   ```bash
   uv run zerknij auth google --account work
   ```
   Otwiera przeglądarkę. Wybierz konto służbowe i **zaznacz wszystkie uprawnienia** na ekranie zgody. Na końcu karta pokazuje „Zerknij: zgoda zapisana”, a terminal ścieżkę tokenu (`~/.config/zerknij/google/token-work.json`, 0600). Przy częściowej zgodzie albo innym koncie nic nie jest zapisywane, a komunikat mówi, co zrobić.
5. **Restart i kontrola:**
   ```bash
   systemctl --user restart zerknij
   uv run zerknij doctor                    # ✔ także przy google (work), kalendarz, chat, tasks
   uv run zerknij watch chat calendar tasks
   ```
6. **Aktualizacja do wersji z wyciszonymi przestrzeniami Chat** (na każdej maszynie): temat `chat` pomija przestrzenie wyciszone w Google Chat (`spaceNotificationSetting`), co wymaga nowego zakresu `chat.users.spacesettings`. Po aktualizacji uruchom `uv run zerknij auth google --account work` i zaznacz wszystkie uprawnienia. Do tego czasu temat `chat` ma błąd „token bez wymaganych uprawnień, uruchom zerknij auth google --account work”. Potem `uv run zerknij action source.refresh '{"topic": "chat"}'` albo restart usługi.

## Chrome (M4)

Temat `messengers` (liczba nieprzeczytanych z tytułów kart Messengera i WhatsAppa, zdarzenie `new_item` przy wzroście), przełączanie na istniejącą kartę we wszystkich akcjach otwierania (`jira.open`, `bitbucket.open`, `chat.open`, `branch.open_ticket`, `branch.open_pr`), akcja `messengers.open` oraz `meet.join` z auto-dołączaniem w Meet. Messenger to karta `https://www.facebook.com/messages/…` (messenger.com nie jest obserwowany).

1. **Rozszerzenie:** `chrome://extensions` → „Tryb dewelopera” (prawy górny róg) → „Załaduj rozpakowane” → katalog `extensions/chrome` z repo tej maszyny (pc30: `~/Desktop/zerknij/daemon/extensions/chrome`; `jdud-Latitude-5420` do przeniesienia, dotąd `~/Pulpit/deskstation-daemon/extensions/chrome`). Katalogi z kropką (np. `.worktrees`) okno wyboru ukrywa: Ctrl+H albo Ctrl+L i wklejenie ścieżki. Identyfikator rozszerzenia „Zerknij” to zawsze `kbghafdjcclncoplmoeejlofdjoljihl` (klucz w `manifest.json`).
2. **Opcje:** przy rozszerzeniu „Szczegóły” → „Opcje rozszerzenia”: Token z `cat ~/.config/zerknij/api_token`, Adres daemona pusty (`ws://127.0.0.1:8765`) albo zgodny z `api.listen` → „Zapisz”.
3. **Config (opcjonalnie):** sekcja `browser` z `config.example.yaml`; bez niej obowiązują wartości domyślne jak w przykładzie. `browser.meet` ustala mikrofon i kamerę przy auto-dołączaniu (domyślnie oba wyłączone). Po zmianie `systemctl --user restart zerknij`.
4. **Oszczędzanie pamięci:** `chrome://settings/performance` → „Zawsze utrzymuj aktywność tych witryn” → dodaj `facebook.com` i `web.whatsapp.com`. Uśpiona karta nie zmienia tytułu, więc licznik by zastygł.
5. **Kontrola:**
   ```bash
   uv run zerknij doctor            # ✔ rozszerzenie chrome: połączone, wersja 0.1.0
   uv run zerknij state messengers
   ```

Po `git pull` ze zmianami w `extensions/chrome`: ikona odświeżania przy „Zerknij” w `chrome://extensions`. Licznik pokazuje spadek (np. po przeczytaniu) z opóźnieniem ok. 5 s, a wzrost od razu, więc migający tytuł karty z nową wiadomością nie zmienia tematu.

## Thunderbird (M5)

Temat `mail` (nieprzeczytane z Odebranych czterech skrzynek w Thunderbirdzie, zdarzenia `new_item`) i akcja `mail.open`. Dane zbiera rozszerzenie Thunderbirda i wysyła je do daemona, więc Thunderbird musi działać: bez niego `mail` jest `stale`. Każda maszyna ma własne konta w Thunderbirdzie, własną instalację rozszerzenia (z tokenem tej maszyny) i własną sekcję `mail` w configu. Nazwy menu poniżej są z angielskiego interfejsu Thunderbirda.

1. **Konta w Thunderbirdzie** (każda maszyna osobno):
   - Gmail służbowy i prywatny: przez OAuth2 (okno logowania Google). Gdy administrator Workspace wyłączył IMAP albo blokuje aplikację (np. `Error 400: access_not_configured`), konto służbowe wymaga administratora;
   - o2: najpierw na https://poczta.o2.pl „Opcje” → „IMAP/POP” → „Włącz IMAP” (przy logowaniu dwustopniowym utwórz „hasło do programu pocztowego”), potem w Thunderbirdzie IMAP `poczta.o2.pl`, 993, SSL/TLS, SMTP `poczta.o2.pl`, 465, SSL/TLS;
   - Outlook.com: najpierw w Outlooku w przeglądarce „Settings → Mail → Forwarding and IMAP → Let devices and apps use IMAP” → „Save”, potem w Thunderbirdzie IMAP `outlook.office365.com`, 993, SSL/TLS, uwierzytelnianie OAuth2.
2. **Szybkie odświeżanie przeczytanych w Gmailu**, dla każdego konta Gmail. Bez tego przeczytanie maila w Gmailu webowym może dotrzeć do Thunderbirda (i do daemona) po godzinach.
   - „Account Settings → Server Settings” → „Check for new messages every 1 minutes”, zaznaczone „Allow immediate server notifications when new messages arrive”;
   - „Settings → General → Config Editor…” → wyszukaj `mail.server.server*.hostname` (edytor filtruje tylko po nazwie preferencji, gwiazdka działa jako wieloznacznik; wyszukanie `imap.gmail.com` nic nie znajdzie i proponuje utworzenie zbędnego wpisu) i odczytaj N z wierszy o wartości `imap.gmail.com`;
   - dla każdego takiego N wyszukaj `mail.server.serverN.use_condstore` i `mail.server.serverN.force_select_imap` i ustaw je na `true` (brakujący wpis dodaj jako Boolean przyciskiem +);
   - restart Thunderbirda.
3. **Spakowanie i instalacja rozszerzenia** (z katalogu repo tej maszyny). Przed spakowaniem `git status --short --ignored extensions/thunderbird` ma nic nie wypisać (ukryte pliki z podkatalogów, np. kopie robocze edytora, trafiłyby do XPI):
   ```bash
   mkdir -p dist
   (cd extensions/thunderbird && python3 -m zipfile -c ../../dist/zerknij-thunderbird.xpi *)
   cp dist/zerknij-thunderbird.xpi "$(xdg-user-dir DOWNLOAD)/"
   ```
   W Thunderbirdzie „Add-ons and Themes” → zębatka → „Install Add-on From File…” → `zerknij-thunderbird.xpi` z katalogu pobranych → „Add”. Rozszerzenie zostaje po restarcie Thunderbirda. Aktualizacja: spakuj i zainstaluj tak samo, bez odinstalowywania (odinstalowanie kasuje token z opcji).
4. **Token w opcjach rozszerzenia:** „Add-ons and Themes” → Zerknij → opcje: „Adres daemona” `ws://127.0.0.1:8765` (zmień tylko przy innym `api.listen`) i „Token API”, czyli zawartość `~/.config/zerknij/api_token` (`cat ~/.config/zerknij/api_token`), potem „Zapisz”.
5. **`config.yaml`:** dopisz z `config.example.yaml` sekcję `mail` z adresami i etykietami swoich kont (adres jak w Thunderbirdzie, wielkość liter bez znaczenia), potem `systemctl --user restart zerknij`.
6. **Autostart Thunderbirda w tle** (polecenie nie nadpisuje istniejącego pliku). `--headless` uruchamia Thunderbirda bez okna: konta się synchronizują, a rozszerzenie łączy z daemonem. `Exec=thunderbird --headless` działa dla pakietu deb i dla snapa (`/snap/bin` jest w `PATH` sesji). Istniejący plik bez `--headless`: `sed -i 's/^Exec=thunderbird$/Exec=thunderbird --headless/' ~/.config/autostart/thunderbird.desktop`.
   ```bash
   mkdir -p ~/.config/autostart
   (set -C; cat > ~/.config/autostart/thunderbird.desktop) <<'EOF'
   [Desktop Entry]
   Type=Application
   Name=Thunderbird
   Exec=thunderbird --headless
   X-GNOME-Autostart-enabled=true
   EOF
   ```
7. **Kontrola:**
   ```bash
   uv run zerknij doctor                    # ✔ rozszerzenie thunderbird: połączone, wersja 0.1.0
   uv run zerknij state mail                # konta z mail.accounts
   ```

## Pulpit (M7)

Tematy `media` (odtwarzacz) i `mic` (mikrofon), akcje `media.*`, `mic.*`, `session.lock` (blokada ekranu jak Super+L) i `macro.run`, temat `macros` z makrami z configu i wbudowanymi (`standup` z etykietą „Podsumowanie wczoraj”, `branch.open_ticket`; akcja `branch.open_pr` nie ma makra) oraz zdarzenie `macro.finished`. Każda maszyna ma własne sekcje `standup` i `macros` w `config.yaml`. Dopisz je dopiero wtedy, gdy usługa działa z kodem M7 (`uv run zerknij install-service`): starszy kod odrzuca nieznane klucze, a usługa zostaje `failed`.

### Media

Temat `media` czyta odtwarzacz przez MPRIS na szynie sesji (stan, tytuł, wykonawca, album, okładka) i reaguje na jego zmiany. Domyślnie to Spotify; inny odtwarzacz ustawia sekcja `media` (nazwa MPRIS bez `org.mpris.MediaPlayer2.`):

```yaml
media:
  player: spotify
```

Gdy odtwarzacz nie działa, temat ma `available: false`, a akcje `media.play_pause`, `media.next` i `media.previous` kończą się `unavailable`.

### Mikrofon

Temat `mic` (`muted`, `source`) dotyczy domyślnego źródła dźwięku i nie ma konfiguracji. Daemon trzyma `pactl subscribe`, a stan czyta przez `pactl` (PulseAudio albo PipeWire z `pipewire-pulse`). Akcje: `mic.toggle_mute` i `mic.set_mute '{"muted": true}'`.

### Makra

Makro z configu to lista kroków wykonywanych po kolei. Każdy krok to mapa z jednym kluczem (`launch`, `browser.tab_group`, `browser.tabs`, `terminal`, `action` albo `wait`), a w niej pola kroku oraz opcjonalnie `continue_on_error` (domyślnie `false`: błąd kroku zatrzymuje makro) i `timeout_s` (domyślnie 30 s, dla `wait` `seconds` + 5 s, najwyżej 600 s). Startup z `config.example.yaml`:

```yaml
macros:
  - id: startup
    label: Startup
    steps:
      - browser.tabs:
          tabs:
            - https://www.facebook.com/messages/
            - {url: "https://mail.google.com/mail/u/?authuser=jakub.dudek@wfirma.pl", title: jakub.dudek@wfirma.pl}
            - {url: "https://mail.google.com/mail/u/?authuser=kubadudek1234@gmail.com", title: kubadudek1234@gmail.com}
            - https://poczta.o2.pl/
            - https://web.whatsapp.com/
            - https://outlook.cloud.microsoft/mail/
            - https://tasks.google.com/?authuser=jakub.dudek@wfirma.pl
      - launch: {argv: [discord], skip_if_running: Discord}
      - launch: {argv: [spotify, --audio-api=pulseaudio], skip_if_running: spotify}
      - launch: {argv: [keepass2], skip_if_running: cli}
      - terminal:
          tabs:
            - {cwd: /var/www/wfirma.pl}
            - {cwd: /var/www/wfirma.pl, command: claude}
```

- **`browser.tab_group`:** grupa kart w Chrome przez rozszerzenie z M4. Karty, które już są otwarte, trafiają do grupy bez dublowania. Bez połączonego rozszerzenia daemon uruchamia Chrome i czeka na połączenie.
- **`browser.tabs`:** karty w Chrome bez grupy, przez rozszerzenie z M4. `tabs` to lista 1–20 elementów: sam adres http(s) albo mapa `{url, title}`, gdzie opcjonalny `title` (1–200 znaków) to fragment tytułu karty, porównywany bez rozróżniania wielkości liter. Karta pasuje do elementu, gdy jej adres zaczyna się od pochodzenia i ścieżki adresu elementu (zapytanie, np. `?authuser=`, się nie liczy), a przy `title` także jej tytuł zawiera `title`. Pasująca karta zostaje tam, gdzie jest (w swoim oknie i ewentualnej grupie, bez przenoszenia). Brakująca otwiera się w tle w ostatnio aktywnym oknie (bez okien w nowym oknie). Jedna karta liczy się dla jednego elementu, a z kilku pasujących wygrywa ostatnio używana. Na końcu karta pierwszego elementu staje się aktywna. Powtórzone makro niczego nie dubluje. W odróżnieniu od `browser.tab_group` krok nie tworzy grupy: zapisanych i zamkniętych grup rozszerzenie nie widzi, więc `browser.tab_group` zakładał wtedy drugą grupę o tej samej nazwie. `title` rozróżnia konta Gmail w jednym profilu: po przekierowaniu oba mają adres `https://mail.google.com/mail/u/<numer>/…`, a różni je tylko adres e-mail w tytule karty. Karta w trakcie ładowania może jeszcze nie mieć e-maila w tytule, więc Startup powtórzony od razu po pierwszym może dołożyć drugą kartę tego samego konta Gmail. Bez połączonego rozszerzenia daemon uruchamia Chrome z pierwszym adresem i czeka na połączenie; tej karty rozszerzenie już nie dubluje. Komendę `open_tabs` zna rozszerzenie z tej wersji repo: po `git pull` odśwież je w `chrome://extensions`, inaczej krok kończy się błędem `failed`.
- **`launch`:** `argv` to lista (bez parsowania powłoki), ale program startuje przez powłokę logowania (`bash -lc`), więc `PATH` jest taki jak w terminalu. Dlatego `spotify` ze snapa działa bez pełnej ścieżki, choć usługa nie ma `/snap/bin` w swoim `PATH`. Aplikacja startuje we własnym scope systemd i przeżywa restart oraz zatrzymanie daemona. Opcjonalne `env` dopisuje zmienne środowiskowe.
- **`skip_if_running`:** nazwa procesu (`pgrep -x`), najwyżej 15 znaków, bo jądro obcina nazwę procesu do 15 znaków. Gdy proces o tej nazwie działa, krok jest pominięty (`skipped: true`). Nazwa procesu bywa inna niż nazwa programu: KeePass2 działa pod Mono jako `cli`. `doctor` sprawdza nazwę przy działającej aplikacji (pozycja `makro <id>`), a programy z `argv` w powłoce logowania z `PATH` usługi (`systemctl --user show-environment`).
- **`terminal`:** jedno nowe okno GNOME Terminal z kartami (`cwd` i opcjonalne `command`, jedna linia). Karta z `command` uruchamia go w `bash -ic` (z `.bashrc`, np. nvm), a po jego zakończeniu zostaje powłoka. Każda karta dostaje w środowisku znacznik `ZERKNIJ_TAB=<makro>/<krok>/<karta>`. Przy powtórzeniu makra daemon szuka znaczników w powłokach kart i otwiera w nowym oknie tylko brakujące karty: zamknięta karta wraca przy następnym Startupie, a otwarte się nie dublują. Gdy są wszystkie, krok jest pominięty. Liczy się tylko powłoka karty (proces, którego rodzicem jest GNOME Terminal). Program uruchomiony w karcie dziedziczy znacznik, ale gdy przeżyje zamkniętą kartę (np. serwer z `npm run dev &`), nie blokuje jej przywrócenia. Karta otwarta ręcznie nie ma znacznika, więc się nie liczy. Po otwarciu kart krok czeka do 5 s, aż ich powłoki pojawią się w systemie, więc makro powtórzone zaraz po pierwszym niczego nie dubluje. Karta dziedziczy środowisko usługi, a nie terminala, z którego wywołano akcję (np. `PATH` usługi bez `/snap/bin`). Programy dopisywane do `PATH` w `.bashrc` (np. `claude` przez nvm) są dostępne, bo powłoka karty czyta `.bashrc`.
- **`action`:** akcja daemona, np. `{action: {name: source.refresh, params: {topic: jira}}}`.
- **`wait`:** przerwa, np. `{wait: {seconds: 2}}`.

Makro działa niezależnie od klienta, który je wywołał: rozłączenie nie przerywa makra. Naraz działa jedna instancja danego makra, drugie wywołanie dostaje `busy`. Przed każdym krokiem daemon sprawdza stan sesji: blokada ekranu (albo wylogowanie) zatrzymuje makro przy następnym kroku z błędem `locked`, także przy `continue_on_error`. Wynik ostatniego uruchomienia (`last_run`) jest w temacie `macros` i zostaje po restarcie daemona.

### Macro board

Ekran Makra pokazuje trzy ulubione makra jako wiersze stanu i kafel „Wszystkie”, który otwiera pełnoekranowy popup z siatką ikon wszystkich makr. Wygląd i ulubione ustawia config; bez nich ekran działa (ikona błyskawicy w kolorze makr, ulubione to pierwsze trzy makra). Ekran pokazuje tylko pierwsze 24 makra (ulubione i „Wszystkie”); ulubione na pozycji powyżej 24 nie pojawi się na ekranie.

- **`icon`:** opcjonalna nazwa ikony makra z configu, jedna z 53 nazw z listy poniżej (glify z https://fonts.google.com/icons). Nazwa spoza listy to błąd configu.
- **`color`:** opcjonalny kolor makra, ten sam zestaw co kolory grupy kart Chrome: `grey`, `blue`, `red`, `yellow`, `green`, `pink`, `purple`, `cyan`, `orange`.
- **`macro_board.favorites`:** lista id makr pokazywanych jako ulubione, najwyżej 3, w podanej kolejności. Id to id makra z `macros` albo makro wbudowane (`standup`, `branch.open_ticket`). Powtórzone albo nieznane id to błąd configu. Makro wbudowane bez swojej sekcji (`standup` bez sekcji `standup`, `branch.open_ticket` bez sekcji `jira`) jest po prostu pomijane, więc jedna lista działa na obu maszynach. Bez sekcji `macro_board` ulubione to pierwsze trzy makra (w kolejności: makra z configu, `standup`, `branch.open_ticket`). Jawna pusta lista (`favorites: []`) zostawia sam kafel „Wszystkie”.
- Makra wbudowane mają stały wygląd: `standup` (`record_voice_over`, `purple`) i `branch.open_ticket` (`confirmation_number`, `blue`).

Ikony (53): `mail`, `chat`, `forum`, `sms`, `event`, `schedule`, `videocam`, `music_note`, `mic`, `lock`, `task_alt`, `refresh`, `open_in_new`, `bolt`, `rocket_launch`, `record_voice_over`, `confirmation_number`, `merge`, `smart_toy`, `sync`, `history`, `apps`, `language`, `link`, `home`, `work`, `code`, `terminal`, `folder`, `description`, `bug_report`, `build`, `settings`, `search`, `cloud`, `database`, `dns`, `shopping_cart`, `payments`, `receipt_long`, `account_balance`, `school`, `star`, `favorite`, `bookmark`, `calendar_month`, `call`, `groups`, `person`, `photo_camera`, `monitoring`, `dashboard`, `map`.

Makro-link to zwykłe makro z jednym krokiem `browser.tabs` (karta jest przełączana, a gdy jej nie ma, otwierana):

```yaml
macro_board:
  favorites: [startup, lock, standup]
macros:
  - id: jira
    label: Jira
    icon: confirmation_number
    color: blue
    steps:
      - browser.tabs:
          tabs:
            - https://wfirma.atlassian.net/jira/your-work
```

`doctor` (pozycja `ulubione makra`) podaje, które ulubione daemon opublikuje, i które pominął (np. `pominięte: standup (brak sekcji standup)`).

### Standup

Makro wbudowane `standup` składa listę na standup: „Zrobione” (Twoje tickety, teraz albo wcześniej przypisane do Ciebie, przesunięte z `from_status` do `to_status` od początku poprzedniego dnia roboczego z `workdays`), „W toku” (Twoje tickety w `from_status`) i „Pushe” (Twoje commity na gałęziach zdalnych repo z `repos`, po `git fetch`). Sekcja `standup` z `config.example.yaml`:

```yaml
standup:
  repos: [/var/www/wfirma.pl]
  author_email: jakub.dudek@wfirma.pl
  from_status: In Dev
  to_status: To Test
  exclude_branches: ["origin/HEAD", "origin/master", "origin/main", "origin/develop", "origin/stable*", "origin/release*"]
  workdays: [mon, tue, wed, thu, fri]
```

- `author_email` to adres autora commitów (`git config user.email` w repo).
- Nazwy statusów dokładnie jak w Jirze. Bez sekcji `jira` sekcje Jiry są puste, a w wyniku jest ostrzeżenie.
- `exclude_branches` to wzorce gałęzi zdalnych (jak w `git log --exclude`), których commity nie trafiają do „Pushe”.
- Błąd Jiry albo `git fetch` nie przerywa standupu: wynik jest częściowy, a komunikat trafia do `warnings` i do sekcji „Uwagi:” na końcu tekstu.

`doctor` (pozycja `standup`) sprawdza, czy każde repo jest repozytorium git, czy każdy wzorzec `exclude_branches` pasuje do jakiejś gałęzi zdalnej i czy statusy istnieją w Jirze. Gałęzie spoza wzorców bez klucza ticketu (np. `hotfix-abc`) podaje jako uwagę (liczba i do 10 przykładów): to mogą być gałęzie główne, które warto dopisać do `exclude_branches`. `doctor` nie robi `git fetch`, więc gałęzie zdalne są takie jak po ostatnim pobraniu.

### Kontrola

```bash
systemctl --user restart zerknij
uv run zerknij doctor          # ✔ media (spotify), mic, makro startup, ulubione makra, standup
uv run zerknij watch media mic macros
```

## Statystyki komputera

Temat `system` (ekran „Komputer”): obciążenie CPU, RAM ze swapem, temperatura CPU, ruch sieciowy, zajętość dysku `/` i top 3 procesy według CPU i RAM, odczyt co 2 s z `/proc` i `/sys`, wykresy z ostatnich 2 minut. Nic do konfiguracji: temat jest zawsze włączony i nie ma sekcji w `config.yaml`. Historia żyje tylko w pamięci, więc po restarcie usługi wykresy zaczynają od pustych.

`doctor` (pozycja „statystyki komputera”) pokazuje wybrany czujnik temperatury, interfejsy sieci liczone do ruchu (tylko fizyczne, bez `lo`, mostków, `veth`, VPN i sieci minikube) i zajętość dysku `/`.

Obsługiwane czujniki (tylko temperatura pakietu CPU, w tej kolejności):
1. `coretemp` „Package id 0” (Intel);
2. `k10temp` „Tdie”, a bez niego „Tctl” (AMD);
3. `zenpower` „Tdie”, a bez niego „Tctl” (AMD, moduł spoza jądra);
4. strefa `x86_pkg_temp` z `/sys/class/thermal`.

Innych układów (np. `dell_smm`, którego odczyt potrafi na chwilę zatrzymać system) daemon nie czyta. „brak czujnika” w `doctor` (i brak wykresu temperatury) zwykle oznacza, że moduł `coretemp` albo `k10temp` nie jest załadowany (`lsmod | grep -E 'coretemp|k10temp'`).

Jednostki na ekranie to potęgi 1024 (`kB`, `MB`, `GB`, `TB`), jak w `df -h` i `free -h`: 32 GiB RAM to „32,0 GB”.

## Discord

Temat `discord` (kafel „Czaty” na ekranie Komunikacja, razem z Google Chat): rozmowy aplikacji Discord (snap) z nadawcą, tekstem ostatniej wiadomości i liczbą nieprzeczytanych, plus akcja `discord.open` (dotknięcie wiersza wyciąga okno Discorda). Daemon podsłuchuje szynę sesji w trybie monitora (powiadomienia Discorda, ich zamknięcie po przeczytaniu i licznik z ikony aplikacji), bez tokena i bez API Discorda. Sekcja w `config.yaml` (bez niej temat jest `disabled`, a akcja kończy się `unavailable`):

```yaml
discord:
  command: [discord]   # argv akcji discord.open, przez bash -lc jak kroki launch makr
```

Dopisz ją dopiero wtedy, gdy usługa działa z kodem tego etapu (`uv run zerknij install-service`): starszy kod odrzuca nieznane klucze.

Powiadomienia muszą być włączone w ustawieniach Discorda (Powiadomienia → powiadomienia na pulpicie). Discord wysyła je tylko wtedy, gdy jego okno nie jest aktywne i gdy nie ma statusu „Nie przeszkadzać”, więc wiadomości czytane na bieżąco w otwartym oknie nie trafiają na ekran. Licznik nieprzeczytanych bierze się z ikony aplikacji i spada po przeczytaniu.

`doctor` (pozycja „Discord”, tylko z sekcją `discord`) pokazuje:
- ✔ „Discord uruchomiony” albo ✔ „Discord nie działa”;
- ✘ „odmowa monitora szyny DBus (…)”, gdy szyna sesji nie pozwala na monitor;
- ✘ „brak szyny sesji DBus”, gdy `doctor` nie widzi szyny sesji.

Lista rozmów żyje tylko w pamięci: po restarcie usługi (albo daemona po błędzie szyny) jest pusta do następnej wiadomości. Nazwy rozmów, nadawcy i teksty nie trafiają do logów ani komunikatów błędów; logi niosą tylko liczby (np. liczbę połączeń Discorda) i nazwy klas błędów.

## Ekran (display)

Ekran stacji to katalog `display/` wspólnego repo (`~/Desktop/zerknij/display`) (C na LVGL, w przeglądarce przez WebAssembly, 800×480). Daemon serwuje zbudowany plik `index.html` pod `/ui/` (token w adresie, jak każdy endpoint), a `zerknij ui` otwiera go w oknie Chrome. Okładkę utworu ekran pobiera przez daemona (`GET /api/v1/media/art`, tylko przy sesji `active`). Wymagania budowania (cmake, ninja, emsdk 6.0.11) opisuje `README.md` repo display.

1. Zbudowanie ekranu:
   ```bash
   cd ~/Desktop/zerknij/display
   source ~/emsdk/emsdk_env.sh
   emcmake cmake -B build-web -G Ninja -DDS_PLATFORM=web   # tylko za pierwszym razem
   cmake --build build-web -j8                             # wynik: build-web/index.html
   ```
2. W `~/.config/zerknij/config.yaml` katalog ze zbudowanym ekranem:
   ```yaml
   ui:
     dir: ~/Desktop/zerknij/display/build-web
   ```
   Starszy kod daemona odrzuca nieznany klucz `ui` (usługa zostaje `failed`), więc najpierw usługa z kodem ekranu (`uv run zerknij install-service`).
3. Restart usługi:
   ```bash
   systemctl --user restart zerknij
   ```
4. Otwarcie ekranu:
   ```bash
   uv run zerknij ui        # „Otwieram ekran w Chrome”
   ```
   Okno Chrome w trybie aplikacji, 800×480. Token trafia do Chrome przez plik `~/.local/state/zerknij/ui-start.html` (0600) z przekierowaniem, a nie przez argumenty procesu. Po każdym przebudowaniu ekranu wystarczy odświeżyć okno (Ctrl+R); restart usługi nie jest potrzebny.

Ekran przewija się co 15 s (Start, Komunikacja, Praca, Claude, Muzyka, Makra), dotyk wstrzymuje przewijanie na 60 s. Przy blokadzie komputera pokazuje tylko przyciemniony zegar.

### Rozwiązywanie problemów (ekran)

- **404 „Brak klienta ekranu: ustaw ui.dir w config.yaml i zbuduj display”** (w oknie albo z `zerknij ui`, kod 1): brak `ui.dir` w configu albo pliku `<ui.dir>/index.html`. Zbuduj ekran (krok 1), ustaw `ui.dir` (krok 2), zrestartuj usługę.
- **Pusta okładka (kafel zastępczy na ekranie Muzyka):** odtwarzacz nie podaje okładki (`art_url` puste w `uv run zerknij state media`), daemon jej nie pobrał (typ inny niż JPEG albo PNG, w logu `media_art_bad_type`; plik ponad 2 MB; błąd sieci) albo okładka to JPEG progresywny, którego ekran nie dekoduje. Przy blokadzie okładki nie ma celowo.
- **„Brak połączenia z daemonem”:** usługa nie działa (`systemctl --user status zerknij`) albo token w adresie okna jest nieaktualny (np. po usunięciu `api_token`); zamknij okno i uruchom `uv run zerknij ui` ponownie. Po starcie usługi ekran łączy się sam w ciągu kilku sekund.
- **„Brak tokenu: otwórz przez zerknij ui”:** strona otwarta bez tokenu w adresie (np. ręcznie wpisany `http://127.0.0.1:8765/ui/`). Otwórz ekran przez `uv run zerknij ui`.
- **„Nie można uruchomić ekranu”:** przeglądarka nie uruchomiła programu (np. uszkodzony albo niepełny `index.html` w trakcie budowania). Przebuduj ekran i odśwież okno.

## Ekran USB (ESP32-S3)

Płytka Waveshare ESP32-S3-Touch-LCD-7 łączy się z daemonem samym kablem USB, przez natywny port USB płytki (wirtualny port szeregowy `/dev/ttyACM*`, VID:PID `303a:1001`). Daemon szuka portów co 2 s, czeka na powitanie od płytki i dopiero wtedy zaczyna sesję: dane dostaje przez tę samą bramkę co WebSocket, więc przy blokadzie komputera płytka pokazuje tylko przyciemniony zegar. Config: `display_usb: {enabled: true}` w `config.yaml` (domyślnie włączone; przy `false` daemon nie dotyka portów szeregowych). Kod firmware, budowanie i ESP-IDF opisuje `display/README.md` (pc30: `~/Desktop/zerknij/display`; Latitude do przeniesienia, dotąd `~/Pulpit/deskstation-display`).

### Reguła udev (jednorazowo, krok z `sudo`)

Bez reguły ModemManager może sondować nowy port szeregowy i przeszkadzać w uzgodnieniu, a zwykły użytkownik nie ma dostępu do `/dev/ttyACM*`. Utwórz plik `/etc/udev/rules.d/70-zerknij-esp.rules` z jednym wierszem:

```
ATTRS{idVendor}=="303a", ATTRS{idProduct}=="1001", ENV{ID_MM_DEVICE_IGNORE}="1", TAG+="uaccess"
```

Potem wczytaj reguły i wywołaj je dla już wpiętych urządzeń:

```bash
sudo udevadm control --reload-rules && sudo udevadm trigger
```

`ID_MM_DEVICE_IGNORE` każe ModemManagerowi ignorować płytkę, a `uaccess` daje zalogowanemu użytkownikowi dostęp do portu bez grupy `dialout` i bez ponownego logowania. Grupa `dialout` (`sudo usermod -aG dialout $USER`, po czym ponowne zalogowanie) zostaje drogą zapasową. Po wczytaniu reguły wypnij i wpnij kabel płytki.

Plik z regułą sprzed zmiany nazwy, `70-deskstation-esp.rules`, działa dalej bez zmian: `doctor` czyta treść reguł, a nie nazwy plików.

### Wgrywanie firmware

Port może mieć otwarty tylko jeden program, a daemon po uzgodnieniu otwiera go na wyłączność. Dlatego firmware wgrywa się przy zatrzymanej usłudze:

```bash
cd <repo display>                     # pc30: ~/Desktop/zerknij/display (Latitude do przeniesienia, dotąd ~/Pulpit/deskstation-display)
. ~/esp/esp-idf/export.sh
idf.py -C firmware -B firmware/build set-target esp32s3   # tylko pierwszy raz (sdkconfig, komponenty z rejestru)
cmake --build firmware/build -j8      # zbuduj najpierw: sam flash przebudowałby firmware na wszystkich rdzeniach
ls /dev/ttyACM*                       # port płytki
systemctl --user stop zerknij
idf.py -C firmware -B firmware/build -p /dev/ttyACM0 flash
systemctl --user start zerknij
```

Po starcie usługi płytka łączy się sama (zwykle w ciągu kilkunastu sekund). Jeśli wgrywanie nie złapie płytki (np. pierwsze wgranie na płytkę z innym firmware, widoczną w `lsusb` jako inne urządzenie niż `303a:1001`): przytrzymaj BOOT, naciśnij RST, puść BOOT i ponów `flash`. Po takim wgraniu płytka zostaje w bootloaderze, więc na koniec naciśnij samo RST.

### Kontrola

```bash
uv run zerknij doctor             # „ekran USB: …” i „ekran USB: ModemManager: …”
uv run zerknij state health       # health.display_usb: state, port, firmware, since, problem
```

Linia „ekran USB” to: wyłączony, brak podłączonej płytki, podłączony (port, wersja firmware, godzina połączenia) albo przeszkoda (brak dostępu do portu, niezgodna wersja łącza). Linia „ekran USB: ModemManager” jest ✔, gdy ModemManager nie działa albo reguła udev z `ID_MM_DEVICE_IGNORE` dla `303a` jest obecna.

### Rozwiązywanie problemów (ekran USB)

- **„Brak połączenia z daemonem” na płytce:** sprawdź `systemctl --user status zerknij` i `uv run zerknij doctor`. Płytka sama ponawia powitania, a daemon po nieudanym uzgodnieniu próbuje portu jeszcze po 5, 10, 30 i 60 s. Po zatrzymaniu daemona (`stop`) napis pojawia się od razu, po zabiciu procesu do ok. 6 s. Jeśli nic nie pomaga: przepnij kabel (nowe wpięcie zeruje liczniki prób) albo naciśnij RST na płytce.
- **`doctor`: ✘ „brak dostępu do portu /dev/ttyACM…”:** brak reguły udev z `uaccess` (patrz wyżej) albo użytkownika w grupie `dialout`. Po wczytaniu reguły wypnij i wpnij kabel; `doctor` zgłasza ten stan z `health` usługi, nie z własnego otwarcia portu.
- **`doctor`: ✘ „ModemManager może sondować płytkę”:** ModemManager działa, a reguły udev z `ID_MM_DEVICE_IGNORE` nie ma. Dodaj ją (patrz wyżej).
- **`doctor`: ✘ „płytka z niezgodną wersją łącza”:** firmware na płytce mówi inną wersją łącza niż daemon. Wgraj aktualny firmware (wyżej).
- **„Port zajęty” albo „Could not open /dev/ttyACM0” przy wgrywaniu:** usługa nadal trzyma port. `systemctl --user stop zerknij` i ponów `idf.py … flash`. Jeśli port jest zajęty mimo zatrzymanej usługi: `fuser /dev/ttyACM0` (inny program, np. monitor szeregowy).
- **Logi łącza:** `journalctl --user -u zerknij | grep usb_display`. Zdarzenia łącza mają tylko stałe pola (zdarzenie, port, kody, liczby), nigdy treści ramek.
- **Druga płytka albo druga sesja:** płytka dostaje odpowiedź `busy` (zamknięcie z kodem 4002), gdy inna jest już połączona.

## Na co dzień

| Co | Polecenie |
|---|---|
| logi | `journalctl --user -u zerknij -f` |
| podgląd strumienia | `uv run zerknij watch` albo `uv run zerknij watch session clock` |
| zrzut stanu | `uv run zerknij state` albo `uv run zerknij state weather` |
| odświeżenie tematu | `uv run zerknij action source.refresh '{"topic": "weather"}'` |
| restart po zmianie configu | `systemctl --user restart zerknij` |
| repo z review spoza `bitbucket.repos` | `uv run zerknij doctor --discover-repos` |
| otwarcie ticketu w Chrome | `uv run zerknij action jira.open '{"key": "DEMO-101"}'` |
| ticket z bieżącej gałęzi `dev_repo` | `uv run zerknij action branch.open_ticket` |
| liczniki komunikatorów | `uv run zerknij state messengers` |
| karta Messengera albo WhatsAppa | `uv run zerknij action messengers.open '{"app": "messenger"}'` |
| dołączenie do spotkania | `uv run zerknij action meet.join '{"event_id": "<id ze state calendar>"}'` |
| nieprzeczytane maile | `uv run zerknij state mail` |
| otwarcie maila w webmailu | `uv run zerknij action mail.open '{"id": "<id ze state mail>"}'` |
| spakowanie rozszerzenia Thunderbirda | `mkdir -p dist && (cd extensions/thunderbird && python3 -m zipfile -c ../../dist/zerknij-thunderbird.xpi *)` |
| Startup (makro z configu) | `uv run zerknij action macro.run '{"id": "startup"}'` |
| blokada ekranu (jak Super+L) | `uv run zerknij action session.lock` |
| tekst standupu | `uv run zerknij action macro.run '{"id": "standup"}' \| python3 -c 'import json,sys; print(json.load(sys.stdin)["result"]["text"])'` |
| odtwarzanie i pauza | `uv run zerknij action media.play_pause` |
| wyciszenie mikrofonu | `uv run zerknij action mic.toggle_mute` |
| ekran w oknie Chrome 800×480 | `uv run zerknij ui` |
| stan płytki USB i ModemManagera | `uv run zerknij doctor` (linie „ekran USB”) |

## Pliki

| Ścieżka | Zawartość | Tryb |
|---|---|---|
| `~/.config/zerknij/config.yaml` | konfiguracja (wzór: `config.example.yaml`) | 0644 |
| `~/.config/zerknij/api_token` | token API, generowany przy pierwszym starcie | 0600 |
| `~/.config/zerknij/secrets.yaml` | tokeny Atlassian (Jira, Bitbucket), zakładany ręcznie | 0600 |
| `~/.config/zerknij/google/client-{work,private}.json` | plik klienta OAuth (Desktop app) z konsoli Google Cloud, zakładany ręcznie | 0600 |
| `~/.config/zerknij/google/token-{work,private}.json` | token konta Google (z refresh tokenem), zapisywany przez `zerknij auth google` | 0600 |
| `~/.local/state/zerknij/state.db` | SQLite: ostatni dobry stan tematów, zbiory widzianych ID | 0600 |
| `~/.local/state/zerknij/ui-start.html` | przekierowanie z tokenem dla okna ekranu (z `zerknij ui`) | 0600 |
| `~/.config/systemd/user/zerknij.service` | unit usługi (z `install-service`) | 0644 |
| `~/.config/zerknij/claude-hook.sh` | skrypt hooków Claude Code (z `claude-hooks install`) | 0700 |
| `~/.claude/settings.json.bak-<czas>` | kopia `settings.json` sprzed każdej zmiany przez `claude-hooks` | tryb oryginału |
| ustawienia rozszerzenia Chrome (token, adres daemona) | w profilu Chrome (`chrome.storage.local`), usuwane razem z rozszerzeniem | — |
| `~/.config/autostart/thunderbird.desktop` | autostart Thunderbirda w GNOME, zakładany ręcznie | 0644 |
| `/etc/udev/rules.d/70-zerknij-esp.rules` (wcześniej `70-deskstation-esp.rules`) | reguła udev płytki ekranu USB (ModemManager ignoruje, `uaccess`), zakładana z `sudo` | 0644 |

## Rozwiązywanie problemów

- **`session.state` zostaje `unknown`:** `zerknij doctor` pokaże, które źródło blokady nie działa. Pozycje `blokada: logind` i `blokada: GNOME ScreenSaver` sprawdzają szyny w środowisku terminala, a pozycja `API daemona` (`wykrywanie blokady: logind=…, gnome=…`) w samej usłudze. `gnome=unavailable` tylko tam znaczy, że usługa nie ma szyny sesji (`DBUS_SESSION_BUS_ADDRESS` w środowisku usługi: `systemctl --user show-environment`).
- **`token API: … ma uprawnienia 644`:** `chmod 600 ~/.config/zerknij/api_token`, potem `systemctl --user restart zerknij`.
- **Błąd konfiguracji przy starcie:** komunikat wskazuje klucz, np. `weather.latitude: Input should be less than or equal to 90`. Nieznane klucze są błędem celowo, żeby literówka nie przeszła po cichu. Po takim błędzie (i po błędzie pliku tokenu) usługa nie jest ponawiana i zostaje `failed`. Po poprawce: `systemctl --user restart zerknij`.
- **`state_db_corrupt` w logu:** uszkodzona baza stanu została odłożona jako `~/.local/state/zerknij/state.db.corrupt-<czas>` i założona od nowa. Daemon działa dalej. Stare kopie nie są sprzątane, można je usunąć ręcznie.
- **`secrets.yaml ma uprawnienia 644`:** `chmod 600 ~/.config/zerknij/secrets.yaml`, potem `systemctl --user restart zerknij`. Do tego czasu usługa zostaje `failed` (błąd sekretów, tak jak błąd configu, nie jest ponawiany).
- **Nieznane nazwy statusów Jiry (`error.kind = "config"` w temacie `jira`, ✘ `Jira: statusy` w `doctor`):** `jira.statuses` musi zawierać nazwy dokładnie jak w Jirze, ze spacjami i wielkością liter. Komunikat podaje nieznane nazwy i najbliższe istniejące, np. `"ToDev" (najbliższe: "To Dev")`. Po poprawce `systemctl --user restart zerknij`.
- **`HTTP 401` w Jirze przy tokenie z zakresami:** token z zakresami działa tylko przez bramkę; ustaw `jira.api_base: https://api.atlassian.com/ex/jira/<cloudId>` (dla wfirma `96696ad9-9908-44b8-9aa6-01b3952ff26d`) i zrestartuj usługę.
- **PR-y z repo, którego nie ma w `bitbucket.repos`, nie są widoczne:** `uv run zerknij doctor --discover-repos` wypisuje repo z Twoim review z ostatnich 30 dni spoza configu; dopisz je do `bitbucket.repos` i zrestartuj usługę.
- **`invalid_grant` albo „token unieważniony” w temacie Google:** Google odrzucił refresh token (np. odebrany dostęp na https://myaccount.google.com/permissions albo zmiana hasła). Uruchom `uv run zerknij auth google --account work`. W projekcie External w trybie „Testing” token traci ważność po 7 dniach; wtedy opublikuj aplikację (https://console.cloud.google.com/auth/audience → „Publish app”) i zaloguj się ponownie.
- **`Google Chat: HTTP 404 (brak konfiguracji Chat App …)`:** skonfiguruj Chat App (krok 1 w „Google (M3)”). Ten błąd (`error.kind = "config"`) zatrzymuje temat `chat` do restartu, więc potem `systemctl --user restart zerknij`.
- **Google odrzuca zakres `chat.users.spacesettings` przy `auth google`:** dopisz go na ekranie zgody OAuth projektu (https://console.cloud.google.com/auth/scopes → „Add or remove scopes”, wpisz `https://www.googleapis.com/auth/chat.users.spacesettings`), zapisz i zaloguj się od nowa.
- **`HTTP 403 (API wyłączone w projekcie Google Cloud …)`:** włącz brakujące API (Calendar, Chat albo Tasks) w projekcie klienta OAuth (krok 1 w „Google (M3)”). Zmiana w konsoli działa po kilku minutach.
- **Logowanie albo API zablokowane przez administratora Workspace** (np. „Dostęp zablokowany” na ekranie zgody): administrator musi dopuścić aplikację z ekranu zgody (nazwa `Zerknij`, w instalacjach sprzed zmiany nazwy `Deskstation`; identyfikator klienta OAuth) w konsoli administracyjnej Google Workspace, w ustawieniach dostępu aplikacji innych firm. Potem `auth google` od nowa.
- **✘ `rozszerzenie chrome: niepołączone` w `doctor`:** sprawdź token i adres w opcjach rozszerzenia; błędy w konsoli service workera (link „service worker” przy rozszerzeniu w `chrome://extensions`); zgodę „Dostęp do sieci lokalnej” (`chrome://settings/content/siteDetails?site=chrome-extension%3A%2F%2Fkbghafdjcclncoplmoeejlofdjoljihl`; na pc30 z Chrome 154 nie była potrzebna); na końcu przeładuj rozszerzenie.
- **`messengers` `stale` z `Chrome niepołączony`:** jak wyżej. Po restarcie usługi połączenie wraca w kilka sekund.
- **Licznik 0 mimo liczby w tytule karty:** adres karty po przekierowaniu musi pasować do `browser.watch`, a liczba do `browser.unread_regex`; po zmianie `systemctl --user restart zerknij`.
- **Akcja otwiera nową kartę zamiast przełączyć:** adres karty po przekierowaniu nie zaczyna się od adresu, który otwiera akcja.
- **Okno Chrome nie wychodzi na wierzch, a GNOME pokazuje „Chrome jest gotowy”:** znane ograniczenie Waylanda; karta i tak jest przełączona.
- **`meet.autojoin_failed`:** `reason` to `no_prejoin` (brak ekranu przed dołączeniem), `no_join_button` (brak przycisku dołączenia, np. „Przełącz tutaj” przy rozmowie na innym urządzeniu), `toggle_failed` (nie dało się ustawić mikrofonu albo kamery) albo `no_result` (brak wyniku w 60 s: karta zamknięta, konto niezalogowane w tym profilu Chrome, strona logowania Google). Auto-dołączenie działa tylko w karcie otwartej przez `meet.join`.
- **Dwa wpisy „Zerknij” w `chrome://extensions`** (np. z worktree i z repo): usuń zbędny; usunięcie czyści jego ustawienia, więc w pozostałym sprawdź token.
- **Nowy token działa bez restartu:** daemon wczytuje `token-<konto>.json` ponownie, gdy plik się zmieni. Po `auth google` wystarczy `uv run zerknij action source.refresh '{"topic": "chat"}'` (i tak samo dla `calendar` i `tasks`); bez tego tematy wracają przy następnej próbie (po błędzie `auth` do 15 min).
- **`mail` `stale` z „Thunderbird niepołączony” i ✘ `rozszerzenie thunderbird` w `doctor`:** Thunderbird nie działa, rozszerzenie nie jest zainstalowane, w opcjach jest zły token albo w configu brak sekcji `mail` (daemon nie przyjmuje wtedy połączenia rozszerzenia). Po restarcie usługi rozszerzenie łączy się samo w ciągu 30 s.
- **Thunderbird w tle (`--headless`) a okno Thunderbirda:** przy działającej kopii w tle `thunderbird` nie pokaże okna. Do zmiany kont, opcji rozszerzenia albo ponownego logowania OAuth: `pkill -f 'thunderbird-bin --headless'`, potem `thunderbird`; po skończeniu zamknij okno i uruchom `setsid -f thunderbird --headless` (albo wyloguj się i zaloguj).
- **Thunderbird odrzuca plik rozszerzenia** („Cannot find id for addon” albo plik uszkodzony): archiwum spakowano nie z wnętrza `extensions/thunderbird` (`manifest.json` musi być w korzeniu archiwum). Spakuj poleceniem z kroku 3 w „Thunderbird (M5)”.
- **Liczba nieprzeczytanych inna niż w Gmailu webowym:** Gmail liczy wątki z karty „Główne”, a Thunderbird wiadomości ze wszystkich kategorii w Odebranych. Porównuj z licznikiem folderu Odebrane w Thunderbirdzie.
- **Przeczytany w Gmailu mail długo zostaje na liście:** ustawienia z kroku 2 w „Thunderbird (M5)” dla tego konta.
- **Konta nie ma w `state mail`:** adres w `mail.accounts` jest inny niż w Thunderbirdzie albo Thunderbird nie ma jeszcze folderu Odebrane tego konta (pierwsza synchronizacja).
- **`mail.open` otwiera Gmail innego konta albo pusty wynik wyszukiwania:** konto z `authuser` musi być zalogowane w tym profilu Chrome.
- **`Nie znaleziono programu … w PATH powłoki logowania`** (krok `launch`, także ✘ `… nie ma w PATH powłoki logowania` przy `makro <id>` w `doctor`): programu nie ma w `PATH` powłoki logowania. `doctor` sprawdza program z `PATH` usługi, tak jak uruchomi go `launch`. To samo w terminalu: `env PATH="$(systemctl --user show-environment | sed -n 's/^PATH=//p')" bash -lc 'command -v -- "$1"' bash <program>`. Program dostępny tylko z `.bashrc` (np. z nvm) podaj pełną ścieżką.
- **`nieznana ikona …; dozwolone: …` przy starcie (błąd configu):** `icon` makra nie jest na liście ikon (sekcja „Macro board”). Komunikat podaje dozwolone nazwy. Tak samo `nieznany kolor …`, a przy `macro_board.favorites` błędy `id … powtarza się`, `nieznane makro …` i więcej niż 3 ulubione. Po poprawce `systemctl --user restart zerknij`.
- **Krok `launch` uruchamia drugą kopię działającej aplikacji:** `skip_if_running` nie pasuje do nazwy procesu. Przy działającej aplikacji `uv run zerknij doctor` podpowiada nazwę (✘ `skip_if_running <nazwa>: działa <kandydaci>, popraw nazwę`); popraw ją w `config.yaml` i zrestartuj usługę.
- **Karty terminala się dublują:** liczą się tylko karty otwarte przez makro (znacznik `ZERKNIJ_TAB`). Karta otwarta ręcznie albo przed zmianą kolejności kroków lub kart w makrze nie ma właściwego znacznika; zamknij ją, a następny Startup otworzy kartę ze znacznikiem.
- **Ostrzeżenia standupu** (`warnings`, „Uwagi:” w tekście): `git fetch <repo>: git: kod wyjścia N` zwykle znaczy, że usługa nie ma agenta SSH z kluczem (`SSH_AUTH_SOCK` w `systemctl --user show-environment`). `git fetch` z usługi nie pyta o hasło, więc klucz musi być w agencie (np. w keyringu GNOME po zalogowaniu). Szczegóły w `journalctl --user -u zerknij` (wpis `git_failed`). Ostrzeżenie `Jira: …` to błąd Jiry jak w temacie `jira`: sekcje Jiry są wtedy puste, a reszta działa.
- **`media` z `available: false` mimo działającego odtwarzacza:** `media.player` musi być nazwą MPRIS odtwarzacza. `busctl --user list | grep mpris` pokazuje nazwy (`org.mpris.MediaPlayer2.<player>`); po zmianie `systemctl --user restart zerknij`.

## M6: Claude

Tematy `claude_usage` (limity planu i statystyki z `ccusage`) i `claude_sessions` (stan sesji Claude Code z hooków).

### ccusage i config

1. `ccusage` na każdej maszynie osobno. Na pc30 powinien już być pod `/home/pc30/.nvm/versions/node/v20.20.2/bin/ccusage`. Gdy go brak (albo na innej maszynie), w terminalu z załadowanym nvm:
   ```bash
   npm install -g ccusage
   ```
2. W `~/.config/zerknij/config.yaml` sekcja `claude` ze ścieżkami tej maszyny (`node` i `ccusage`; `which node ccusage` w terminalu z nvm). Pozostałe klucze mają wartości domyślne jak w `config.example.yaml`:
   ```yaml
   claude:
     ccusage_command:
       - /home/pc30/.nvm/versions/node/v20.20.2/bin/node
       - /home/pc30/.nvm/versions/node/v20.20.2/bin/ccusage
   ```
   Potem `systemctl --user restart zerknij`.

Koszt w `stats` (`cost_usd`) to szacunek `ccusage` po cenach API, a nie rozliczenie planu. Limity planu (`session_5h`, `weekly`) daemon czyta z tego samego endpointu co `/usage` w Claude Code, tokenem z `~/.claude/.credentials.json`. Pliku poświadczeń nie zapisuje i tokenu nie odświeża.

### Hooki Claude Code

```bash
uv run zerknij claude-hooks install
```

- Dopisuje do `~/.claude/settings.json` sześć wpisów (`SessionStart`, `UserPromptSubmit`, `Notification`, `PostToolUse`, `Stop`, `SessionEnd`) uruchamiających `~/.config/zerknij/claude-hook.sh`. Inne klucze i cudze hooki zostają.
- Przed każdą zmianą zapisuje kopię `settings.json.bak-<czas>`, identyczną bajtowo z oryginałem.
- Ponowne uruchomienie niczego nie dubluje („już zainstalowane”, bez nowej kopii).
- Plik jest zapisywany na nowo jako JSON z wcięciem 2 spacji, więc jego formatowanie może się zmienić (treść nie).
- Działające sesje Claude Code wczytują zmianę same, bez restartu.

Sprawdzenie: w sesji Claude Code `/hooks` pokazuje nowe wpisy, a `uv run zerknij doctor` ma ✔ przy `claude: hooki`.

`uv run zerknij claude-hooks uninstall` usuwa tylko wpisy Zerknij (też z kopią). Skrypt `claude-hook.sh` zostaje.

### Rozwiązywanie problemów (M6)

- **„Token Claude Code wygasł, uruchom Claude Code”:** Claude Code odświeża token sam przy uruchomieniu. Potem limity wracają najpóźniej po 15 min, od razu po odblokowaniu ekranu albo po `uv run zerknij action source.refresh '{"topic": "claude_usage"}'`.
- **„Brak pliku poświadczeń Claude Code, zaloguj się w Claude Code”:** brak `~/.claude/.credentials.json` (albo pliku z `claude.credentials_file`). Zaloguj się w Claude Code (`claude`, potem `/login`).
- **Błędy `ccusage: …`** (w `doctor` przy `claude: ccusage`, w logu `claude_stats_failed`): `ccusage: nie można uruchomić (FileNotFoundError)` to zła ścieżka w `claude.ccusage_command`; `ccusage: kod wyjścia N` pokazuje stderr w `journalctl --user -u zerknij` (wpis `ccusage_failed`). Limity działają dalej, a `stats` zostają z ostatniego udanego odczytu.
- **Hooki nie działają:** `uv run zerknij doctor`, pozycja `claude: hooki` mówi, czego brakuje (wpisów, aktualnego skryptu po zmianie `api.listen`, `curl`). Zwykle wystarcza ponowne `uv run zerknij claude-hooks install`.
- **Wyłączony daemon nie przeszkadza Claude Code:** skrypt hooka czeka na daemona najwyżej 1 s, zawsze kończy się kodem 0 i nic nie wypisuje.
