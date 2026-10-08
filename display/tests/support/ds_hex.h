/*
 * Ciągi szesnastkowe z próbek protokołu (pola *_hex w samples/usb/frames.json).
 */
#ifndef DS_HEX_H
#define DS_HEX_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* Ciąg hex (parzysta długość, małe albo wielkie litery) na bajty w *out (malloc, zwalnia
 * wołający; co najmniej 1 B także przy pustym ciągu). false przy złym ciągu. */
bool ds_hex_decode(const char *hex, uint8_t **out, size_t *len);

#endif /* DS_HEX_H */
