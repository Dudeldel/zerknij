/* Widget "processes": the top CPU and RAM processes, each list under its heading. */
#include "ui/w_processes.h"

#include <stdio.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "ui/ds_fmt.h"
#include "ui/ds_theme.h"
#include "ui/scr_util.h"
#include "ui/w_sys.h"

#define DS_W_PROC_SUB_GAP 8
#define DS_W_PROC_VALUE_W 64
#define DS_W_PROC_NAME_GAP 8

static void proc_rows(ds_wsys_t *w, int32_t y, ds_wsys_row_t rows[DS_SYSTEM_TOP])
{
    int32_t name_w = w->in_w - DS_W_PROC_VALUE_W - DS_W_PROC_NAME_GAP;
    for (int i = 0; i < DS_SYSTEM_TOP; i++) {
        lv_obj_t *row = ds_scr_box(w->card);
        lv_obj_set_size(row, w->in_w, DS_WSYS_ROW_H);
        lv_obj_set_pos(row, 0, y + i * DS_WSYS_ROW_H);
        rows[i].row = row;
        rows[i].name = ds_wsys_label(row, &ds_font_16, DS_C_TEXT, name_w, LV_TEXT_ALIGN_LEFT);
        lv_obj_align(rows[i].name, LV_ALIGN_LEFT_MID, 0, 0);
        rows[i].value =
            ds_wsys_label(row, &ds_font_16, DS_C_MUTED, DS_W_PROC_VALUE_W, LV_TEXT_ALIGN_RIGHT);
        lv_obj_align(rows[i].value, LV_ALIGN_RIGHT_MID, 0, 0);
    }
}

static void build(ds_wsys_t *w)
{
    int32_t lh = lv_font_get_line_height(&ds_font_16);
    int32_t y = DS_WSYS_TITLE_H + DS_W_PROC_SUB_GAP;
    lv_obj_t *sub = ds_scr_label(w->card, &ds_font_16, DS_C_MUTED, "CPU");
    lv_obj_set_pos(sub, 0, y);
    y += lh;
    proc_rows(w, y, w->rows[0]);
    y += DS_SYSTEM_TOP * DS_WSYS_ROW_H + DS_W_PROC_SUB_GAP;

    sub = ds_scr_label(w->card, &ds_font_16, DS_C_MUTED, "RAM");
    lv_obj_set_pos(sub, 0, y);
    y += lh;
    proc_rows(w, y, w->rows[1]);
}

/* List rows: n processes, an empty list is "—" in the first row without a value. */
static void fill_rows(ds_wsys_row_t rows[DS_SYSTEM_TOP], int n, const char *const names[],
                      const char *const values[])
{
    for (int i = 0; i < DS_SYSTEM_TOP; i++) {
        bool shown = i < n || (n == 0 && i == 0);
        lv_obj_set_hidden(rows[i].row, !shown);
        if (!shown) {
            continue;
        }
        if (n == 0) {
            ds_wsys_set_text(rows[i].name, "—");
            lv_obj_set_hidden(rows[i].value, true);
        } else {
            ds_wsys_set_text(rows[i].name, names[i]);
            ds_wsys_set_text(rows[i].value, values[i]);
            lv_obj_set_hidden(rows[i].value, false);
        }
    }
}

static void fill(ds_wsys_t *w, const ds_system_t *s)
{
    const char *names[DS_SYSTEM_TOP];
    const char *values[DS_SYSTEM_TOP];
    char buf[DS_SYSTEM_TOP][24];

    int n = s->n_top_cpu < DS_SYSTEM_TOP ? s->n_top_cpu : DS_SYSTEM_TOP;
    for (int i = 0; i < n; i++) {
        names[i] = s->top_cpu[i].name;
        if (s->top_cpu[i].cpu_pct <= 0) {
            snprintf(buf[i], sizeof(buf[i]), "%s", "<1%");
        } else {
            snprintf(buf[i], sizeof(buf[i]), "%d%%", (int)s->top_cpu[i].cpu_pct);
        }
        values[i] = buf[i];
    }
    fill_rows(w->rows[0], n, names, values);

    n = s->n_top_mem < DS_SYSTEM_TOP ? s->n_top_mem : DS_SYSTEM_TOP;
    for (int i = 0; i < n; i++) {
        names[i] = s->top_mem[i].name;
        ds_fmt_bytes(s->top_mem[i].memory_bytes, buf[i], sizeof(buf[i]));
        values[i] = buf[i];
    }
    fill_rows(w->rows[1], n, names, values);
}

static const ds_wsys_ops_t k_ops = {"Procesy", DS_ICON_PROCESSES, DS_C_MUTED, false, build, fill};

static void *create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    return ds_wsys_create(parent, l, cfg, &k_ops);
}

static const ds_widget_type_t k_type = {"processes", 2, 3, create,
                                        ds_wsys_update, ds_wsys_destroy, NULL};

const ds_widget_type_t *ds_w_processes_type(void)
{
    return &k_type;
}
