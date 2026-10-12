/*
 * Web platform (Emscripten): time from the browser, token from the page URL's
 * `token` parameter, daemon address from `location.host` (the page is served from the daemon's
 * /ui/, so the same host and port).
 */
#define _POSIX_C_SOURCE 200809L

#include <stdio.h>
#include <time.h>

#include <emscripten.h>

#include "ds_platform.h"

/* Buffers for strings from the browser: filled once, on first read. */
#define DS_WEB_TEXT_CAP 256

EM_JS_DEPS(ds_platform_web, "$stringToUTF8,$lengthBytesUTF8");

/*
 * Copies a JS string into a C buffer. Returns the length in UTF-8 bytes or -1 when the
 * string does not fit in the buffer (the buffer is then empty: a truncated token would be
 * wrong anyway).
 */
EM_JS(int, ds_web_copy_param, (int which, char *buf, int cap), {
    var s = "";
    try {
        if (which === 0) {
            s = new URLSearchParams(location.search).get("token") || "";
        } else {
            s = location.host || "";
        }
    } catch (e) {
        s = "";
    }
    var n = lengthBytesUTF8(s);
    if (n + 1 > cap) {
        HEAPU8[buf] = 0;
        return -1;
    }
    stringToUTF8(s, buf, cap);
    return n;
});

static char s_token[DS_WEB_TEXT_CAP];
static char s_origin[DS_WEB_TEXT_CAP];
static int s_token_read;
static int s_origin_read;

uint32_t ds_platform_ms(void)
{
    /* Milliseconds since page start; truncation to 32 bits gives wraparound. */
    return (uint32_t)(uint64_t)emscripten_get_now();
}

int64_t ds_platform_epoch(void)
{
    return (int64_t)time(NULL);
}

void ds_platform_local_hhmm(char out[6])
{
    /* Browser time zone (Emscripten takes it from Intl). */
    time_t t = time(NULL);
    struct tm tm;
    if (localtime_r(&t, &tm) == NULL) {
        snprintf(out, 6, "--:--");
        return;
    }
    snprintf(out, 6, "%02d:%02d", tm.tm_hour % 100, tm.tm_min % 100);
}

const char *ds_platform_token(void)
{
    if (!s_token_read) {
        if (ds_web_copy_param(0, s_token, (int)sizeof s_token) < 0) {
            printf("ds: token za długi, pomijam\n");
        }
        s_token_read = 1;
    }
    return s_token;
}

const char *ds_platform_origin(void)
{
    if (!s_origin_read) {
        if (ds_web_copy_param(1, s_origin, (int)sizeof s_origin) < 0) {
            printf("ds: adres strony za długi, pomijam\n");
        }
        s_origin_read = 1;
    }
    return s_origin;
}
