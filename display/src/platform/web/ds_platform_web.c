/*
 * Platforma web (Emscripten): czas z przeglądarki, token z parametru `token`
 * adresu strony, adres daemona z `location.host` (strona przychodzi z /ui/
 * daemona, więc ten sam host i port).
 */
#define _POSIX_C_SOURCE 200809L

#include <stdio.h>
#include <time.h>

#include <emscripten.h>

#include "ds_platform.h"

/* Bufory na napisy z przeglądarki: wypełniane raz, przy pierwszym odczycie. */
#define DS_WEB_TEXT_CAP 256

EM_JS_DEPS(ds_platform_web, "$stringToUTF8,$lengthBytesUTF8");

/*
 * Kopiuje napis JS do bufora C. Zwraca długość w bajtach UTF-8 albo -1, gdy
 * napis nie mieści się w buforze (wtedy bufor jest pusty: ucięty token byłby
 * i tak błędny).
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
    /* Milisekundy od startu strony; obcięcie do 32 bitów daje zawijanie. */
    return (uint32_t)(uint64_t)emscripten_get_now();
}

int64_t ds_platform_epoch(void)
{
    return (int64_t)time(NULL);
}

void ds_platform_local_hhmm(char out[6])
{
    /* Strefa czasowa przeglądarki (Emscripten bierze ją z Intl). */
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
