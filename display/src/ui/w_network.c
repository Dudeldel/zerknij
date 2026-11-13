/*
 * Widget "network": download and upload with arrows in the series colors, the chart of
 * both and its scale in the title row.
 */
#include "ui/w_network.h"

#include <stdio.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "ui/ds_fmt.h"
#include "ui/ds_system_view.h"
#include "ui/ds_theme.h"
#include "ui/scr_util.h"
#include "ui/w_sys.h"

/* 24 px arrow icon, 4 px gap, throughput; the scale on the right of the title row. */
#define DS_W_NET_ICON_W 24
#define DS_W_NET_GAP 4
#define DS_W_NET_SCALE_W 130

/*
 * Chart in kB/s: lv_chart converts a value through lv_map in int32 ((v − min) · height),
 * so B/s at a scale from about 30 MiB/s would overflow the multiplication. The scale is a
 * multiple of MiB/s, so the range in kB/s is exact.
 */
#define DS_W_NET_UNIT 1024

/* Network line: arrow in the series color and throughput. */
static lv_obj_t *net_line(ds_wsys_t *w, lv_obj_t *box, int32_t y, const char *icon,
                          uint32_t color)
{
    lv_obj_t *icon_l = ds_scr_label(box, &ds_icons_24, color, icon);
    lv_obj_set_pos(icon_l, 0, y);
    lv_obj_t *l = ds_wsys_label(box, &ds_font_20, DS_C_TEXT,
                                w->in_w - DS_W_NET_ICON_W - DS_W_NET_GAP, LV_TEXT_ALIGN_LEFT);
    int32_t lh = lv_font_get_line_height(&ds_font_20);
    lv_obj_set_pos(l, DS_W_NET_ICON_W + DS_W_NET_GAP, y + (DS_WSYS_ROW_H - lh) / 2);
    return l;
}

static void build(ds_wsys_t *w)
{
    w->aux = ds_wsys_label(w->title_row, &ds_font_16, DS_C_MUTED, DS_W_NET_SCALE_W,
                           LV_TEXT_ALIGN_RIGHT);
    lv_obj_align(w->aux, LV_ALIGN_RIGHT_MID, 0, 0);

    lv_obj_t *box = ds_wsys_value_box(w);
    w->line[0] = net_line(w, box, 0, DS_ICON_DOWN, DS_C_SYS_NET_DOWN);
    w->line[1] = net_line(w, box, DS_WSYS_ROW_H, DS_ICON_UP, DS_C_SYS_NET_UP);

    ds_wsys_chart_create(w, 0, 1);
    /* Download first, then upload. */
    w->ser[0] = ds_wsys_series_add(w, DS_C_SYS_NET_DOWN);
    w->ser[1] = ds_wsys_series_add(w, DS_C_SYS_NET_UP);
}

static void fill(ds_wsys_t *w, const ds_system_t *s)
{
    char buf[64];
    char rate[32];
    ds_fmt_rate(s->net_down, buf, sizeof(buf));
    ds_wsys_set_text(w->line[0], buf);
    ds_fmt_rate(s->net_up, buf, sizeof(buf));
    ds_wsys_set_text(w->line[1], buf);
    int32_t scale = ds_system_net_scale(s);
    ds_fmt_rate(scale, rate, sizeof(rate));
    snprintf(buf, sizeof(buf), "skala %s", rate);
    ds_wsys_set_text(w->aux, buf);
    lv_chart_set_axis_range(w->chart, LV_CHART_AXIS_PRIMARY_Y, 0, scale / DS_W_NET_UNIT);
    ds_wsys_set_points(w, w->ser[0], &s->net_down_history, 0, scale, DS_W_NET_UNIT);
    ds_wsys_set_points(w, w->ser[1], &s->net_up_history, 0, scale, DS_W_NET_UNIT);
}

static const ds_wsys_ops_t k_ops = {"Sieć", DS_ICON_NETWORK, DS_C_SYS_NET_DOWN, true, build, fill};

static void *create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    return ds_wsys_create(parent, l, cfg, &k_ops);
}

static const ds_widget_type_t k_type = {"network", 2, 2, create, ds_wsys_update, ds_wsys_destroy,
                                        NULL};

const ds_widget_type_t *ds_w_network_type(void)
{
    return &k_type;
}
