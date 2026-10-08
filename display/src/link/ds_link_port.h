/*
 * Port szeregowy łącza USB (plan ekranu ESP, zadanie E2). Firmware podaje
 * natywny port USB płytki (USB Serial/JTAG albo CDC), testy atrapę w pamięci.
 * Wszystkie funkcje bez czekania.
 */
#ifndef DS_LINK_PORT_H
#define DS_LINK_PORT_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef struct {
    /* Przyjmuje do len B; wynik to liczba przyjętych bajtów, 0 przy pełnym buforze. */
    size_t (*write)(const uint8_t *data, size_t len);
    /* Czyta do cap B tego, co już przyszło; 0, gdy nic nie czeka. */
    size_t (*read)(uint8_t *buf, size_t cap);
    /*
     * Opcjonalne (NULL: port nie gubi bajtów). true, gdy od poprzedniego
     * wywołania port zgubił odebrane bajty (pełny bufor odbioru); wywołanie
     * zeruje znacznik. ds_link_poll zamyka wtedy łącze kodem 1011.
     */
    bool (*overflowed)(void);
} ds_link_port_t;

#endif /* DS_LINK_PORT_H */
