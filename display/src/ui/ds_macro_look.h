/*
 * Wygląd makra: ikona i kolor z nazw w temacie macros (lista w
 * protocol/macro_icons.json daemona). Nieznana, pusta albo brakująca nazwa
 * (starszy albo nowszy daemon) daje zapasową błyskawicę w kolorze makr.
 */
#ifndef DS_MACRO_LOOK_H
#define DS_MACRO_LOOK_H

#include <stdbool.h>
#include <stdint.h>

#include "model/ds_topics.h"

/*
 * Glif (napis UTF-8 z ds_icons.h) dla nazwy ikony z macro_icons.json;
 * NULL dla NULL, pustej i nieznanej nazwy.
 */
const char *ds_macro_icon_glyph(const char *name);

/*
 * Kolor (0xRRGGBB) dla nazwy z palety (grey, blue, red, yellow, green, pink,
 * purple, cyan, orange): true i zapis do *out. Dla NULL, pustej i nieznanej
 * nazwy false, *out bez zmian.
 */
bool ds_macro_color_hex(const char *name, uint32_t *out);

/*
 * Ikona i kolor makra; każde z zapasem niezależnie od drugiego:
 * DS_ICON_BOLT i DS_C_MACROS.
 */
void ds_macro_look(const ds_macro_t *mac, const char **glyph, uint32_t *color);

#endif /* DS_MACRO_LOOK_H */
