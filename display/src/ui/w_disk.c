/*
 * Widget "disk" (one row high): the title with the usage percentage on the right, below
 * it the usage bar and used out of total on its right.
 */
#include "ui/w_disk.h"

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "ui/ds_fmt.h"
#include "ui/ds_theme.h"
#include "ui/scr_util.h"
#include "ui/w_sys.h"

#define DS_W_DISK_PCT_W 70
#define DS_W_DISK_BAR_H 10
/* Used out of total right of the bar ("125 / 215 GB" in ds_font_16 is about 100 px). */
#define DS_W_DISK_TEXT_W 112
#define DS_W_DISK_GAP 12

static void build(ds_wsys_t *w)
{
    w->value = ds_wsys_label(w->title_row, &ds_font_20, DS_C_TEXT, DS_W_DISK_PCT_W,
                             LV_TEXT_ALIGN_RIGHT);
    lv_obj_align(w->value, LV_ALIGN_RIGHT_MID, 0, 0);

    lv_obj_t *row = ds_scr_box(w->card);
    lv_obj_set_size(row, w->in_w, DS_WSYS_ROW_H);
    lv_obj_set_pos(row, 0, DS_WSYS_VALUE_Y);

    lv_obj_t *bar = lv_bar_create(row);
    lv_obj_set_size(bar, w->in_w - DS_W_DISK_TEXT_W - DS_W_DISK_GAP, DS_W_DISK_BAR_H);
    lv_obj_align(bar, LV_ALIGN_LEFT_MID, 0, 0);
    lv_bar_set_range(bar, 0, 100);
    lv_obj_set_style_radius(bar, DS_W_DISK_BAR_H / 2, LV_PART_MAIN);
    lv_obj_set_style_radius(bar, DS_W_DISK_BAR_H / 2, LV_PART_INDICATOR);
    lv_obj_set_style_bg_opa(bar, LV_OPA_COVER, LV_PART_MAIN);
    lv_obj_set_style_bg_color(bar, lv_color_hex(DS_C_CHIP), LV_PART_MAIN);
    lv_obj_set_style_bg_opa(bar, LV_OPA_COVER, LV_PART_INDICATOR);
    lv_obj_set_style_bg_color(bar, lv_color_hex(DS_C_SYS_DISK), LV_PART_INDICATOR);
    lv_obj_set_style_pad_all(bar, 0, LV_PART_MAIN);
    w->bar = bar;

    w->aux = ds_wsys_label(row, &ds_font_16, DS_C_MUTED, DS_W_DISK_TEXT_W, LV_TEXT_ALIGN_RIGHT);
    lv_obj_align(w->aux, LV_ALIGN_RIGHT_MID, 0, 0);
}

static void fill(ds_wsys_t *w, const ds_system_t *s)
{
    char buf[16];
    char pair[48];
    int32_t disk = s->disk_present ? s->disk_pct : DS_SYSTEM_NONE;
    ds_wsys_fmt_pct(disk, buf, sizeof(buf));
    ds_wsys_set_text(w->value, buf);
    int32_t v = disk == DS_SYSTEM_NONE ? 0 : disk;
    if (lv_bar_get_value(w->bar) != v) {
        lv_bar_set_value(w->bar, v, LV_ANIM_OFF);
    }
    if (s->disk_present) {
        ds_fmt_bytes_pair(s->disk_used, s->disk_total, pair, sizeof(pair));
        ds_wsys_set_text(w->aux, pair);
    } else {
        ds_wsys_set_text(w->aux, "brak danych");
    }
}

static const ds_wsys_ops_t k_ops = {"Dysk", DS_ICON_DISK, DS_C_SYS_DISK, false, build, fill};

static void *create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    return ds_wsys_create(parent, l, cfg, &k_ops);
}

static const ds_widget_type_t k_type = {"disk", 2, 1, create, ds_wsys_update, ds_wsys_destroy,
                                        NULL};

const ds_widget_type_t *ds_w_disk_type(void)
{
    return &k_type;
}
