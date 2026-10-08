/*
 * Warstwa platformy: czas, token i adres daemona.
 *
 * Jedyna warstwa zależna od platformy. Implementacje: host (testy, stan
 * ustawiany z testów), web (Emscripten, zadanie 3), później ESP.
 */
#ifndef DS_PLATFORM_H
#define DS_PLATFORM_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Czas monotoniczny w milisekundach (zawija się po ok. 49 dniach). */
uint32_t ds_platform_ms(void);

/* Czas uniksowy w sekundach. */
int64_t ds_platform_epoch(void);

/* Godzina lokalna jako "HH:MM" zakończone NUL. Jedyne źródło czasu lokalnego:
 * reszta kodu nie woła localtime ani nie zależy od TZ (host ustawia TZ
 * na Europe/Warsaw przy każdym wywołaniu). */
void ds_platform_local_hhmm(char out[6]);

/* Token API daemona (pusty napis, gdy brak). */
const char *ds_platform_token(void);

/* Adres daemona jako host:port, np. "127.0.0.1:8765". */
const char *ds_platform_origin(void);

#if defined(DS_PLATFORM_HOST)
/* Tylko host: stan czasu ustawiany w testach. */
void ds_platform_host_set_ms(uint32_t ms);
void ds_platform_host_set_epoch(int64_t epoch);
/* Token zwracany przez ds_platform_token; NULL przywraca domyślny "test". */
void ds_platform_host_set_token(const char *token);
#endif

#ifdef __cplusplus
}
#endif

#endif /* DS_PLATFORM_H */
