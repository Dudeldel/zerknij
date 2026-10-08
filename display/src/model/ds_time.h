/*
 * Czas ISO 8601 z protokołu daemona.
 */
#ifndef DS_TIME_H
#define DS_TIME_H

#include <stdbool.h>
#include <stdint.h>

/*
 * Postać YYYY-MM-DDTHH:MM[:SS[.ffffff]](Z|±HH:MM) na czas uniksowy w sekundach
 * (ułamek sekund odrzucany). Niepoprawna data, godzina, strefa albo znaki
 * po końcu napisu dają false, a *out zostaje bez zmian.
 */
bool ds_iso8601_to_epoch(const char *s, int64_t *out);

#endif /* DS_TIME_H */
