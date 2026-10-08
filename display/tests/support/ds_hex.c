/* Dekodowanie ciągów szesnastkowych z próbek. */
#include "ds_hex.h"

#include <stdlib.h>
#include <string.h>

static int nibble(char c)
{
    if (c >= '0' && c <= '9') {
        return c - '0';
    }
    if (c >= 'a' && c <= 'f') {
        return c - 'a' + 10;
    }
    if (c >= 'A' && c <= 'F') {
        return c - 'A' + 10;
    }
    return -1;
}

bool ds_hex_decode(const char *hex, uint8_t **out, size_t *len)
{
    if (hex == NULL || out == NULL || len == NULL) {
        return false;
    }
    size_t n = strlen(hex);
    if (n % 2u != 0u) {
        return false;
    }
    uint8_t *buf = malloc(n / 2u + 1u);
    if (buf == NULL) {
        return false;
    }
    for (size_t i = 0; i < n / 2u; i++) {
        int hi = nibble(hex[2u * i]);
        int lo = nibble(hex[2u * i + 1u]);
        if (hi < 0 || lo < 0) {
            free(buf);
            return false;
        }
        buf[i] = (uint8_t)((hi << 4) | lo);
    }
    *out = buf;
    *len = n / 2u;
    return true;
}
