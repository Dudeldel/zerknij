/*
 * Widget "temperature": CPU temperature in large type and its chart (20–100 °C); without a
 * sensor "Brak czujnika temperatury" in the chart's place.
 */
#include "ui/w_temperature.h"

#include <stdio.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "ui/ds_theme.h"
#include "ui/w_sys.h"

static void build(ds_wsys_t *w)
{
    w->value = ds_wsys_big_value(ds_wsys_value_box(w), w->in_w);
    ds_wsys_chart_create(w, 20, 100);
    w->ser[0] = ds_wsys_series_add(w, DS_C_SYS_TEMP);

    /* In place of the chart, when there is no sensor. */
    w->aux = ds_wsys_label(w->card, &ds_font_16, DS_C_MUTED, w->in_w, LV_TEXT_ALIGN_CENTER);
    lv_label_set_text(w->aux, "Brak czujnika temperatury");
    int32_t lh = lv_font_get_line_height(&ds_font_16);
    lv_obj_set_pos(w->aux, 0, DS_WSYS_CHART_Y + (w->in_h - DS_WSYS_CHART_Y - lh) / 2);
    lv_obj_set_hidden(w->aux, true);
}

static void fill(ds_wsys_t *w, const ds_system_t *s)
{
    char buf[16];
    if (s->temp_present && s->temp_c != DS_SYSTEM_NONE) {
        snprintf(buf, sizeof(buf), "%d °C", (int)s->temp_c);
    } else {
        snprintf(buf, sizeof(buf), "%s", "—");
    }
    ds_wsys_set_text(w->value, buf);
    lv_obj_set_hidden(w->image, !s->temp_present);
    lv_obj_set_hidden(w->aux, s->temp_present);
    ds_wsys_set_points(w, w->ser[0], &s->temp_history, 20, 100, 1);
}

static const ds_wsys_ops_t k_ops = {"Temperatura", DS_ICON_TEMP, DS_C_SYS_TEMP, true, build, fill};

static void *create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    return ds_wsys_create(parent, l, cfg, &k_ops);
}

static const ds_widget_type_t k_type = {"temperature", 2, 2, create,
                                        ds_wsys_update, ds_wsys_destroy, NULL};

const ds_widget_type_t *ds_w_temperature_type(void)
{
    return &k_type;
}
