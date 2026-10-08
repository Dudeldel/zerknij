/*
 * Atrapa portu łącza USB (ds_link_port_t) dla testów host: bufory w pamięci.
 * Bajty „od daemona” podaje test (surowe albo jako ramki), bajty zapisane przez
 * łącze są zapamiętywane i dekodowane na ramki przez ds_link_frame.
 */
#ifndef DS_FAKE_PORT_H
#define DS_FAKE_PORT_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "link/ds_link_port.h"

typedef struct {
    uint8_t type;
    uint8_t *payload; /* malloc, co najmniej 1 B */
    size_t len;
} ds_fake_frame_t;

/* Port do ds_link_init. */
const ds_link_port_t *ds_fake_port(void);
/* Ten sam port bez overflowed (NULL), jak port, który nie gubi bajtów. */
const ds_link_port_t *ds_fake_port_no_overflow(void);
/* Znacznik zgubionych bajtów; overflowed zwraca go i zeruje (reset też zeruje). */
void ds_fake_port_set_overflow(bool overflow);
/* Luka w odbiorze na obecnym końcu rx: odczyt bajtów podanych później ustawia
 * najpierw znacznik zgubionych bajtów (jeden odczyt nie przechodzi przez lukę). */
void ds_fake_port_mark_lost(void);

/* Zwalnia bufory, zapis bez limitu. */
void ds_fake_port_reset(void);

/* Najwięcej bajtów przyjmowanych przez jedno write (0: port nic nie przyjmuje). */
void ds_fake_port_set_write_cap(size_t cap);
/* Najwięcej bajtów przyjętych łącznie, od tego wywołania (SIZE_MAX: bez limitu). */
void ds_fake_port_set_write_budget(size_t budget);

/* Bajty do odczytu przez łącze (na końcu kolejki). */
void ds_fake_port_feed(const uint8_t *data, size_t len);
/* Ramka zakodowana przez ds_link_encode (z końcowym 0x00). */
void ds_fake_port_feed_frame(uint8_t type, const uint8_t *payload, size_t len);
/* Bajty jeszcze nieodczytane przez łącze. */
size_t ds_fake_port_rx_left(void);
/* Liczba wywołań read z niepustym wynikiem. */
int ds_fake_port_read_calls(void);

/* Wszystkie bajty zapisane przez łącze od ostatniego tx_clear. */
const uint8_t *ds_fake_port_tx(size_t *len);
void ds_fake_port_tx_clear(void);

/* Ramki zdekodowane z zapisanych bajtów (od najstarszej). */
int ds_fake_port_frame_count(void);
const ds_fake_frame_t *ds_fake_port_frame(int i);
/* Błędy dekodera przy zapisanych bajtach (ma być 0). */
int ds_fake_port_tx_errors(void);

#endif /* DS_FAKE_PORT_H */
