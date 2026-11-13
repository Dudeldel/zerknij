/* Shared parts of the generic widgets (list, value, counter). */
#include "ui/w_generic.h"

#include <stdio.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "src/misc/lv_text_private.h"
#include "ui/ds_widget.h"
#include "ui/ds_widgets.h"

ds_wg_state_t ds_wg_state(const ds_model_t *m, const char *topic)
{
    if (m == NULL || topic == NULL || topic[0] == '\0') {
        return DS_WG_EMPTY;
    }
    switch (ds_model_status(m, topic)) {
    case DS_ST_OK:
        return DS_WG_DATA;
    case DS_ST_STALE:
        return DS_WG_STALE;
    case DS_ST_ERROR:
    case DS_ST_DISABLED:
        return DS_WG_UNAVAILABLE;
    case DS_ST_REDACTED:
        return DS_WG_LOCKED;
    default:
        return DS_WG_EMPTY;
    }
}

int32_t ds_wg_locked_count(const ds_model_t *m, const char *topic)
{
    return ds_wg_state(m, topic) == DS_WG_LOCKED ? ds_model_count(m, topic) : -1;
}

int32_t ds_wg_box_w(lv_obj_t *box)
{
    return lv_obj_get_style_width(box, LV_PART_MAIN);
}

int32_t ds_wg_box_h(lv_obj_t *box)
{
    return lv_obj_get_style_height(box, LV_PART_MAIN);
}

lv_obj_t *ds_wg_unavailable_create(lv_obj_t *box, const ds_model_t *m, const char *topic)
{
    /* "view.<source>.<shape>": the source is the title. */
    char title[DS_STR_TOPIC] = "";
    const char *dot = strchr(topic, '.');
    if (dot != NULL) {
        const char *end = strchr(dot + 1, '.');
        size_t n = end != NULL ? (size_t)(end - dot - 1) : strlen(dot + 1);
        if (n >= sizeof(title)) {
            n = sizeof(title) - 1;
        }
        memcpy(title, dot + 1, n);
        title[n] = '\0';
    } else {
        snprintf(title, sizeof(title), "%s", topic);
    }
    if (title[0] >= 'a' && title[0] <= 'z') {
        title[0] = (char)(title[0] - 'a' + 'A');
    }

    const ds_topic_meta_t *meta = ds_model_meta(m, topic);
    const char *message = "Błąd źródła";
    if (meta != NULL && meta->status == DS_ST_DISABLED) {
        message = "Wyłączone w configu";
    } else if (meta != NULL && meta->error[0] != '\0') {
        message = meta->error;
    }
    lv_obj_t *card = ds_wg_box_w(box) < DS_WIDGET_NARROW_W
                         ? ds_unavailable_card_create_narrow(box, title)
                         : ds_unavailable_card_create(box, title, message);
    lv_obj_set_size(card, LV_PCT(100), LV_PCT(100));
    return card;
}

int32_t ds_wg_text_width(const char *text, const lv_font_t *font)
{
    lv_text_attributes_t attr;
    lv_text_attributes_init(&attr);
    return lv_text_get_width(text, (uint32_t)strlen(text), font, &attr);
}

/* Digits, space, colon, minus, en dash and degree: what ds_font_72 has. */
static bool digits_only(const char *s)
{
    static const char *const k_extra[] = {"–", "°"};
    while (*s != '\0') {
        bool ok = (*s >= '0' && *s <= '9') || *s == ' ' || *s == ':' || *s == '-';
        if (!ok) {
            for (size_t i = 0; i < sizeof(k_extra) / sizeof(k_extra[0]); i++) {
                size_t n = strlen(k_extra[i]);
                if (strncmp(s, k_extra[i], n) == 0) {
                    s += n - 1;
                    ok = true;
                    break;
                }
            }
        }
        if (!ok) {
            return false;
        }
        s++;
    }
    return true;
}

const lv_font_t *ds_wg_fit_font(const char *text, int32_t max_w, const lv_font_t *const *fonts,
                                int n)
{
    const lv_font_t *last = fonts[n - 1];
    for (int i = 0; i < n; i++) {
        if (fonts[i] == &ds_font_72 && !digits_only(text)) {
            continue;
        }
        if (ds_wg_text_width(text, fonts[i]) <= max_w) {
            return fonts[i];
        }
    }
    return last;
}
