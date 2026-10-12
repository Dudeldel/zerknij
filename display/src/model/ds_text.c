/* Copy of UTF-8 text into a fixed-size buffer (description in ds_text.h). */
#include "model/ds_text.h"

#include <string.h>

static const char k_ellipsis[] = "\xe2\x80\xa6"; /* … */
#define ELLIPSIS_LEN 3u

/*
 * Length of a valid UTF-8 sequence starting at s (RFC 3629: no
 * overlong encodings, surrogates or characters above U+10FFFF), or 0 when the
 * sequence is invalid. Does not read past the NUL terminating the string.
 */
static size_t utf8_seq_len(const unsigned char *s)
{
    unsigned char c = s[0];
    if (c < 0x80) {
        return 1;
    }
    size_t n;
    unsigned char lo = 0x80, hi = 0xbf; /* range of the second byte */
    if (c >= 0xc2 && c <= 0xdf) {
        n = 2;
    } else if (c >= 0xe0 && c <= 0xef) {
        n = 3;
        if (c == 0xe0) {
            lo = 0xa0; /* overlong encoding */
        } else if (c == 0xed) {
            hi = 0x9f; /* surrogates U+D800..U+DFFF */
        }
    } else if (c >= 0xf0 && c <= 0xf4) {
        n = 4;
        if (c == 0xf0) {
            lo = 0x90; /* overlong encoding */
        } else if (c == 0xf4) {
            hi = 0x8f; /* above U+10FFFF */
        }
    } else {
        return 0;
    }
    /* NUL is outside every range, so the check ends at it at the latest. */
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
    size_t room = cap - 1; /* bytes for text without NUL */
    size_t out = 0;
    /* Longest written prefix (at a character boundary) after which "…" still fits. */
    size_t mark = 0;

    while (*s != '\0') {
        size_t n = utf8_seq_len(s);
        size_t out_n = n == 0 ? 1 : n;
        if (out + out_n > room) {
            /* Does not fit: trimmed to the marker and "…" when there is room for them. */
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
