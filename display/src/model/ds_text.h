/*
 * Teksty UTF-8 z protokołu: bezpieczna kopia do bufora o stałym rozmiarze.
 */
#ifndef DS_TEXT_H
#define DS_TEXT_H

#include <stddef.h>

/*
 * Kopia napisu UTF-8 do dst o pojemności cap bajtów (razem z NUL).
 *
 * - Niepoprawne sekwencje UTF-8 zastępuje '?' (każdy zły bajt osobno).
 * - Napis za długi przycina na granicy znaku i kończy "…" (3 bajty);
 *   przy cap < 4 przycina bez "…".
 * - src == NULL daje pusty napis; cap == 0 albo dst == NULL nic nie zapisuje.
 *
 * Zwraca liczbę zapisanych bajtów bez NUL. Czyta src najwyżej do miejsca,
 * w którym kończy się miejsce w dst.
 */
size_t ds_text_copy(char *dst, size_t cap, const char *src);

#endif /* DS_TEXT_H */
