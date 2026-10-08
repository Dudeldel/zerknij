/* Kopia tekstu UTF-8 do bufora o stałym rozmiarze (opis w ds_text.h). */
#include "model/ds_text.h"

#include <string.h>

static const char k_ellipsis[] = "\xe2\x80\xa6"; /* … */
#define ELLIPSIS_LEN 3u

/*
 * Długość poprawnej sekwencji UTF-8 zaczynającej się w s (RFC 3629: bez
 * nadmiarowych kodowań, surogatów i znaków ponad U+10FFFF), albo 0, gdy
 * sekwencja jest niepoprawna. Nie czyta za NUL kończącym napis.
 */
static size_t utf8_seq_len(const unsigned char *s)
{
    unsigned char c = s[0];
    if (c < 0x80) {
        return 1;
    }
    size_t n;
    unsigned char lo = 0x80, hi = 0xbf; /* zakres drugiego bajtu */
    if (c >= 0xc2 && c <= 0xdf) {
        n = 2;
    } else if (c >= 0xe0 && c <= 0xef) {
        n = 3;
        if (c == 0xe0) {
            lo = 0xa0; /* nadmiarowe kodowanie */
        } else if (c == 0xed) {
            hi = 0x9f; /* surogaty U+D800..U+DFFF */
        }
    } else if (c >= 0xf0 && c <= 0xf4) {
        n = 4;
        if (c == 0xf0) {
            lo = 0x90; /* nadmiarowe kodowanie */
        } else if (c == 0xf4) {
            hi = 0x8f; /* ponad U+10FFFF */
        }
    } else {
        return 0;
    }
    /* NUL jest poza każdym zakresem, więc sprawdzanie kończy się najpóźniej na nim. */
    if (s[1] < lo || s[1] > hi) {
        return 0;
    }
    for (size_t i = 2; i < n; i++) {
        if (s[i] < 0x80 || s[i] > 0xbf) {
            return 0;
        }
    }
    return n;
}

size_t ds_text_copy(char *dst, size_t cap, const char *src)
{
    if (dst == NULL || cap == 0) {
        return 0;
    }
    if (src == NULL) {
        dst[0] = '\0';
        return 0;
    }

    const unsigned char *s = (const unsigned char *)src;
    size_t room = cap - 1; /* bajty na tekst bez NUL */
    size_t out = 0;
    /* Najdłuższy zapisany początek (na granicy znaku), po którym zmieści się "…". */
    size_t mark = 0;

    while (*s != '\0') {
        size_t n = utf8_seq_len(s);
        size_t out_n = n == 0 ? 1 : n;
        if (out + out_n > room) {
            /* Nie mieści się: przycięcie do znacznika i "…", gdy jest na nie miejsce. */
            if (room >= ELLIPSIS_LEN) {
                memcpy(dst + mark, k_ellipsis, ELLIPSIS_LEN);
                out = mark + ELLIPSIS_LEN;
            }
            break;
        }
        if (n == 0) {
            dst[out] = '?';
            s += 1;
        } else {
            memcpy(dst + out, s, n);
            s += n;
        }
        out += out_n;
        if (out + ELLIPSIS_LEN <= room) {
            mark = out;
        }
    }
    dst[out] = '\0';
    return out;
}
