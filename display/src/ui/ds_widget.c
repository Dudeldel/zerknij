/* Widget registry, grid geometry and the unavailable widget card. */
#include "ui/ds_widget.h"

#include <stddef.h>
#include <string.h>

#include "ui/ds_ui.h"
#include "ui/ds_widgets.h"

/* Registry: survives ds_ui_init and lv_deinit (types register once at startup). */
static const ds_widget_type_t *s_types[DS_WIDGET_MAX_TYPES];
static int s_n_types;

void ds_widget_register(const ds_widget_type_t *t)
{
    if (t == NULL || t->name == NULL || t->name[0] == '\0') {
        return;
    }
    for (int i = 0; i < s_n_types; i++) {
        if (strcmp(s_types[i]->name, t->name) == 0) {
            s_types[i] = t;
            return;
        }
    }
    if (s_n_types < DS_WIDGET_MAX_TYPES) {
        s_types[s_n_types++] = t;
    }
}

const ds_widget_type_t *ds_widget_find(const char *name)
{
    if (name == NULL || name[0] == '\0') {
        return NULL;
    }
    for (int i = 0; i < s_n_types; i++) {
        if (strcmp(s_types[i]->name, name) == 0) {
            return s_types[i];
        }
    }
    return NULL;
}

int ds_widget_type_count(void)
{
    return s_n_types;
}

const ds_widget_type_t *ds_widget_type_at(int i)
{
    return i >= 0 && i < s_n_types ? s_types[i] : NULL;
}

void ds_widget_registry_clear(void)
{
    memset(s_types, 0, sizeof(s_types));
    s_n_types = 0;
}

/* One axis: start and inclusive end of cells [at, at + span) out of n over length len. */
static void axis(int32_t len, int32_t n, int32_t at, int32_t span, int32_t *start, int32_t *end)
{
    n = n < 1 ? 1 : n;
    at = at < 0 ? 0 : (at >= n ? n - 1 : at);
    span = span < 1 ? 1 : (at + span > n ? n - at : span);
    int32_t inner = len - 2 * DS_WIDGET_MARGIN;
    int32_t cell = (inner - (n - 1) * DS_WIDGET_GAP) / n;
    *start = DS_WIDGET_MARGIN + at * (cell + DS_WIDGET_GAP);
    if (at + span == n) {
        *end = len - DS_WIDGET_MARGIN - 1; /* the last cell absorbs the rounding */
    } else {
        *end = *start + span * cell + (span - 1) * DS_WIDGET_GAP - 1;
    }
}

lv_area_t ds_widget_rect(int32_t cols, int32_t rows, const uint8_t at[2], const uint8_t size[2])
{
    lv_area_t a;
    axis(DS_UI_SCREEN_W, cols, at[0], size[0], &a.x1, &a.x2);
    axis(DS_UI_TILE_H, rows, at[1], size[1], &a.y1, &a.y2);
    return a;
}

const char *ds_widget_unavailable_text(const ds_layout_widget_t *cfg)
{
    if (cfg == NULL) {
        return "Nieznany widget";
    }
    if (!cfg->available) {
        return cfg->reason == DS_LAYOUT_REASON_MODULE_OFF ? "Moduł wyłączony" : "Nieznany widget";
    }
    const ds_widget_type_t *t = ds_widget_find(cfg->type);
    if (t == NULL || t->create == NULL) {
        return "Nieznany widget";
    }
    if (cfg->size[0] < t->min_w || cfg->size[1] < t->min_h) {
        return "Za mały widget";
    }
    return NULL;
}

lv_obj_t *ds_widget_unavailable_create(lv_obj_t *parent, const char *text, const char *type)
{
    lv_obj_t *card = ds_unavailable_card_create(parent, text, type != NULL ? type : "");
    lv_obj_set_size(card, LV_PCT(100), LV_PCT(100));
    if (lv_obj_get_style_width(parent, LV_PART_MAIN) < DS_WIDGET_NARROW_W) {
        /* One column: only the text, wrapped (the icon and the type line do not fit). */
        lv_obj_set_style_pad_all(card, 10, 0);
        lv_obj_set_hidden(lv_obj_get_child(card, 0), true);
        lv_obj_t *col = lv_obj_get_child(card, 1);
        lv_obj_t *head = lv_obj_get_child(col, 0);
        lv_obj_set_width(head, LV_PCT(100));
        lv_label_set_long_mode(head, LV_LABEL_LONG_MODE_WRAP);
        lv_obj_set_hidden(lv_obj_get_child(col, 1), true);
    }
    return card;
}
