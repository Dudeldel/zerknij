/*
 * UTF-8 texts from the protocol: a safe copy into a fixed-size buffer.
 */
#ifndef DS_TEXT_H
#define DS_TEXT_H

#include <stddef.h>

/*
 * Copy of a UTF-8 string into dst of capacity cap bytes (including NUL).
 *
 * - Invalid UTF-8 sequences are replaced with '?' (each bad byte separately).
 * - A string that is too long is trimmed at a character boundary and ends with "…" (3 bytes);
 *   with cap < 4 it is trimmed without "…".
 * - src == NULL gives an empty string; cap == 0 or dst == NULL writes nothing.
 *
 * Returns the number of bytes written without NUL. Reads src at most up to the place
 * where the room in dst runs out.
 */
size_t ds_text_copy(char *dst, size_t cap, const char *src);

#endif /* DS_TEXT_H */
