/*
 * Hex strings from protocol samples (*_hex fields in samples/usb/frames.json).
 */
#ifndef DS_HEX_H
#define DS_HEX_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* Hex string (even length, lower or upper case letters) to bytes in *out (malloc, freed by
 * the caller; at least 1 B even for an empty string). false on a bad string. */
bool ds_hex_decode(const char *hex, uint8_t **out, size_t *len);

#endif /* DS_HEX_H */
