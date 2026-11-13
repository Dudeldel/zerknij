/* Widget "memory": RAM usage in large type, used and swap on the right, and its chart. */
#include "ui/w_memory.h"

#include <stdio.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "ui/ds_fmt.h"
#include "ui/ds_theme.h"
#include "ui/w_sys.h"

/* Percentage on the left, two lines right-aligned next to it. */
#define DS_W_MEM_PCT_W 80
#define DS_W_MEM_GAP 4

static void build(ds_wsys_t *w)
{
    lv_obj_t *box = ds_wsys_value_box(w);
    w->value = ds_wsys_big_value(box, DS_W_MEM_PCT_W);
    int32_t lines_w = w->in_w - DS_W_MEM_PCT_W - DS_W_MEM_GAP;
    int32_t lh = lv_font_get_line_height(&ds_font_16);
    for (int i = 0; i < 2; i++) {
        w->line[i] = ds_wsys_label(box, &ds_font_16, DS_C_MUTED, lines_w, LV_TEXT_ALIGN_RIGHT);
        lv_obj_align(w->line[i], LV_ALIGN_RIGHT_MID, 0, i == 0 ? -lh / 2 : lh - lh / 2);
    }
    ds_wsys_chart_create(w, 0, 100);
    w->ser[0] = ds_wsys_series_add(w, DS_C_SYS_RAM);
}

static void fill(ds_wsys_t *w, const ds_system_t *s)
{
    char buf[64];
    char pair[48];
    ds_wsys_fmt_pct(s->mem_pct, buf, sizeof(buf));
    ds_wsys_set_text(w->value, buf);
    ds_fmt_bytes_pair(s->mem_used, s->mem_total, pair, sizeof(pair));
    ds_wsys_set_text(w->line[0], pair);
    if (s->swap_total == 0) {
        ds_wsys_set_text(w->line[1], "swap —");
    } else {
        ds_fmt_bytes_pair(s->swap_used, s->swap_total, pair, sizeof(pair));
        snprintf(buf, sizeof(buf), "swap %s", pair);
        ds_wsys_set_text(w->line[1], buf);
    }
    ds_wsys_set_points(w, w->ser[0], &s->mem_history, 0, 100, 1);
}

static const ds_wsys_ops_t k_ops = {"Pamięć", DS_ICON_RAM, DS_C_SYS_RAM, true, build, fill};

static void *create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    return ds_wsys_create(parent, l, cfg, &k_ops);
}

static const ds_widget_type_t k_type = {"memory", 2, 2, create, ds_wsys_update, ds_wsys_destroy,
                                        NULL};

const ds_widget_type_t *ds_w_memory_type(void)
{
    return &k_type;
}
