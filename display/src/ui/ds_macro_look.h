/*
 * Macro look: icon and color from the names in the macros topic (list in
 * the daemon's protocol/macro_icons.json). An unknown, empty or missing name
 * (older or newer daemon) gives a fallback bolt in the macros color.
 */
#ifndef DS_MACRO_LOOK_H
#define DS_MACRO_LOOK_H

#include <stdbool.h>
#include <stdint.h>

#include "model/ds_topics.h"

/*
 * Glyph (UTF-8 string from ds_icons.h) for an icon name from macro_icons.json;
 * NULL for NULL, empty and unknown names.
 */
const char *ds_macro_icon_glyph(const char *name);

/*
 * Color (0xRRGGBB) for a name from the palette (grey, blue, red, yellow, green, pink,
 * purple, cyan, orange): true and written to *out. For NULL, empty and unknown
 * names false, *out unchanged.
 */
bool ds_macro_color_hex(const char *name, uint32_t *out);

/*
 * Macro icon and color; each with a fallback independent of the other:
 * DS_ICON_BOLT and DS_C_MACROS.
 */
void ds_macro_look(const ds_macro_t *mac, const char **glyph, uint32_t *color);

#endif /* DS_MACRO_LOOK_H */
