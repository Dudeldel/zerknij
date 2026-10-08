/*
 * Łącze USB z daemonem po stronie ekranu (plan ekranu ESP, zadanie E2;
 * „Kontrakt łącza USB (wersja 1)”). Singleton bez wątków: wszystko dzieje się
 * w ds_link_poll, które woła pętla główna (przez ds_net_poll z ds_app_tick).
 *
 * Model jak w ds_net.h (WebSocket): ds_link_connect zaczyna łączenie (powitania
 * co 1 s bez limitu czasu), potem on_open albo on_close; w stanie otwartym
 * ramki text idą do on_message, a okładki przez ds_link_art_get. Wywołania
 * zwrotne tylko z ds_link_poll, nigdy z wnętrza pozostałych funkcji ds_link_*.
 *
 * Wywołania zwrotne mogą wołać ds_link_send_text, ds_link_art_get, ds_link_close
 * i ds_link_connect. Po ds_link_close albo ds_link_connect z wnętrza wywołania
 * reszta bajtów odczytanych w tym ds_link_poll jest pomijana.
 *
 * Logi tylko ze stałych (zdarzenie, kody, liczby), nigdy z treścią ramek.
 */
#ifndef DS_LINK_H
#define DS_LINK_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "ds_net.h"
#include "link/ds_link_port.h"

/* Czasy (ms) i liczniki z kontraktu. */
#define DS_LINK_HELLO_INTERVAL_MS 1000u
#define DS_LINK_IDLE_TIMEOUT_MS 5000u
#define DS_LINK_BAD_FRAMES_MAX 5u
#define DS_LINK_BAD_FRAMES_WINDOW_MS 10000u
/* Kolejka wyjściowa (zakodowane ramki czekające na port). */
#define DS_LINK_OUT_MAX (64u * 1024u)
#define DS_LINK_ART_PENDING_MAX 4u
/* Limit czasu prośby o okładkę, od wpisania do kolejki (status 0 po nim). */
#define DS_LINK_ART_TIMEOUT_MS 60000u
/* Najwięcej bajtów czytanych z portu w jednym ds_link_poll. */
#define DS_LINK_POLL_READ_MAX (256u * 1024u)

/* Kody zamknięcia (on_close). Kod z ramki end przechodzi bez zmian. */
#define DS_LINK_CLOSE_IDLE 1006
#define DS_LINK_CLOSE_PROTOCOL 1002
#define DS_LINK_CLOSE_OVERFLOW 1011
#define DS_LINK_CLOSE_BUSY 4002
#define DS_LINK_CLOSE_VERSION 4003

/*
 * Port (kopiowany), wersja firmware do hello_device (ASCII 0x20–0x7E, 1–32 B;
 * kopiowana) i ziarno numeru próby (losowe po włączeniu). Ponowne wywołanie
 * zaczyna od nowa: połączenie i oczekujące okładki porzucone bez wywołań.
 * Pamięć ze sterty: kolejka DS_LINK_OUT_MAX, bufor odczytu i dekoder ramek.
 */
void ds_link_init(const ds_link_port_t *port, const char *firmware, uint32_t attempt_seed);

/*
 * Zaczyna łączenie (poprzednie połączenie zamyka bez on_close): nowy numer
 * próby, bajt 0x00 i hello_device od razu, potem co DS_LINK_HELLO_INTERVAL_MS
 * aż do hello_reply z tym numerem (ok: on_open, busy: on_close(4002),
 * version: on_close(4003)) albo ds_link_close. false bez ds_link_init albo przy
 * wersji firmware, której nie da się wysłać (wtedy bez on_close).
 */
bool ds_link_connect(const ds_net_handlers_t *h);

/* Ramka text; false poza stanem otwartym albo przy przepełnieniu kolejki
 * (wtedy on_close(1011) w najbliższym ds_link_poll). */
bool ds_link_send_text(const char *text, size_t len);

/* Zamyka bez on_close. Oczekujące okładki dostają status 0 w najbliższym ds_link_poll. */
void ds_link_close(void);

/*
 * Prośba o okładkę (art_request z rosnącym numerem). false poza stanem
 * otwartym, przy DS_LINK_ART_PENDING_MAX oczekujących albo przy przepełnieniu
 * kolejki (wtedy cb niewywołane). Po true cb dokładnie raz: art_reply z tym
 * numerem (dane i typ tylko przy 200, ważne w trakcie wywołania), albo status
 * 0 bez danych w najbliższym ds_link_poll po zamknięciu (każdym; po on_close),
 * po zepsutej ramce w stanie otwartym (najstarsza oczekująca prośba: zgubiona
 * ramka mogła być jej odpowiedzią, bo daemon odpowiada po kolei) albo po
 * DS_LINK_ART_TIMEOUT_MS od wpisania prośby. Spóźniona odpowiedź jest pomijana.
 */
bool ds_link_art_get(ds_http_cb cb, void *user);

/*
 * Wywołania zwrotne odłożone z poprzednich zdarzeń (najpierw on_close, potem
 * okładki ze statusem 0, także po limicie czasu), odczyt z portu (do
 * DS_LINK_POLL_READ_MAX), czasy (ds_platform_ms) i zapis kolejki do portu,
 * ile przyjmie. Gdy port zgłosi zgubione bajty odbioru (port.overflowed),
 * łączenie albo połączenie kończy się on_close(1011), a reszta bajtów z portu
 * w tym poll jest pomijana. Bez ds_link_init nic nie robi.
 */
void ds_link_poll(void);

#endif /* DS_LINK_H */
