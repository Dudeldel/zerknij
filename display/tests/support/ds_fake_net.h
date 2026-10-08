/*
 * Atrapa ds_net.h dla testów host: zapamiętuje adresy i wysłane ramki,
 * zdarzenia połączenia i odpowiedzi HTTP wywołuje test.
 */
#ifndef DS_FAKE_NET_H
#define DS_FAKE_NET_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "ds_net.h"

#define DS_FAKE_NET_MAX_SENT 64
#define DS_FAKE_NET_MAX_HTTP 8

/* Zeruje stan atrapy (zwalnia zapamiętane ramki, porzuca żądania HTTP). */
void ds_fake_net_reset(void);

/* Liczba wywołań ds_net_connect i adres ostatniego. */
int ds_fake_net_connect_count(void);
const char *ds_fake_net_last_url(void);
/* Kolejne ds_net_connect zwracają false (bez on_close). */
void ds_fake_net_set_connect_fails(bool fails);
/* Połączenie otwarte (po on_open, przed zamknięciem). */
bool ds_fake_net_is_open(void);
/* Liczba wywołań ds_net_close. */
int ds_fake_net_close_count(void);

/* Zdarzenia od „serwera” dla bieżącego połączenia. */
void ds_fake_net_open(void);
void ds_fake_net_message(const char *text);
void ds_fake_net_closed(int code);

/* Surowe handlery ostatniego ds_net_connect, wołane w dowolnym stanie
 * (spóźnione albo podwójne zdarzenia); bez zmiany stanu atrapy. */
void ds_fake_net_raw_open(void);
void ds_fake_net_raw_message(const char *text);
void ds_fake_net_raw_close(int code);

/* Wynik ds_net_needs_token (domyślnie i po reset true). */
void ds_fake_net_set_needs_token(bool needs);
/* Liczba wywołań ds_net_poll. */
int ds_fake_net_poll_count(void);

/* Wysłane ramki (kopie zakończone NUL), od najstarszej. */
int ds_fake_net_sent_count(void);
const char *ds_fake_net_sent(int i);

/* Żądania HTTP czekające na odpowiedź. */
int ds_fake_net_http_count(void);
const char *ds_fake_net_http_url(int i);
/* Odpowiada na najstarsze żądanie (cb wołane raz). */
void ds_fake_net_http_respond(int status, const uint8_t *data, size_t len,
                              const char *content_type);

#endif /* DS_FAKE_NET_H */
