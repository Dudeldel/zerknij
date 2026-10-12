/*
 * Platform layer: time, token and daemon address.
 *
 * The only platform-dependent layer. Implementations: host (tests, state
 * set from tests), web (Emscripten, task 3), later ESP.
 */
#ifndef DS_PLATFORM_H
#define DS_PLATFORM_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Monotonic time in milliseconds (wraps around after about 49 days). */
uint32_t ds_platform_ms(void);

/* Unix time in seconds. */
int64_t ds_platform_epoch(void);

/* Local time as "HH:MM" NUL-terminated. The only source of local time:
 * the rest of the code does not call localtime or depend on TZ (the host sets TZ
 * to Europe/Warsaw on every call). */
void ds_platform_local_hhmm(char out[6]);

/* Daemon API token (empty string when missing). */
const char *ds_platform_token(void);

/* Daemon address as host:port, e.g. "127.0.0.1:8765". */
const char *ds_platform_origin(void);

#if defined(DS_PLATFORM_HOST)
/* Host only: time state set in tests. */
void ds_platform_host_set_ms(uint32_t ms);
void ds_platform_host_set_epoch(int64_t epoch);
/* Token returned by ds_platform_token; NULL restores the default "test". */
void ds_platform_host_set_token(const char *token);
#endif

#ifdef __cplusplus
}
#endif

#endif /* DS_PLATFORM_H */
