/* Shared screen widgets: cards, source icons, badges, action buttons. */
#ifndef DS_WIDGETS_H
#define DS_WIDGETS_H

#include <stdbool.h>
#include <stdint.h>

#include "lvgl.h"

/* Card with the ds_style_card style, sized by content, without scrolling. */
lv_obj_t *ds_card_create(lv_obj_t *parent);

/*
 * Source icon: rounded square size×size with a gradient from color (0xRRGGBB)
 * to color darkened by 15% and a white icon glyph (DS_ICON_*). Children
 * (e.g. a badge) may protrude beyond the square.
 */
lv_obj_t *ds_source_icon_create(lv_obj_t *parent, const char *icon, uint32_t color,
                                int32_t size);

/* Badge with a counter (label); hidden after creation, the number is set by ds_badge_set. */
lv_obj_t *ds_badge_create(lv_obj_t *parent);
/* Number on the badge: 0 and less hides it (with empty text), above 99 shows "99+". */
void ds_badge_set(lv_obj_t *badge, int32_t count);

/* Action button with an icon (DS_ICON_* or NULL) and text. */
lv_obj_t *ds_action_button_create(lv_obj_t *parent, const char *icon, const char *text);
/* In progress: a loading spinner instead of the icon and LV_STATE_DISABLED. */
void ds_action_button_set_busy(lv_obj_t *btn, bool busy);

/* "Stale" mark (stale state): the HISTORY icon in the DS_C_MUTED color. */
lv_obj_t *ds_stale_mark_create(lv_obj_t *parent);

/*
 * Grey card of a topic in the error or disabled state: title and short description,
 * 100% of the parent's width.
 */
lv_obj_t *ds_unavailable_card_create(lv_obj_t *parent, const char *title, const char *message);

/* Its narrow form (one grid column): only the title, wrapped; no icon, no message. */
lv_obj_t *ds_unavailable_card_create_narrow(lv_obj_t *parent, const char *title);

#endif /* DS_WIDGETS_H */
