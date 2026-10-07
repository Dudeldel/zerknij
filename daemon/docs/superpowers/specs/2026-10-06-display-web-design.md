# Deskstation v2: ekran (klient web na LVGL), projekt

Data: 2026-10-06. Dotyczy: nowe repo `~/Desktop/deskstationv2/display` i drobne zmiany w daemonie (`~/Desktop/deskstationv2/daemon`). Protokół daemona: spec `2026-09-29-deskstation-daemon-design.md` (§5, §6, §9) i `protocol/schema.json`.

## 1. Cel i zakres

- Ekran stacji biurkowej pokazujący dane daemona i wywołujący jego akcje.
- **Ten projekt:** klient web, który jest jednocześnie makietą ekranu Waveshare ESP32-S3-Touch-LCD-7 (800×480, dotyk). Używany na pc30 w oknie przeglądarki.
- **Później, osobny spec:** firmware ESP32 z tym samym kodem ekranu.
- Wymaganie użytkownika: ekran budowany wyłącznie z widgetów i mechanizmów LVGL, żeby przejście na ESP nie wymagało przepisywania. Wygląd „fajny i miły”: ikony, obrazki (PNG, JPG), kolory.

## 2. Decyzje (2026-10-06)

| # | Decyzja | Odrzucone |
|---|---|---|
| 1 | Klient web = makieta ESP: ten sam układ 800×480 i te same widoki | osobny bogatszy panel na monitor; samo narzędzie testowe |
| 2 | Kod ekranu w C z LVGL 9; w przeglądarce przez Emscripten (WebAssembly), na ESP ten sam kod | HTML/CSS/JS z późniejszym przepisaniem na LVGL; LVGL w MicroPythonie |
| 3 | Karuzela ekranów (`lv_tileview`) | jeden ekran główny z kafelkami |
| 4 | Karuzela przewija się sama | powrót na ekran startowy po bezczynności z przeskokami; tylko palcem |
| 5 | Stały pasek u góry na każdym ekranie | pełne ekrany bez paska |
| 6 | Ekrany: Start, Komunikacja, Praca, Claude, Komputer, Muzyka, Makra (w tej kolejności; Komputer od 2026-10-07, między Claude a Muzyką) | — |
| 7 | Przy blokadzie komputera tylko przyciemniony zegar | wygaszacz z licznikami; karuzela z licznikami |
| 8 | Zdarzenia tylko jako powiadomienie (kafelek), bez przeskoków | powiadomienie z przeskokiem; same liczniki |
| 9 | Dotykiem dostępne wszystkie akcje, które daemon przyjmuje (§9) | wybrane grupy akcji |
| 10 | Wersja web otwierana na pc30; daemon dalej tylko na 127.0.0.1 | tablet lub telefon w LAN; tylko do rozwoju |
| 11 | Styl B: jasny, ciepły, kolorowe ikony źródeł | granat z jednym akcentem; ciemny z kolorem źródła |
| 12 | (2026-10-06, po K2b) Na ekranie Start wiersze listy „Dziś” ze spotkaniem Meet są klikalne i dołączają do danego spotkania (`meet.join`), także trwającego | „Dołącz” tylko dla następnego spotkania; karta następnego spotkania pokazuje trwające |

## 3. Architektura

### 3.1 Repozytorium `display`

Osobne repo git w `~/Desktop/deskstationv2/display`, projekt CMake w C (C11), LVGL 9 jako podmoduł albo pobierany przez CMake w ustalonej wersji.

| Katalog | Zadanie |
|---|---|
| `src/net/` | połączenie WebSocket z daemonem: łączenie, ponawianie, wysyłanie wiadomości `action`, odbiór ramek. Interfejs niezależny od platformy, implementacja web przez API WebSocket Emscriptena (`emscripten/websocket.h`) |
| `src/model/` | stan tematów jako struktury C, parser wiadomości protokołu (cJSON), oczekujące akcje (`id` → wywołanie zwrotne), kolejka zdarzeń. Bez LVGL |
| `src/ui/` | pasek, karuzela, 7 ekranów, zegar blokady, ekran braku połączenia, powiadomienia, okna (szczegóły, przejścia Jiry, tekst standupu). Wyłącznie widgety i style LVGL |
| `src/assets/` | czcionki i font ikon wygenerowane do C, ikony pogody PNG jako tablice C |
| `src/platform/web/` | `main` dla Emscriptena: wyświetlacz i wejście przez SDL2 z portu LVGL (płótno 800×480), odczyt tokenu z adresu strony |
| `src/platform/host/` | budowanie natywne do testów: wyświetlacz w pamięci, bez sieci |
| `tests/` | testy modelu, zrzuty ekranów, próbki JSON |

Platforma ESP (`src/platform/esp/`, sterownik RGB, dotyk GT911, `esp_websocket_client`) jest poza tym projektem; struktura katalogów ją przewiduje.

### 3.2 Zmiany w daemonie

1. **Statyczna ścieżka `/ui/`**: pliki z katalogu z configu (`ui.dir`, domyślnie `~/Desktop/deskstationv2/display/build-web`), za tym samym tokenem co reszta API (§5.1 specu daemona). Brak katalogu albo pliku daje 404; ścieżki wychodzące poza katalog są odrzucane.
2. **Polecenie `deskstation ui`**: otwiera `http://127.0.0.1:8765/ui/?token=<token>` w oknie Chrome bez pasków (`--app=…`, `--window-size=800,480`) przez `browser.chrome_command` i `Launcher`.
3. **Okładka `GET /api/v1/media/art`**:
   - daemon pobiera obrazek spod `media.art_url` z bieżącego tematu (tylko `http`/`https`, limit 2 MB, limit czasu HTTP z §11) i oddaje bajty z typem z odpowiedzi (`image/jpeg` albo `image/png`);
   - poza `active` odpowiada 423 jak akcje;
   - brak okładki albo błąd pobrania: 404;
   - ostatnia okładka trzymana w pamięci do zmiany `art_url`.

   Powód: WebAssembly w przeglądarce nie pobierze obrazka z serwerów Spotify (CORS), a ESP nie musi obsługiwać ich HTTPS.

## 4. Ekran

### 4.1 Pasek (wysokość 44 px, stały)

- godzina i data;
- liczniki: poczta (`mail.unread_total`), czaty (`chat.unread_total` + `discord.unread`), komunikatory (suma `messengers`), Jira (liczba ticketów), PR-y (liczba `bitbucket.reviews`); dotknięcie licznika przewija karuzelę na jego ekran;
- przycisk mikrofonu (`mic.toggle_mute`), czerwony przy `mic.muted`;
- pogoda: ikona i temperatura;
- kropka stanu połączenia z daemonem.

### 4.2 Karuzela

- `lv_tileview` z 7 ekranami w kolejności z decyzji 6, na dole pasek ekranów (zmiana 2026-10-08, zamiast kropek pozycji): 40 px na całą szerokość, po kafelku na ekran z ikoną ekranu, bieżący wyróżniony tłem i kolorem ikony ekranu, dotknięcie przewija na ten ekran (z animacją, wstrzymuje przewijanie jak każdy dotyk); kafle ekranów mają 396 px wysokości;
- automatyczne przewijanie co 15 s; dotyk wstrzymuje przewijanie na 60 s; przesunięcie palcem w każdej chwili.

| Ekran | Zawartość | Dotyk (akcja daemona) |
|---|---|---|
| Start | zegar, pogoda teraz i na 12 h, następne spotkanie z odliczaniem, spotkania na dziś | „Dołącz” (`meet.join`) przy następnym spotkaniu i dotknięcie wiersza spotkania Meet na liście „Dziś” |
| Komunikacja | kafle Poczta (najnowsze maile), Czaty (przestrzenie Google Chat z nieprzeczytanymi i rozmowy Discorda, razem od najnowszej), Messenger, WhatsApp | mail (`mail.open`), przestrzeń (`chat.open`), rozmowa Discorda (`discord.open`), komunikator (`messengers.open`) |
| Praca | tickety Jiry pogrupowane po statusie, PR-y do review, Google Tasks | ticket: `jira.open` albo zmiana statusu (`jira.transitions`, `jira.transition`); PR: `bitbucket.open`; zadanie: `tasks.complete` |
| Claude | łuki limitu 5 h i tygodniowego z czasem resetu, koszt dziś i w miesiącu, sesje Claude Code ze stanem | — |
| Muzyka | okładka 240×240, tytuł, wykonawca, album, przyciski | `media.play_pause`, `media.next`, `media.previous` |
| Makra | przyciski makr z tematu `macros` z wynikiem ostatniego uruchomienia | `macro.run`; standup pokazuje `result.text` w oknie z przewijaniem |
| Komputer | wykresy CPU, RAM, temperatury CPU i sieci z ostatnich 2 min, dysk /, top 3 procesy według CPU i RAM z tematu system | — |

Pozostałe akcje z §9 dostępne tam, gdzie mają sens: `source.refresh` (przytrzymanie kafla tematu), `tasks.uncomplete` (cofnięcie zaraz po odhaczeniu), `mic.set_mute` (przez przycisk mikrofonu), `branch.open_ticket` i `branch.open_pr` (przez makra o tych id).

### 4.3 Stany tematu

- `ok`: dane;
- `stale`: dane z ikonką „nieaktualne” i komunikatem `error.message` w szczegółach;
- `error`, `disabled`: szary kafel z krótkim opisem (np. komunikat błędu albo „wyłączone w configu”);
- `redacted`: nie występuje w praktyce, bo przy blokadzie cały ekran zastępuje zegar (4.5).

### 4.4 Powiadomienia

- kafelek wysuwany z góry na 5 s: kolorowa ikona źródła, źródło, tytuł;
- zdarzenia: `new_item`, `meeting.soon`, `claude.finished`, `claude.needs_input`, `macro.finished`, `meet.autojoin_failed`;
- kilka naraz: kolejka; najwyżej 10 w kolejce, starsze odrzucane;
- bez przeskoków karuzeli (decyzja 8).

### 4.5 Blokada, brak połączenia, błędy

- **Blokada:** temat `session` w stanie innym niż `active` zastępuje cały ekran dużym, przyciemnionym zegarem; karuzela, pasek i powiadomienia znikają, model czyści dane tematów z treścią. Po odblokowaniu wraca karuzela z nowym `snapshot`.
- **Brak połączenia albo kod 4001:** natychmiastowe wyczyszczenie treści (kontrakt §6 specu daemona), ekran z zegarem i napisem „Brak połączenia z daemonem”, ponawianie po 1, 2, 5, potem co 10 s.
- **Akcje:** przycisk w trakcie pokazuje kółko ładowania i jest nieaktywny; czeka na `action_result` z tym samym `id` najwyżej 35 s (`macro.run`: 600 s); błąd daje czerwony kafelek z `error.message`.

### 4.6 Styl (decyzja 11)

- tło ciepłe jasne (`#f4efe8`), karty jasne z zaokrągleniem 16 px i delikatnym cieniem, tekst ciemny;
- każde źródło ma własny kolor tła ikony z białym znakiem (poczta pomarańczowa, Chat zielona, Messenger niebieska, WhatsApp zielona, Jira, Bitbucket, Claude, Spotify we własnych kolorach);
- akcent pomarańczowy dla liczników;
- tylko efekty dostępne w LVGL 9 (kolory, gradienty, cienie, zaokrąglenia, przezroczystość, animacje), bez rozmyć tła.

### 4.7 Zasoby

- czcionka Inter w rozmiarach 16, 20, 28 i 72 px, znaki ASCII i polskie, generowana `lv_font_conv`;
- font ikon z ok. 40 znakami Material Symbols (tylko używane);
- ikony pogody PNG 64 i 128 px dla grup kodów WMO z Open-Meteo, wkompilowane;
- okładka: JPG z `/api/v1/media/art`, dekoder JPG z LVGL, skalowanie do 240×240, pobierana tylko przy zmianie `art_url`.

## 5. Budowanie i uruchomienie

- web: Emscripten z `emsdk` w katalogu użytkownika (bez `sudo`); `emcmake cmake -B build-web`, `cmake --build build-web`; wynik `index.html`, `.js`, `.wasm` w `build-web/`;
- host (testy): `cmake -B build-host`, `ctest`;
- użycie: `deskstation ui` na pc30.

## 6. Prywatność i bezpieczeństwo

- ekran dostaje dane już po bramce daemona; przy blokadzie i tak rysuje tylko zegar;
- w przeglądarce w `localStorage` może trafić wyłącznie token; tematy i zdarzenia tylko w pamięci;
- daemon dalej tylko na 127.0.0.1; `/ui/` i `/api/v1/media/art` za tokenem;
- okładka nie przechodzi przez logi; błędy pobrania budowane ze stałych (usługa, kod HTTP, klasa wyjątku).

## 7. Testy i weryfikacja

**Automatyczne (`display`, budowanie host):**
- model: próbki JSON zgodne z `protocol/schema.json` (`hello`, `snapshot`, każdy temat, zdarzenia, `action_result`, statusy `redacted`, `stale`, `error`, `disabled`) dają oczekiwany stan; nieznane pola ignorowane, brakujące nie wywracają programu, za długie teksty obcinane, polskie znaki bez zmian;
- zrzuty ekranów: każdy ekran z danych testowych, a także blokada, brak połączenia, temat niedostępny i powiadomienie, renderowany przez `lv_snapshot` do PNG i porównywany ze wzorcem w repo; zmiana wyglądu to świadoma aktualizacja wzorca.

**Automatyczne (daemon):**
- próbki JSON z `display` walidowane względem `protocol/schema.json` (zmiana protokołu bez aktualizacji ekranu daje czerwony test);
- `/ui/`: token wymagany, pliki statyczne, odrzucenie wyjścia poza katalog;
- `/api/v1/media/art`: 423 poza `active`, limit 2 MB, tylko `http(s)`, 404 bez okładki, komunikaty bez treści;
- `deskstation ui`: argv Chrome z adresem i rozmiarem okna.

**Ręczne (`docs/verification.md`):**
- `deskstation ui` otwiera okno 800×480 z ekranami;
- przewijanie co 15 s i wstrzymanie kliknięciem;
- liczniki zgodne z tematami;
- każda akcja z ekranu działa na komputerze;
- okładka ze Spotify;
- powiadomienie przy nowym mailu;
- Super+L daje przyciemniony zegar w ≤ 1 s;
- zatrzymanie daemona daje „Brak połączenia”, a po starcie ekran wraca.
