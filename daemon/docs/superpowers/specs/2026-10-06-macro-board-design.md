# Deskstation: macro board (projekt)

Ekran Makra z trzema ulubionymi makrami i kaflem „Wszystkie”, który otwiera pełnoekranowy popup z siatką ikon wszystkich makr (macro board). Makra otwierające linki to zwykłe makra z krokiem `browser.tabs`. Zmiany obejmują daemona (config, temat `macros`, protokół, `doctor`, dokumentacja) i repo display (model, ekran Makra, popup, font ikon).

## Decyzje użytkownika (2026-10-06)

1. Ulubione to Startup, Zablokuj i Podsumowanie wczoraj. „Ticket z gałęzi” jest tylko w „Wszystkie”.
2. Ulubione wskazuje lista id w configu (`macro_board.favorites`).
3. Makra-linki to zwykłe makra z krokiem `browser.tabs`, bez osobnej sekcji w configu.
4. Ikona kafla to pole `icon` przy makrze w configu, z zestawu ikon wkompilowanego w ekran. Makra wbudowane mają ikony domyślne.
5. Dotknięcie kafla w popupie uruchamia makro i zamyka popup; błąd pokazuje dymek.
6. Podejście A: opis makr (ikona, kolor, ulubione) przychodzi z daemona w temacie `macros`; ekran rysuje z tematu, bez przypisań zaszytych po id.
7. Projekt w trzech częściach (config i protokół, ekran, ikony i testy) zaakceptowany w rozmowie.

## Config

```yaml
macro_board:
  favorites: [startup, lock, standup]   # najwyżej 3, kolejność jak na ekranie
macros:
  - id: startup
    label: Startup
    icon: rocket_launch
    color: orange
    steps: [...]
  - id: jira
    label: Jira
    icon: confirmation_number
    color: blue
    steps:
      - browser.tabs: {tabs: [https://wfirma.atlassian.net/jira/your-work]}
```

- `macros[].icon`: opcjonalna nazwa z listy ikon (sekcja „Ikony”). Inna wartość to błąd configu z listą dozwolonych nazw w komunikacie.
- `macros[].color`: opcjonalna nazwa z palety `grey`, `blue`, `red`, `yellow`, `green`, `pink`, `purple`, `cyan`, `orange` (ta sama co kolory grup kart). Inna wartość to błąd configu.
- `macro_board`: opcjonalna sekcja. `favorites` to lista 0–3 id bez powtórzeń. Każde id musi być id makra z sekcji `macros` albo makra wbudowanego (`standup`, `branch.open_ticket`); inne id to błąd configu.
- Bez sekcji `macro_board` ulubione to pierwsze trzy makra w kolejności tematu.

## Daemon

- Makra wbudowane mają domyślny wygląd: `standup` („Podsumowanie wczoraj”) ikona `record_voice_over`, kolor `purple`; `branch.open_ticket` („Ticket z gałęzi”) ikona `confirmation_number`, kolor `blue`.
- Makro z configu bez `icon` albo `color` ma w temacie `null` w tym polu.
- Ulubione z configu, których makro nie istnieje w tej chwili, są pomijane bez błędu. Makro wbudowane `standup` powstaje tylko przy sekcji `standup`, a `branch.open_ticket` tylko przy sekcji `jira`.
- `doctor`: pozycja „ulubione makra” z ✔ i listą ulubionych; pominięte id podaje jako uwagę (np. `standup` bez sekcji `standup`).
- `config.example.yaml`: `macro_board` z ulubionymi z decyzji 1, ikony i kolory przy makrach `startup` i `lock`, jedno przykładowe makro-link. `docs/setup.md`: opis `icon`, `color`, `macro_board` i listy ikon.

## Protokół

Temat `macros`:

```
{macros: [{id, label, icon, color, running, last_run}], favorites: [id, …]}
```

- `icon`: nazwa z listy ikon albo `null`; `color`: nazwa z palety albo `null`.
- `favorites`: 0–3 id makr obecnych w `macros`, w kolejności z configu (albo pierwsze trzy makra bez `macro_board`).
- Lista nazw ikon leży w `protocol/` jako osobny plik generowany z tej samej stałej, której używa walidacja configu. Test daemona pilnuje zgodności pliku ze stałą. Schemat i próbki tematu `macros` (`protocol/samples/`) dostają nowe pola.
- Zgodność: ekran traktuje brak pól (starszy daemon) jak `null` i brak `favorites`; nieznaną nazwę ikony albo koloru rysuje jak `null`. Daemon nie zakłada nic o wersji ekranu.

## Ekran

### Ekran Makra

- Siatka 2×2 jak dziś. Kafle 1–3 to ulubione (z `favorites`) w obecnej formie: ikona, nazwa, wiersz stanu z ostatnim uruchomieniem, przycisk „uruchom” ze wskaźnikiem „w trakcie”.
- Ostatni kafel to „Wszystkie”: ikona `apps`, napis „Wszystkie” i liczba makr z polską odmianą („1 makro”, „2–4 makra”, „5–21 makr”, „22–24 makra”). Przy mniej niż trzech ulubionych „Wszystkie” zajmuje pierwsze wolne miejsce.
- Ikona i kolor kafla ulubionego pochodzą z tematu; `null` daje ikonę `bolt` i kolor makr z motywu.

### Popup „Wszystkie”

- Zakrywa cały ekran 800×480, także pasek górny.
- Nagłówek: tytuł „Makra” i przycisk „Zamknij”.
- Siatka 6 kolumn, kafel ok. 118×120 px: kolorowy kwadrat 64 px z ikoną, pod nim nazwa (do 2 linii, dalej wielokropek). Widać 3 rzędy (18 kafli); więcej przewija się w pionie.
- Kafle: wszystkie makra z tematu, także ulubione, w kolejności tematu.
- Makro w trakcie (`running` z tematu albo oczekująca akcja z ekranu) ma na kaflu wskaźnik zamiast ikony i nie przyjmuje dotyku.
- Dotknięcie kafla wysyła `macro.run` dla tego makra (tak jak przycisk ulubionego) i od razu zamyka popup. Wynik obsługuje dotychczasowa ścieżka: wiersz stanu ulubionego, dymek przy błędzie, okno z tekstem „Podsumowania wczoraj”.
- Popup zamyka „Zamknij”, blokada komputera i rozłączenie, tak jak inne okna. Obiekty popupu powstają przy otwarciu i są usuwane przy zamknięciu.

### Model

- Limit makr `DS_MAX_MACROS` rośnie z 16 do 24.
- Makro ma w modelu nazwę ikony i koloru; temat ma listę `favorites` (do 3 id).
- Ekran mapuje nazwy ikon na glify, a nazwy kolorów na kolory motywu (spójne z dotychczasowymi kolorami źródeł: np. `orange` jak akcent, `blue` jak Jira).

## Ikony

Nazwy jak w Material Symbols (podgląd: fonts.google.com/icons), 53 pozycje:

- obecne w ekranie: `mail`, `chat`, `forum`, `sms`, `event`, `schedule`, `videocam`, `music_note`, `mic`, `lock`, `task_alt`, `refresh`, `open_in_new`, `bolt`, `rocket_launch`, `record_voice_over`, `confirmation_number`, `merge`, `smart_toy`, `sync`, `history`;
- nowe: `apps`, `language`, `link`, `home`, `work`, `code`, `terminal`, `folder`, `description`, `bug_report`, `build`, `settings`, `search`, `cloud`, `database`, `dns`, `shopping_cart`, `payments`, `receipt_long`, `account_balance`, `school`, `star`, `favorite`, `bookmark`, `calendar_month`, `call`, `groups`, `person`, `photo_camera`, `monitoring`, `dashboard`, `map`.

Nowe glify wymagają jednorazowego uruchomienia `tools/gen-fonts.sh` w repo display (sieć, `npx`). Wygenerowane pliki trafiają do repo jak dotąd.

## Testy

TDD w obu repo.

- Daemon:
  - walidacja `icon`, `color` i `macro_board.favorites` (nieznane nazwy, więcej niż 3, powtórzenia, nieznane id);
  - temat: domyślny wygląd makr wbudowanych, `null` bez pól, pomijanie nieistniejących ulubionych, pierwsze trzy bez `macro_board`;
  - plik listy ikon w `protocol/` zgodny ze stałą; schemat i próbki;
  - `doctor` z uwagą o pominiętych ulubionych;
  - `config.example.yaml` przechodzi walidację.
- Display:
  - parser: nowe pola, brak pól, nieznane wartości, 24 makra;
  - dotyk: „Wszystkie” otwiera popup; kafel wysyła `macro.run` i zamyka popup; kafel makra w trakcie nie reaguje; blokada zamyka popup;
  - zrzuty wzorcowe: ekran Makra (3 ulubione + „Wszystkie”), popup z 7 i z 24 makrami;
  - każda nazwa z listy ikon w `protocol/` daemona ma glif.

## Weryfikacja ręczna

Na `jdud-Latitude-5420`, potem na pc30 po scaleniu:

1. Przed wgraniem: użytkownik akceptuje zrzuty ekranu Makra i popupu.
2. `uv run deskstation doctor`: ✔ „ulubione makra”.
3. Ekran Makra: Startup, Zablokuj, Podsumowanie wczoraj i „Wszystkie” z liczbą makr.
4. „Wszystkie”: popup na cały ekran, wszystkie makra z ikonami i kolorami z configu.
5. Makro-link z popupu: popup się zamyka, Chrome przełącza na kartę albo ją otwiera.
6. Makro w trakcie (np. Startup) ma w popupie wskaźnik i nie reaguje na dotyk.
7. Super+L przy otwartym popupie: popup znika, przyciemniony zegar.
8. Wersja web pokazuje to samo co płytka.
9. Nieznana ikona w configu: usługa nie startuje, komunikat podaje dozwolone nazwy.
