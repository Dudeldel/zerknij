# Sesja na Latitude: ekran ESP32-S3 przez USB (K2, E6)

Instrukcja dla sesji Claude na `jdud-Latitude-5420`. Ta sesja wgrywa firmware na płytkę Waveshare ESP32-S3-Touch-LCD-7 i razem z użytkownikiem sprawdza ekran przy płytce. Kod obu repo jest gotowy i przeszedł przeglądy (pc30, 2026-10-06), ale nigdy nie działał na sprzęcie.

## Gdzie co jest

| Co | Ścieżka na Latitude | Gałąź |
|---|---|---|
| display (to repo) | `~/Pulpit/deskstation-display` | `feat/esp` |
| daemon | `~/Pulpit/deskstation-daemon` | `feat/ekran-usb` |
| ESP-IDF v6.1 | `~/esp/esp-idf`, narzędzia w `~/.espressif` | tag `v6.1` |

Przeczytaj przed pracą:

1. `CLAUDE.md` obu repo. W daemonie najważniejsze są sekcje „Stan prac” (wpis „Ekran ESP przez USB”) i „Ustalenia z użytkownikiem”. W display najważniejsza jest sekcja „Firmware ESP”.
2. Plan `~/Pulpit/deskstation-daemon/docs/superpowers/plans/2026-10-06-display-esp.md`:
   - „Kontrakt łącza USB (wersja 1)”;
   - zadanie E6, w tym punkt 5 (lista z przeglądów);
   - „Kroki użytkownika” K2 i K3;
   - „Weryfikacja ręczna”;
   - „Uwagi wobec specu”, zwłaszcza punkt 15 (zmiany kontraktu z przeglądów).
3. Spec `~/Pulpit/deskstation-daemon/docs/superpowers/specs/2026-10-06-display-esp-design.md`, jeśli potrzebny jest kontekst decyzji.
4. Daemon, `docs/setup.md`, sekcja „Ekran USB (ESP32-S3)”: reguła udev, wgrywanie, kontrola i rozwiązywanie problemów.

## Zasady sesji

- **`sudo` wykonuje użytkownik.** Podaj polecenie i poczekaj.
- **Sekrety:** nie czytaj `~/.config/deskstation/` ani `~/.config/deskstation-v1/`.
- **Zakres:** robisz tylko to, o co prosi użytkownik i co jest w planie. Bez nowych funkcji.
- **Decyzje użytkownika:** zmiany kontraktu łącza, progów i zachowań widocznych dla użytkownika najpierw opisz i zapytaj. Należy do nich np. reguła „5 złych ramek w 10 s”.
- **Wgrywanie tylko przy zatrzymanej usłudze.** Daemon po uzgodnieniu trzyma port na wyłączność (`TIOCEXCL`).
- **Port `UART` płytki** (mostek CH343, drugi kabel) służy tylko do logów. Otwarcie `idf.py monitor` resetuje płytkę.
- **Commity** po polsku (`fix(firmware): …`), `git add` z jawnymi ścieżkami, z liniami atrybucji tej sesji, wypychane na gałęzie etapu. **Nie scalaj do `main`**: o scaleniu decyduje użytkownik po weryfikacji, a pc30 potem pobiera zmiany.

## K2: przygotowanie (kroki użytkownika)

Sprawdź, co już jest zrobione, i poprowadź użytkownika przez brakujące punkty:

```bash
ls /etc/udev/rules.d/70-deskstation-esp.rules                    # 1. reguła udev
ls ~/esp/esp-idf/export.sh && git -C ~/esp/esp-idf describe --tags  # 2. ESP-IDF v6.1
git -C ~/Pulpit/deskstation-display branch --show-current        # 3a. feat/esp
git -C ~/Pulpit/deskstation-daemon branch --show-current         # 3b. feat/ekran-usb
lsusb | grep -i 303a                                             # 4. płytka w porcie USB (303a:1001)
```

1. **Reguła udev (z `sudo`).** Treść jest w `docs/setup.md` daemona. Potem `sudo udevadm control --reload-rules && sudo udevadm trigger` i ponowne wpięcie kabla.
2. **ESP-IDF v6.1:**

   ```bash
   git clone -b v6.1 --recursive --depth 1 --shallow-submodules https://github.com/espressif/esp-idf.git ~/esp/esp-idf
   ~/esp/esp-idf/install.sh esp32s3
   ```

   `install.sh` potrzebuje modułu `venv`. Jeśli go brakuje, użytkownik instaluje `sudo apt install python3-venv` (Ubuntu 24.04, Python 3.12). Obejście bez `sudo`, użyte na pc30: dowiązanie `~/esp/bin/python3` do Pythona 3.12 z uv i `PATH=$HOME/esp/bin:$PATH` przed `install.sh` i `export.sh`.
3. **Repozytoria:**
   - display: `git fetch && git switch feat/esp && git pull`. Jeśli repo nie ma, sklonuj je: `git clone git@github.com:Dudeldel/deskstation-display.git ~/Pulpit/deskstation-display` (wymaga klucza SSH albo `gh auth login`);
   - daemon: `git fetch && git switch feat/ekran-usb && git pull && uv sync`, potem `uv run deskstation install-service && systemctl --user restart deskstation`.
4. **Płytka** w natywnym porcie `USB` (nie `UART`).

Kontrola po K2: `uv run deskstation doctor` (w repo daemona) pokazuje linie „ekran USB” i „ekran USB: ModemManager”. Przed wgraniem firmware „ekran USB” może jeszcze nie być podłączony.

## E6: budowanie i wgrywanie

Z katalogu repo display (Latitude nie ma minikube, ale `-j8` wystarcza):

```bash
. ~/esp/esp-idf/export.sh
idf.py -C firmware -B firmware/build set-target esp32s3   # tylko pierwszy raz: sdkconfig, komponenty z rejestru
cmake --build firmware/build -j8
ls /dev/ttyACM*                                           # port płytki
systemctl --user stop deskstation
idf.py -C firmware -B firmware/build -p /dev/ttyACM0 flash
systemctl --user start deskstation
```

Jeśli wgrywanie nie złapie płytki: przytrzymaj BOOT, naciśnij RST i ponów `flash`.

Testy host na Latitude zawsze z próbkami daemona. Narzędzia bez `sudo`: `uv tool install cmake ninja`.

```bash
cmake -B build-host -G Ninja -DDS_PLATFORM=host -DDS_PROTOCOL_DIR=$HOME/Pulpit/deskstation-daemon/protocol
cmake --build build-host -j8 && ctest --test-dir build-host --output-on-failure
```

## E6: kolejność uruchamiania

Zgodnie z wymaganiem 2 zadania E6, każdy etap potwierdza użytkownik przy płytce:

1. **Podświetlenie i obraz:** kolory jak w wersji web, bez przesunięcia i pływania.
2. **Dotyk:** kierunki osi.
3. **Łącze:** `doctor` pokazuje „podłączony”, a ekran ma dane.
4. **Wydajność:** karuzela i okładka.

Poprawki płytki (bity CH422G, kierunki dotyku, timingi panelu) idą do `firmware/` z opisem w commicie. Wzorzec to demo Waveshare `examples/ESP-IDF/09_lvgl_v9_demo` (commit `bc51a84`), na którym oparto ustawienia.

## Weryfikacja

1. **Tabela „Weryfikacja ręczna” z planu (17 kroków).** Wyniki wpisz do `docs/verification.md` daemona, sekcja „Ekran USB (ESP)”, kolumna `jdud-Latitude-5420`. Commit idzie na `feat/ekran-usb`. W terminalu obok: `uv run deskstation watch`.
2. **Lista z przeglądów** (plan, E6 punkt 5). Najważniejsze:
   - **złe ramki po uzgodnieniu:** `journalctl --user -u deskstation | grep usb_display`, licz `crc`, `cobs` i `short`. Zrób też test przeciążenia: zmiana utworu z dużą okładką w trakcie animacji karuzeli. Przy złych ramkach decyzję podejmuje użytkownik (patrz niżej);
   - zamknięcia 1011 (znacznik przepełnienia odbioru na ESP);
   - pływanie obrazu przy pobieraniu okładki, EXIO5 a USB (`dmesg` bez rozłączeń), adres dotyku 0x5D, czas startu ≤ 10 s z testem PSRAM;
   - pomiar pamięci jednorazowym logiem na UART: wolna PSRAM, największy blok, minimum wewnętrznej sterty.

## Znane ryzyka (z przeglądów na pc30)

- **Gubienie bajtów przy odbiorze.**
  - Przerwanie USB-Serial-JTAG w ESP-IDF zawsze opróżnia FIFO i gubi bajty przy pełnym pierścieniu sterownika (16 KiB), bez wstrzymywania komputera.
  - Przepełnienie `StreamBuffer` (512 KiB) jest wykrywane: łącze zamyka się kodem 1011, ekran się czyści i łączy od nowa.
  - Utrata w samym pierścieniu sterownika nie jest wykrywana i daje tylko złe ramki.
  - Jeśli na sprzęcie pojawiają się złe ramki, do decyzji użytkownika są dwie opcje: ESP zamyka łącze po pierwszej złej ramce zamiast po 5 w 10 s, albo wyższy priorytet zadania odbioru.
- **`g_usb_print = false`** na początku `app_main` jest jedyną ochroną łącza przed logami: bez tej linii każdy `printf` i log szedłby na port łącza. Nie usuwaj jej i nie przenoś niżej.
- **Błąd `ds_board_init`** kończy `app_main` bez ponowienia, więc płytka milczy do resetu. Czy dodać `esp_restart()`, decyduje użytkownik.
- **Okładka blisko 2 MiB** to szczyt PSRAM (realloc dekodera). Brak pamięci daje okładkę ze statusem 0, nie awarię łącza.

## Po weryfikacji

1. Poprawki i wyniki wypchnięte na `feat/esp` (display) i `feat/ekran-usb` (daemon).
2. Wpis w „Stan prac” w `CLAUDE.md` daemona: wynik E6 i co zostało.
3. O scaleniu obu repo do `main` decyduje użytkownik. Potem pc30 pobiera zmiany (`git pull`), przebudowuje `build-web` i restartuje usługę.
