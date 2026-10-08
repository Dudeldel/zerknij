# Deskstation v2: ekran na ESP32-S3 przez USB, projekt

Data: 2026-10-06. Dotyczy:
- repo `~/Desktop/deskstationv2/display` (nowy katalog `firmware/`, nowa platforma i transport);
- daemona (`~/Desktop/deskstationv2/daemon`, nowy transport klienta).

Podstawy:
- spec ekranu web `2026-10-06-display-web-design.md`, gdzie kod ekranu w LVGL 9 jest już gotowy;
- spec daemona `2026-09-29-deskstation-daemon-design.md` (§5, §6, §9);
- `protocol/schema.json`.

## 1. Cel i zakres

- Ekran Deskstation na płytce Waveshare ESP32-S3-Touch-LCD-7 (800×480, dotyk) z tym samym kodem ekranu co wersja web: model, parser, akcje, powłoka i sześć ekranów.
- Połączenie z daemonem wyłącznie kablem USB, bez Wi-Fi i bez sieci.
- Płytka działa z daemonem komputera, do którego jest wpięta (pc30 albo `jdud-Latitude-5420`), bez konfiguracji na ESP.
- Wersja web zostaje bez zmian; oba ekrany mogą działać jednocześnie.

## 2. Decyzje (2026-10-06)

| # | Decyzja | Odrzucone |
|---|---|---|
| 1 | Połączenie ESP z daemonem kablem USB | Wi-Fi i daemon otwarty w sieci lokalnej |
| 2 | Transport szeregowy w daemonie: płytka to kolejny klient tej samej klasy co WebSocket | osobny mostek `serial-bridge` jako druga usługa; ESP jako karta sieciowa USB (USB-Ethernet) |
| 3 | Jeden kabel do natywnego portu USB płytki (zasilanie, dane, wgrywanie); port UART (CH343) tylko do logów | port UART jako łącze danych (otwarcie portu potrafi zresetować płytkę) |
| 4 | Na czas wgrywania firmware zatrzymanie usługi (`systemctl --user stop deskstation`) | polecenie `deskstation display-usb pause`/`resume` |
| 5 | Kod i testy bez sprzętu na pc30; wgrywanie i weryfikacja w sesji Claude na Latitude, gdzie jest płytka | całość na jednej maszynie |

## 3. Łącze USB

### 3.1 Fizycznie

- Natywny port USB ESP32-S3 (GPIO19/20) w trybie USB-Serial-JTAG. W Linuksie to `/dev/ttyACM*`, identyfikator `303a:1001`.
- Ekspander CH422G ustawia linię wyboru USB/CAN (EXIO5) zawsze na USB.
- Wi-Fi i Bluetooth wyłączone w firmware.
- Logi ESP (`ESP_LOG`) idą na UART0, czyli port z mostkiem CH343. Podłącza się go drugim kablem tylko do debugowania.

### 3.2 Ramki

Port szeregowy to strumień bajtów, więc wiadomości protokołu jadą w ramkach:

- Ramka to bajt typu, dane i CRC-32 (typ + dane), zakodowane COBS i zakończone bajtem `0x00`.
- Zepsuta ramka (zła suma, za długa, niepoprawny COBS) jest odrzucana, a odbiór synchronizuje się na następnym `0x00`.
- Seria 5 zepsutych ramek w ciągu 10 s kończy połączenie i wymusza nowe uzgodnienie.
- Limity: ramka tekstowa do 256 KiB (`DS_PROTO_MAX_FRAME`), ramka okładki do 2 MiB plus nagłówek.

| Typ | Kierunek | Treść |
|---|---|---|
| `hello_device` | ESP → daemon | stały znacznik łącza, wersja łącza, wersja firmware |
| `hello_reply` | daemon → ESP | przyjęte albo odmowa z kodem (`busy`: inna płytka już podłączona; `version`: niezgodna wersja łącza) |
| `text` | oba | wiadomość protokołu (JSON, te same typy co WS: `hello`, `snapshot`, `topic`, `event`, `action`, `action_result`, `error`, `subscribe`) |
| `art_request` | ESP → daemon | prośba o bieżącą okładkę |
| `art_reply` | daemon → ESP | status (200, 404, 423), typ (`image/jpeg`, `image/png`) i bajty obrazu przy 200 |
| `ping`, `pong` | daemon → ESP i odpowiedź | puls |
| `end` | daemon → ESP | koniec sesji z kodem (odpowiednik zamknięcia 4001) |

### 3.3 Puls i rozłączenie

- Daemon wysyła `ping` co 2 s, ESP odpowiada `pong`.
- Każda strona uznaje połączenie za zerwane po 5 s bez żadnej ramki od drugiej.
- ESP: zerwanie albo `end` daje to samo co rozłączenie WS w wersji web, czyli czyszczenie modelu (`ds_model_clear_content`, sesja nieaktywna), warstwę „Brak połączenia z daemonem” i ponowne uzgodnienie, gdy znów przyjdą ramki.
- Daemon: zerwanie kończy klienta i wraca do wykrywania.

## 4. Daemon

### 4.1 Transport klienta

- `ClientConnection` (`api/clients.py`) dostaje transport z operacjami: wyślij tekst, odbierz wiadomość, zamknij z kodem, stan zamknięcia. Bramka prywatności, rzutowanie pod blokadą wysyłki, snapshot przy zmianie sesji, `end_session` (snapshot bez treści i 4001) i obsługa akcji zostają jednym kodem dla WebSocketu i USB.
- Transport WS zachowuje dzisiejsze zachowanie, a istniejące testy klientów przechodzą bez zmian.
- Transport USB zachowuje własność fail-closed z §6 specu daemona: zapis ramki trafia do bufora wyjściowego bez `await` między rzutowaniem a zapisem. Bajty już przekazane do jądra wyjdą tak jak w WS.
- Bufor wyjściowy ma limit 512 KiB. Płytka, która nie odbiera, jest rozłączana.
- `ClientHub.close_all` obejmuje klienta USB: dostaje ostatni snapshot bez treści i ramkę `end`, w budżecie zatrzymania daemona.

### 4.2 Wykrywanie płytki (`UsbDisplayLink`)

- Zadanie pod supervisorem. Co 2 s sprawdza `/dev/serial/by-id/` i wybiera urządzenia `303a:1001`.
- Otwiera port z kontrolą linii DTR i RTS, tak żeby otwarcie ani zamknięcie nie resetowało ESP i nie wprowadzało go w tryb wgrywania. I/O asynchroniczne na deskryptorze, bez wątku.
- Daemon czeka do 3 s na `hello_device` i niczego wcześniej nie wysyła. Bez poprawnego uzgodnienia zamyka port i ignoruje go do odłączenia urządzenia. Port innego ESP nie dostaje żadnego bajtu.
- Jedna płytka naraz. Kolejna dostaje `hello_reply` z odmową `busy`.
- Po uzgodnieniu daemon tworzy `ClientConnection` z transportem USB: `hello`, `snapshot` i dalej jak w WS.
- Odłączenie kabla, błąd I/O albo brak pulsu kończą klienta.
- Zaufanie wynika z fizycznego kabla, więc łącze nie używa tokenu. Treść poza sesją `active` i tak zasłania bramka.

### 4.3 Okładka

`art_request` obsługuje ta sama klasa `MediaArt` co `GET /api/v1/media/art`:
- 423 poza `active`;
- 404 bez okładki;
- limit 2 MiB;
- typ z odpowiedzi źródła.

Status i stan sesji sprawdzane są w chwili wysyłki odpowiedzi.

### 4.4 Config, `health`, `doctor`

- Config ma sekcję `display_usb: {enabled: true}`. Przy `false` daemon nie dotyka portów szeregowych.
- `health` dostaje `display_usb` ze stanem `connected`, `searching` albo `disabled` i nazwą portu, bez treści.
- `doctor` dostaje linię „ekran USB”: podłączony albo nie oraz przeszkody:
  - brak dostępu do `/dev/ttyACM*` (grupa `dialout`);
  - aktywny ModemManager bez reguły udev, która każe mu ignorować `303a:1001`.

### 4.5 Wgrywanie firmware

Port może mieć otwarty tylko jeden program. Dokumentacja opisuje kolejność:
1. `systemctl --user stop deskstation`;
2. `idf.py -p <port> flash`;
3. `systemctl --user start deskstation`.

## 5. Firmware (repo `display`)

### 5.1 Projekt

- Katalog `firmware/`: projekt ESP-IDF (najnowsza stabilna wersja, przypięta w planie), budowany przez `idf.py build`.
- Kompiluje te same `src/model`, `src/app`, `src/ui` i `src/assets` co wersja web. Wymieniona jest tylko platforma (`src/platform/esp/`) i sieć (`ds_net_usb.c`).
- Własny `lv_conf` dla ESP: `LV_COLOR_DEPTH 16`, pamięć LVGL i cache obrazów w PSRAM.

### 5.2 Sprzęt

Sterowniki z ESP Component Registry, w przypiętych wersjach:
- **Panel ST7262:** `esp_lcd` RGB, 800×480, RGB565, dwa bufory obrazu w PSRAM. Ustawienia według zaleceń Waveshare: PSRAM 120 MHz, linia cache danych 64 B, zegar piksela ok. 21 MHz.
- **Dotyk GT911:** I2C (GPIO8, GPIO9), przerwanie GPIO4, jako wejście LVGL.
- **Ekspander CH422G:**
  - podświetlenie (EXIO2, włączone);
  - reset dotyku (EXIO1);
  - wybór USB/CAN (EXIO5, USB).

### 5.3 Platforma (`ds_platform_esp.c`)

- **Czas:**
  - zegar systemowy ustawiany z tematu `clock` przy snapshocie i każdej jego zmianie (płytka nie ma Wi-Fi ani NTP);
  - bez połączenia warstwa „Brak połączenia” pokazuje ostatni znany czas, który biegnie dalej;
  - przed pierwszym połączeniem od włączenia „--:--”.
- **Token i adres:** brak. `ds_app` przy transporcie USB łączy się bez tokenu. Warstwa „Brak tokenu” dotyczy tylko web.
- **Pętla główna:** zadanie LVGL wywołuje `ds_app_tick` i `lv_timer_handler`, jak `main_web.c`.

### 5.4 Łącze (`ds_net_usb.c`)

- Implementuje `ds_net.h` nad ramkami z §3:
  - `ds_net_connect` czeka na port i wysyła `hello_device`;
  - wiadomości protokołu idą ramką `text`;
  - `ds_http_get` dla okładki zamienia się w `art_request`, a wynik wraca przez to samo wywołanie zwrotne (status, typ, dane).
- Odbiór działa w osobnym zadaniu FreeRTOS (sterownik `usb_serial_jtag`). Gotowe ramki trafiają przez kolejkę do pętli UI, więc logika ekranu zostaje jednowątkowa jak w web.
- Kodowanie ramek (COBS, CRC-32) jest wspólne dla firmware i testów na hoście. Daemon ma własną implementację w Pythonie. Obie sprawdzają te same próbki bajtów w `protocol/samples/usb/`.

### 5.5 Pamięć

- `ds_model_t` (ok. 270 KB) statycznie w PSRAM.
- Okładka:
  - limit pikseli źródła na ESP;
  - JPEG 640×640 dekodowany ze skalowaniem TJpgDec (`JD_USE_SCALE`, 1/2), bez pełnego bufora 1,2 MB;
  - PNG z limitem rozmiaru źródła;
  - bufor odbioru okładki (do 2 MiB) w PSRAM, zwalniany po dekodowaniu.
- Dekodowanie zostaje w pętli UI. Jeśli na sprzęcie da widoczne zacięcie, przechodzi do osobnego zadania.

### 5.6 Wygląd

Te same ekrany, style, fonty i ikony. Kolory 16-bitowe mogą dać pasy w gradientach; ocena na sprzęcie. Wzorce zrzutów na hoście zostają 32-bitowe.

## 6. Błędy i zachowanie

| Sytuacja | ESP | Daemon |
|---|---|---|
| Kabel odłączony | brak zasilania, ekran gaśnie | koniec klienta, wykrywanie od nowa |
| Komputer uśpiony, daemon zatrzymany | po 5 s bez pulsu czyszczenie treści i „Brak połączenia z daemonem”; po starcie daemona połączenie samo | przy zatrzymaniu `end` po ostatnim snapshocie bez treści |
| Blokada komputera | przyciemniony zegar (snapshot bez treści) | bramka jak dla WS |
| Restart ESP (np. po wgraniu) | nowe uzgodnienie | koniec klienta, ponowne wykrycie bez restartu usługi |
| Zepsute ramki | odrzucenie, przy serii nowe uzgodnienie | jak ESP |
| Płytka nie odbiera | — | po przekroczeniu bufora wyjściowego rozłączenie |
| Obce urządzenie `303a:1001` | — | brak uzgodnienia w 3 s, port ignorowany do odłączenia, nic nie wysłane |

## 7. Testy i weryfikacja

- **Daemon (pytest, bez sprzętu):**
  - transport USB na parze pseudo-terminali;
  - ramki: CRC, COBS, odsynchronizowanie, limity;
  - uzgodnienie: zły znacznik, brak odpowiedzi, `busy`, wersja;
  - puls i rozłączenie;
  - blokada, snapshot i `end` przez kabel;
  - okładka 200, 404, 423 i limit;
  - obcy port nie dostaje żadnego bajtu;
  - fail-closed przy blokadzie w trakcie wysyłki;
  - `close_all` z klientem USB;
  - istniejące testy WS bez zmian.
- **Display (host, ASan i UBSan):**
  - `ds_net_usb` z atrapą strumienia bajtów (ramki, uzgodnienie, puls, okładka, zerwanie);
  - wspólne próbki bajtów z daemonem.
- **Firmware:** `idf.py build` przechodzi na pc30 (agenci, bez sprzętu).
- **Weryfikacja ręczna na Latitude** z płytką i daemonem, w sesji Claude na Latitude:
  - start i ekrany;
  - dotyk i akcje;
  - powiadomienia;
  - okładka;
  - blokada;
  - zatrzymanie i start daemona;
  - odłączenie kabla;
  - restart ESP;
  - wgranie firmware według §4.5.

## 8. Kroki użytkownika

1. **Latitude, z `sudo`, jednorazowo:**
   - reguła udev ignorująca `303a:1001` w ModemManagerze;
   - użytkownik w grupie `dialout`, jeśli go tam nie ma (z ponownym zalogowaniem).

   To samo na pc30 przed podłączeniem płytki tam: na pc30 grupa już jest, ModemManager działa.
2. **Latitude:**
   - instalacja ESP-IDF (wersja z planu);
   - `git pull` obu repo;
   - usługa daemona z gałęzi etapu;
   - płytka w natywnym porcie USB.
3. **Sesja Claude na Latitude:** wgranie firmware i weryfikacja ręczna.
