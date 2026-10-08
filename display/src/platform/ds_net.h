/*
 * Sieć: jeden WebSocket do daemona i żądania HTTP GET.
 *
 * Implementacje: web (ds_net_web.c, emscripten_websocket_* i emscripten_fetch),
 * USB na ESP (src/link/ds_net_usb.c przez ds_link_*, adresy pomijane),
 * host (atrapa tests/support/ds_fake_net.c sterowana z testów). Wszystkie
 * wywołania zwrotne przychodzą z pętli głównej (web: zdarzenia przeglądarki,
 * USB: ds_net_poll), nigdy z wnętrza pozostałych funkcji ds_net_* ani
 * ds_http_get (bez wątków).
 */
#ifndef DS_NET_H
#define DS_NET_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    void (*on_open)(void *user);
    /* Ramka tekstowa; text nie musi kończyć się NUL. */
    void (*on_message)(void *user, const char *text, size_t len);
    /* Zamknięcie albo nieudane otwarcie (code jak w WebSocket, np. 1006, 4001). */
    void (*on_close)(void *user, int code);
    void *user;
} ds_net_handlers_t;

/*
 * Otwiera połączenie (poprzednie zamyka bez on_close). Adres zawiera token:
 * nie trafia do logów. false: nie udało się nawet zacząć (wtedy bez on_close).
 * Po true przychodzi on_open albo on_close.
 */
bool ds_net_connect(const char *url, const ds_net_handlers_t *h);

/* Wysyła ramkę tekstową; false bez otwartego połączenia albo przy błędzie. */
bool ds_net_send(const char *text, size_t len);

/* Zamyka połączenie bez wywołania on_close. */
void ds_net_close(void);

/*
 * Wynik HTTP: status 0 przy błędzie sieci albo limicie czasu (data NULL).
 * data i content_type ważne tylko w trakcie wywołania; content_type może być "".
 */
typedef void (*ds_http_cb)(void *user, int status, const uint8_t *data, size_t len,
                           const char *content_type);

/* GET; cb wołane dokładnie raz, jeśli zwraca true. Adres z tokenem: bez logów. */
bool ds_http_get(const char *url, ds_http_cb cb, void *user);

/* Czy połączenie wymaga tokenu API (web: true, USB: false). */
bool ds_net_needs_token(void);

/* Wołane na początku ds_app_tick: USB czyta port i wywołuje zdarzenia, web nic nie robi. */
void ds_net_poll(void);

#ifdef __cplusplus
}
#endif

#endif /* DS_NET_H */
