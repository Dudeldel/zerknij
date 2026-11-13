/* Widget "cpu": processor load in large type and its chart over the last 2 minutes. */
#include "ui/w_cpu.h"

#include "assets/ds_icons.h"
#include "ui/ds_theme.h"
#include "ui/w_sys.h"

static void build(ds_wsys_t *w)
{
    w->value = ds_wsys_big_value(ds_wsys_value_box(w), w->in_w);
    ds_wsys_chart_create(w, 0, 100);
    w->ser[0] = ds_wsys_series_add(w, DS_C_SYS_CPU);
}

static void fill(ds_wsys_t *w, const ds_system_t *s)
{
    char buf[16];
    ds_wsys_fmt_pct(s->cpu_pct, buf, sizeof(buf));
    ds_wsys_set_text(w->value, buf);
    ds_wsys_set_points(w, w->ser[0], &s->cpu_history, 0, 100, 1);
}

static const ds_wsys_ops_t k_ops = {"Procesor", DS_ICON_CPU, DS_C_SYS_CPU, true, build, fill};

static void *create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    return ds_wsys_create(parent, l, cfg, &k_ops);
}

static const ds_widget_type_t k_type = {"cpu", 2, 2, create, ds_wsys_update, ds_wsys_destroy,
                                        NULL};

const ds_widget_type_t *ds_w_cpu_type(void)
{
    return &k_type;
}
