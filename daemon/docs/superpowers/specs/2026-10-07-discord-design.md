# Deskstation: Discord na ekranie (projekt)

Wiadomości z aplikacji Discord (snap) na ekranie Komunikacja, razem z Google Chat w jednym kaflu „Czaty”. Daemon czyta powiadomienia i licznik Discorda z sesyjnej szyny D-Bus (nowy temat `discord`), ekran łączy tematy `chat` i `discord` w jedną listę. Zmiany obejmują daemona (config, źródło, temat, akcja, `doctor`, protokół, dokumentacja) i repo display (model, kafel „Czaty”, toast).

## Decyzje użytkownika (2026-10-07)

1. Discord „jak czat”: lista rozmów z nadawcą i tekstem ostatniej wiadomości, z licznikiem nieprzeczytanych.
2. Wiadomości Discorda trafiają do tego samego kafla co Google Chat. Kafel nazywa się „Czaty”, układ ekranu zostaje 2×2, dolny pasek (Messenger, WhatsApp) bez zmian, bez osobnego kafelka Discorda.
3. Wiersze obu źródeł są posortowane razem od najnowszej wiadomości; każdy ma ikonkę źródła (Chat zielony, Discord `#5865F2`). Liczba w nagłówku to suma nieprzeczytanych z obu źródeł.
4. Dotknięcie wiersza Discorda wyciąga okno Discorda na wierzch (akcja `discord.open`). Wiersz nie otwiera konkretnej rozmowy, bo powiadomienie nie niesie identyfikatora kanału, a akcji „View” z powiadomienia nie da się wywołać spoza serwera powiadomień.
5. Podejście A: osobny temat `discord` w daemonie, łączenie list na ekranie (a nie dopisanie Discorda do tematu `chat`).
6. Projekt w dwóch częściach (daemon, ekran) zaakceptowany w rozmowie.
7. Licznik czatu na górnym pasku liczy razem Google Chat i Discorda (ta sama suma co w nagłówku kafla „Czaty”).
8. Bez nagrania K1: plan opiera się na sondzie z 2026-10-07 (niżej), niezbadane formaty i zachowania rozstrzyga plan, a sprawdza je weryfikacja ręczna.
9. Przy okazji poprawka tematu `chat`: przestrzenie wyciszone w Google Chat nie trafiają na ekran (wiersze, liczniki, toasty). Zgłoszenie: przestrzeń wyciszona i ukryta nadal się pokazywała.

Odrzucone: bot Discorda (nie widzi DM-ów) i token użytkownika (self-bot łamie regulamin Discorda); Discord w karcie Chrome (użytkownik używa aplikacji).

## Co wysyła Discord (sonda 2026-10-07, Latitude, snap `discord` 313)

Podsłuch `dbus-monitor --session` przy jednej wiadomości w grupowym DM i jej przeczytaniu:

- **Licznik:** sygnał `com.canonical.Unity.LauncherEntry.Update` z `app_uri = "application://discord_discord"` i słownikiem `{count: int64, count-visible: bool}`. Nowa wiadomość: `count 1, count-visible true`; po przeczytaniu: `count 0, count-visible false`. Sygnał przychodzi tylko przy zmianie; nie ma metody do zapytania o stan.
- **Treść:** wywołanie `org.freedesktop.Notifications.Notify`:
  - `app_name = "discord"`, `replaces_id` (u nas 1454), `app_icon ""`;
  - `summary` = nadawca i w nawiasie rozmowa, z izolatorami U+2068/U+2069, np. `⁨alkaa⁩ (⁨alkaa, hotdog bathtub, CryOfPain⁩)` (grupowy DM nazwany listą członków);
  - `body` = tekst wiadomości;
  - akcje `default`/`View`, hinty `sender-pid`, `desktop-entry = "discord_discord"`, `urgency`, `image-data` (awatar 128×128 RGBA).
- **Pośrednik:** każde wywołanie widać dwa razy: od Discorda do pośrednika i od pośrednika do gnome-shell (te same argumenty, ten sam `sender-pid`).
- **Przeczytanie:** Discord wywołuje `CloseNotification(id)` dla swojego powiadomienia, gdy wiadomość zostanie przeczytana; zaraz potem przychodzi `LauncherEntry` z mniejszym `count`.
- **Ograniczenia:** przy aktywnym oknie Discorda i w trybie „Nie przeszkadzać” Discord nie wysyła powiadomień; które wiadomości dają powiadomienie (DM, wzmianki, kanały), ustala użytkownik w ustawieniach Discorda.

Nie zbadano (nagrania nie będzie, decyzja 8; rozstrzygnięcia w planie): format `summary` dla DM 1:1 i wzmianki na kanale serwera; odpowiedź na `Notify` (identyfikator nadany przez serwer powiadomień, potrzebny do dopasowania `CloseNotification`); co widać przy zamknięciu i uruchomieniu Discorda; czy ponowne `discord` przy działającej aplikacji tylko pokazuje jej okno.

## Config

```yaml
discord:
  command: [discord]   # argv akcji discord.open, uruchamiany przez bash -lc jak kroki launch makr
```

- Sekcja `discord` włącza temat i akcję. Bez niej temat jest wyłączony (`disabled_reason` jak przy innych opcjonalnych tematach), akcja zwraca błąd „wyłączone”, `doctor` pokazuje pozycję jako pominiętą.
- `command`: niepusta lista napisów; domyślnie `[discord]`.
- `config.example.yaml` dostaje sekcję z wartością domyślną.

## Daemon

### Źródło `discord`

Osobne połączenie z szyną sesji w trybie monitora (`org.freedesktop.DBus.Monitoring.BecomeMonitor`, `dbus-fast`) z regułami tylko na potrzebne wiadomości: `Notify` i `CloseNotification` (`interface='org.freedesktop.Notifications'`), odpowiedzi serwera powiadomień na `Notify`, `LauncherEntry.Update` oraz `NameOwnerChanged`. Dokładne reguły w planie (sprawdzone na prywatnej szynie).

- **Rozpoznanie Discorda:** połączenie, którego proces (`GetConnectionUnixProcessID`, potem `/proc/<pid>/comm`) to `Discord`. Daemon sprawdza połączenia na szynie przy starcie monitora i przy każdym nowym połączeniu (`NameOwnerChanged`). Wywołania i sygnały od innych nadawców są pomijane, także kopie od pośrednika.
- **`Notify`:**
  - `summary` bez izolatorów rozkładany na nadawcę i rozmowę: `nadawca (rozmowa)` → rozmowa z nawiasu; bez nawiasu rozmowa = nadawca i `kind: dm`; z nawiasem `kind: group`. Rozmowa w nawiasie zaczynająca się od `#` (kanał serwera, format niepotwierdzony) daje `kind: channel`.
  - `id` rozmowy: skrót (np. pierwsze 16 znaków szesnastkowych SHA-256) nazwy rozmowy; nazwa nie trafia do id w postaci jawnej.
  - Wiersz rozmowy powstaje albo się aktualizuje: `unread += 1`, `last = {sender, text, at}`; `at` to czas odebrania. Nadawca, nazwa i tekst obcinane jak w `chat` (`preview`).
  - Daemon zapamiętuje identyfikator powiadomienia z odpowiedzi serwera i rozmowę, do której należy.
  - Emituje `new_item {topic: "discord", id: <id rozmowy>, title: <nazwa rozmowy>}` dla każdego powiadomienia, bez `SeenStore` (temat jest ulotny, a reguła pierwszego odczytu zgubiłaby pierwszą wiadomość).
- **`CloseNotification(id)` od Discorda:** usuwa wiersz rozmowy tego powiadomienia. Nieznany id jest pomijany.
- **`LauncherEntry.Update`** dla `application://discord_discord`: zapamiętuje `count` (`count-visible: false` = 0). Przy 0 usuwa wszystkie wiersze.
- **Discord znika z szyny** (`NameOwnerChanged` jego połączenia): wiersze i licznik zerowane, `running: false`.
- **Monitor:** błąd połączenia albo odmowa `BecomeMonitor` daje `stale` z `error{kind: unavailable}` i ponawianie jak przy innych źródłach D-Bus (`media`). Komunikat błędu tylko ze stałych.
- **Temat ulotny** (`volatile`, jak `system`): bez zapisu w SQLite i bez odtwarzania po restarcie. Po restarcie daemona lista jest pusta, a licznik pojawia się przy pierwszej zmianie w Discordzie.
- Limit wierszy jak w innych tematach (`max_items`); wiersze sortowane od najnowszego `last.at`.

### Temat `discord`

```json
{
  "running": true,
  "unread": 3,
  "conversations": [
    {
      "id": "3f9a0c1d2b4e5a67",
      "name": "Zofia, Łukasz, Ania",
      "kind": "group",
      "unread": 2,
      "last": {"sender": "Zofia", "text": "Gramy dziś?", "at": "2026-10-07T11:28:42+02:00"}
    }
  ]
}
```

- `running`: połączenie Discorda jest na szynie.
- `unread`: ostatni `count` z `LauncherEntry`; dopóki od startu Discorda nie przyszedł żaden, suma `unread` wierszy.
- Kształt wiersza jak przestrzeń w `chat` (`id`, `name`, `kind`, `unread`, `last`), bez `url`.

### Prywatność

- Spec daemona §6: `discord` w grupie z `chat` (poza `active` `status: redacted`, `data: {count: unread}`; przy `privacy.show_counts: false` `data: null`).
- Nadawca, nazwa rozmowy i tekst nie trafiają do logów, komunikatów błędów ani pól zdarzeń w logach (jak `messengers`, spec §12). Logi źródła niosą tylko liczby i stałe.
- Awatar (`image-data`) jest pomijany.

### Akcja `discord.open`

Bez parametrów. Uruchamia `discord.command` przez `Launcher` w ten sam sposób co krok `launch` makr (`bash -lc 'exec "$@"'`, PATH jak w terminalu). Błąd startu daje wynik błędu z komunikatem ze stałych.

### `doctor`

Pozycja „Discord”: ✔, gdy da się otworzyć monitor szyny (`BecomeMonitor`), z dopiskiem „Discord uruchomiony” albo „Discord nie działa” (to drugie nie jest ✘). ✘ przy odmowie monitora. Bez sekcji `discord`: pominięta.

### Zmiany w specu daemona

§5.4 (temat `discord`), §5.5 (`new_item` z `discord`), §6 (tabela bramki), nowy §7.17 (źródło `discord`), §9 (akcja `discord.open`), §13 (sekcja `discord`), §4.4 (`doctor` w opisie CLI bez zmian; pozycja „Discord” tylko w kodzie i `docs/setup.md`).

## Protokół

- `protocol/samples/topic_discord_ok.json` (dane jak wyżej, nazwy fikcyjne), `topic_discord_redacted.json`, `event_new_item_discord.json`.
- `protocol/schema.json` z modelu tematu i akcji.
- Próbki `snapshot_active.json` i `snapshot_locked.json` z tematem `discord`.

## Ekran

### Kafel „Czaty”

- Miejsce i rozmiar dawnego kafla Chat; tytuł „Czaty”; 4 wiersze na kaflu, reszta w oknie z pełną listą.
- **Lista:** przestrzenie z `chat` (jak dziś: tylko z `unread > 0`) i rozmowy z `discord`, razem posortowane od najnowszego `last.at` (remis: Chat pierwszy).
- **Wiersz:** ikonka źródła przed nazwą (Chat: ikona Chatu w `DS_C_CHAT`; Discord: logo Discorda w `DS_C_DISCORD = #5865F2`, zob. „Logo marek”); dalej jak dziś: pigułka z liczbą, „nadawca: tekst”, przy `kind: dm` sam tekst.
- **Nagłówek:** suma `chat.unread_total` i `discord.unread`.
- **Dotknięcie:** wiersz Chatu jak dziś (przestrzeń w Chrome); wiersz Discorda wywołuje `discord.open`; kafel poza wierszem otwiera okno ze wspólną pełną listą.
- **Przytrzymanie:** odświeża `chat` (jak dziś).

### Stany kafla

| `chat` | `discord` | Kafel |
|---|---|---|
| dane | dane | wspólna lista |
| błąd albo `stale` | dane | wiersze Discorda + znacznik nieaktualności w nagłówku (jak dziś przy `stale`) |
| dane | błąd albo `stale` | wiersze Chatu + ten sam znacznik |
| błąd | błąd | widok błędu tematu `chat`, jak dziś |
| zredagowany | zredagowany | zredagowany, w nagłówku suma liczb |

- `discord` wyłączony w configu albo `running: false`: brak wierszy Discorda, bez znacznika. Przy wyborze stanu kafla taki `discord` nie liczy się jako „dane”: błąd `chat` przy zamkniętym Discordzie daje widok błędu tematu `chat`, jak przed etapem (decyzja użytkownika z akceptacji zrzutów, 2026-10-07).
- Pusta wspólna lista: „Brak nieprzeczytanych”, jak dziś.

### Licznik na pasku

Licznik Chat na górnym pasku (ikona Chatu) pokazuje sumę nieprzeczytanych z `chat` i `discord`, jak nagłówek kafla „Czaty”. Przygaszona ikona tylko wtedy, gdy żaden z tematów nie ma danych (`discord` z `running: false` nie liczy się jako dane). Dotknięcie przewija na ekran Komunikacja (jak dziś).

### Toast

Źródło `discord` w tabeli toastów: nagłówek „Discord”, tytuł = nazwa rozmowy, logo Discorda, kolor `DS_C_DISCORD`. Zbiorcze `{count}` jak przy innych źródłach.

### Logo marek

Decyzja użytkownika z akceptacji zrzutów (2026-10-07): logo marek z fontu Simple Icons (CC0, przypięta wersja w `tools/gen-fonts.sh` repo display) zamiast ogólnych ikon Material Symbols, białe na kółku w kolorze marki:

- Discord: wiersze Discorda w kaflu i oknie „Czaty”, toast `discord`;
- Messenger i WhatsApp: ikony kart komunikatorów na ekranie Komunikacja;
- Claude: nagłówki kart ekranu Claude, kafel karuzeli, toast `claude_sessions`;
- Spotify: nagłówek ekranu Muzyka, kafel karuzeli, toast `media`.

Bez zmian: licznik komunikatorów na pasku i toast `messengers` (wspólne dla obu aplikacji), ikona Chatu na pasku, nagłówek „Czaty”, kafel „Komunikacja”, nuta zastępcza bez okładki, ikony do wyboru w makrach.

### Model

- Temat `discord` w modelu (parser, struktury jak `ds_chat_space_t`).
- Czysta funkcja łącząca `chat` i `discord` w listę wierszy (źródło, indeks, `at`) z sortowaniem i regułą stanów kafla; testy w ctest.

## Poprawka: wyciszone przestrzenie Google Chat

- Przyczyna: temat `chat` liczy każdą przestrzeń z wiadomościami po `lastReadTime` i nie sprawdza ustawień powiadomień użytkownika.
- Google Chat API (GA od 2025-03-07): `GET /v1/users/me/spaces/{id}/spaceNotificationSetting` zwraca `muteSetting` (`MUTED`, `UNMUTED`); zakres `https://www.googleapis.com/auth/chat.users.spacesettings` (bez wariantu tylko do odczytu). Nowy zakres wymaga ponownego `deskstation auth google --account work` na każdej maszynie.
- Przestrzeń z `muteSetting: MUTED` jest traktowana jak przestrzeń bez nieprzeczytanych: bez wiersza, bez liczby w `unread_total`, bez `new_item`. Także przy wzmiance (Chat pokazuje wtedy znaczek, tu przestrzeń zostaje ukryta).
- „Ukrycie” rozmowy nie jest dostępne w API; Chat sam pokazuje ukrytą rozmowę 1:1 z powrotem po nowej wiadomości. Zgłoszona przestrzeń jest też wyciszona, więc poprawka ją obejmuje.

## Testy

- **Daemon:**
  - parser `summary` (DM, grupa, nawiasy w nazwie, izolatory, pusty tekst);
  - automat źródła na sekwencji z sondy (z fikcyjnymi nazwami i tekstami): `Notify`, kopia od pośrednika pominięta, odpowiedź z id, `CloseNotification`, `LauncherEntry` (w tym 0), zniknięcie Discorda;
  - monitor na prywatnym `dbus-daemon` (`fake_dbus`), w tym odmowa monitora;
  - bramka prywatności, brak treści w logach i komunikatach błędów, `new_item` bez `SeenStore`, temat ulotny;
  - config, akcja `discord.open` (atrapa `Launcher`), `doctor`, aktualność `schema.json` i próbek.
  - temat `chat`: przestrzeń wyciszona pominięta (wiersz, licznik, `new_item`), niewyciszona i bez odpowiedzi o ustawieniach jak dotąd, nowy zakres OAuth.
- **Display:** testy łączenia i stanów kafla; licznik paska z sumą obu tematów; zrzuty kafla „Czaty” z wierszami obu źródeł, tylko Chat, tylko Discord i zredagowany; toast Discorda.

## Weryfikacja ręczna (Latitude)

1. `doctor`: ✔ „Discord”, „Discord uruchomiony”.
2. DM przy zminimalizowanym oknie Discorda: wiersz na kaflu „Czaty”, toast „Discord” z nazwą rozmowy.
3. Wiadomość w grupie: osobny wiersz z „nadawca: tekst”, pigułka rośnie z kolejnymi wiadomościami.
4. Sortowanie z Chatem: nowsza wiadomość wyżej, niezależnie od źródła.
5. Przeczytanie rozmowy w Discordzie: jej wiersz znika, nagłówek się zmniejsza.
6. Dotknięcie wiersza Discorda: okno Discorda na wierzchu.
7. Blokada ekranu: kafel zredagowany z sumą liczb; po odblokowaniu wiersze wracają.
8. Zamknięcie Discorda: wiersze Discorda znikają; ponowne uruchomienie i wiadomość: wiersz wraca.
9. Restart usługi: brak wierszy Discorda do następnej wiadomości (znane ograniczenie).
10. W logach usługi (`journalctl --user -u deskstation`) brak nazw i tekstów z Discorda.
11. Licznik czatu na pasku: suma z Chatu i Discorda, ta sama co w nagłówku kafla „Czaty”.
12. Nowa wiadomość w wyciszonej przestrzeni Chat: brak wiersza, toastu i liczby na pasku.
