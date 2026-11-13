/* Shared part of the Computer widgets (description in w_sys.h). */
#include "ui/w_sys.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "src/misc/cache/instance/lv_image_cache.h"

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "ui/ds_carousel.h"
#include "ui/ds_system_view.h"
#include "ui/ds_theme.h"
#include "ui/ds_widget.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"

#define DS_WSYS_ICON_GAP 8

/* Fill under the line: 40% opacity at the top edge of the chart, 0 at the bottom. */
#define DS_WSYS_FILL_OPA 102

/*
 * Chart image format: RGB565 like the ESP panel; elsewhere ARGB8888, the format the test
 * screenshots are drawn in, so a chart blends into its image exactly as it would straight
 * onto the screen. The chart has the card's opaque background (RGB565 has no alpha).
 */
#if LV_COLOR_DEPTH == 16
#define DS_WSYS_IMAGE_CF LV_COLOR_FORMAT_RGB565
#else
#define DS_WSYS_IMAGE_CF LV_COLOR_FORMAT_ARGB8888
#endif

typedef enum { DS_WSYS_NONE, DS_WSYS_CARD, DS_WSYS_UNAVAILABLE, DS_WSYS_EMPTY } ds_wsys_mode_t;

/* --- Helpers ----------------------------------------------------------------------- */

lv_obj_t *ds_wsys_label(lv_obj_t *parent, const lv_font_t *font, uint32_t color, int32_t w,
                        lv_text_align_t align)
{
    lv_obj_t *l = ds_scr_label(parent, font, color, "");
    lv_obj_set_width(l, w);
    ds_scr_one_line(l);
    lv_obj_set_style_text_align(l, align, 0);
    return l;
}

void ds_wsys_set_text(lv_obj_t *l, const char *text)
{
    if (strcmp(lv_label_get_text(l), text) != 0) {
        lv_label_set_text(l, text);
    }
}

void ds_wsys_fmt_pct(int32_t pct, char *out, size_t cap)
{
    if (pct == DS_SYSTEM_NONE) {
        snprintf(out, cap, "%s", "—");
    } else {
        snprintf(out, cap, "%d%%", (int)pct);
    }
}

lv_obj_t *ds_wsys_value_box(ds_wsys_t *w)
{
    lv_obj_t *box = ds_scr_box(w->card);
    lv_obj_set_size(box, w->in_w, DS_WSYS_VALUE_H);
    lv_obj_set_pos(box, 0, DS_WSYS_VALUE_Y);
    return box;
}

lv_obj_t *ds_wsys_big_value(lv_obj_t *box, int32_t wd)
{
    lv_obj_t *l = ds_wsys_label(box, &ds_font_28, DS_C_TEXT, wd, LV_TEXT_ALIGN_LEFT);
    lv_obj_align(l, LV_ALIGN_LEFT_MID, 0, 0);
    return l;
}

/* --- Charts ------------------------------------------------------------------------- */

/* Fill opacity at point y: 40% · (chart bottom − y) / chart height. */
static lv_opa_t fill_opa(const lv_area_t *c, int32_t h, int32_t y)
{
    int32_t d = c->y1 + h - y;
    if (d <= 0) {
        return 0;
    }
    if (d >= h) {
        return DS_WSYS_FILL_OPA;
    }
    return (lv_opa_t)(DS_WSYS_FILL_OPA * d / h);
}

/*
 * Gradient under the series line (like lv_example_chart_area_gradient): under each segment
 * a triangle down to the lower end and a rectangle down to the chart bottom, in the color
 * of the line from the draw task (works with two series).
 */
static void on_draw_task(lv_event_t *e)
{
    lv_draw_task_t *task = lv_event_get_draw_task(e);
    if (lv_draw_task_get_type(task) != LV_DRAW_TASK_TYPE_LINE) {
        return;
    }
    lv_draw_dsc_base_t *base = (lv_draw_dsc_base_t *)lv_draw_task_get_draw_dsc(task);
    if (base == NULL || base->part != LV_PART_ITEMS) {
        return;
    }
    lv_draw_line_dsc_t *line = lv_draw_task_get_line_dsc(task);
    if (line == NULL || line->points == NULL) {
        return;
    }
    lv_obj_t *chart = lv_event_get_target_obj(e);
    lv_area_t c;
    lv_obj_get_coords(chart, &c);
    int32_t h = lv_obj_get_height(chart);
    if (h <= 0) {
        return;
    }
    lv_color_t color = line->color;

    for (int32_t i = 0; i + 1 < line->point_cnt; i++) {
        lv_point_precise_t p1 = line->points[i];
        lv_point_precise_t p2 = line->points[i + 1];
        if (p1.x == LV_DRAW_LINE_POINT_NONE || p1.y == LV_DRAW_LINE_POINT_NONE ||
            p2.x == LV_DRAW_LINE_POINT_NONE || p2.y == LV_DRAW_LINE_POINT_NONE) {
            continue;
        }
        int32_t y_hi = (int32_t)LV_MIN(p1.y, p2.y); /* higher on the screen */
        int32_t y_lo = (int32_t)LV_MAX(p1.y, p2.y);

        lv_draw_triangle_dsc_t tri;
        lv_draw_triangle_dsc_init(&tri);
        tri.p[0] = p1;
        tri.p[1] = p2;
        tri.p[2].x = p1.y < p2.y ? p1.x : p2.x;
        tri.p[2].y = y_lo;
        tri.grad.dir = LV_GRAD_DIR_VER;
        tri.grad.stops[0].color = color;
        tri.grad.stops[0].opa = fill_opa(&c, h, y_hi);
        tri.grad.stops[0].frac = 0;
        tri.grad.stops[1].color = color;
        tri.grad.stops[1].opa = fill_opa(&c, h, y_lo);
        tri.grad.stops[1].frac = 255;
        lv_draw_triangle(base->layer, &tri);

        lv_draw_rect_dsc_t rect;
        lv_draw_rect_dsc_init(&rect);
        rect.bg_grad.dir = LV_GRAD_DIR_VER;
        rect.bg_grad.stops[0].color = color;
        rect.bg_grad.stops[0].opa = fill_opa(&c, h, y_lo);
        rect.bg_grad.stops[0].frac = 0;
        rect.bg_grad.stops[1].color = color;
        rect.bg_grad.stops[1].opa = 0;
        rect.bg_grad.stops[1].frac = 255;
        lv_area_t a = {(int32_t)p1.x, y_lo, (int32_t)p2.x - 1, c.y2};
        if (a.x2 >= a.x1 && a.y2 >= a.y1) {
            lv_draw_rect(base->layer, &rect, &a);
        }
    }
}

static void on_image_delete(lv_event_t *e)
{
    lv_draw_buf_t *buf = (lv_draw_buf_t *)lv_event_get_user_data(e);
    lv_image_cache_drop(buf);
    lv_draw_buf_destroy(buf);
}

/*
 * Draws the chart into its image when its points changed and the widget's tile can be seen
 * (also partly, during a swipe: the tile, not the box, so that the image is ready before
 * any of the widget shows). A hidden image (temperature without a sensor) is skipped; it
 * is drawn with the data that shows it again.
 */
static void draw_image(ds_wsys_t *w)
{
    if (!w->dirty || w->mode != DS_WSYS_CARD || w->chart == NULL) {
        return;
    }
    /* A card created in this update has no coordinates yet. */
    lv_obj_update_layout(w->box);
    lv_obj_t *tile = lv_obj_get_parent(w->box);
    if (!lv_obj_is_visible(tile != NULL ? tile : w->box)) {
        return;
    }
    w->dirty = false;
    if (w->buf == NULL || lv_obj_is_hidden(w->image)) {
        return;
    }
    if (lv_snapshot_take_to_draw_buf(w->chart, DS_WSYS_IMAGE_CF, w->buf) != LV_RESULT_OK) {
        return;
    }
    lv_image_cache_drop(w->buf);
    lv_obj_invalidate(w->image);
}

/* Any carousel scroll (finger, animation, a tile set without one) comes before drawing. */
static void on_scroll(lv_event_t *e)
{
    draw_image((ds_wsys_t *)lv_event_get_user_data(e));
}

lv_obj_t *ds_wsys_chart_create(ds_wsys_t *w, int32_t lo, int32_t hi)
{
    int32_t h = w->in_h - DS_WSYS_CHART_Y;
    if (h < 1) {
        h = 1;
    }
    lv_obj_t *chart = lv_chart_create(w->card);
    lv_obj_set_size(chart, w->in_w, h);
    lv_obj_set_pos(chart, 0, DS_WSYS_CHART_Y);
    lv_obj_set_clickable(chart, false);
    lv_obj_set_scrollable(chart, false);
    lv_chart_set_type(chart, LV_CHART_TYPE_LINE);
    lv_chart_set_point_count(chart, DS_SYSTEM_POINTS);
    lv_chart_set_div_line_count(chart, 3, 0);
    lv_chart_set_axis_range(chart, LV_CHART_AXIS_PRIMARY_Y, lo, hi);
    lv_obj_set_style_border_width(chart, 0, 0);
    lv_obj_set_style_radius(chart, 0, 0);
    lv_obj_set_style_pad_all(chart, 0, 0);
    lv_obj_set_style_line_color(chart, lv_color_hex(DS_C_CHIP), LV_PART_MAIN);
    lv_obj_set_style_line_width(chart, 1, LV_PART_MAIN);
    lv_obj_set_style_line_width(chart, 3, LV_PART_ITEMS);
    lv_obj_set_style_width(chart, 0, LV_PART_INDICATOR);
    lv_obj_set_style_height(chart, 0, LV_PART_INDICATOR);
    lv_obj_add_event_cb(chart, on_draw_task, LV_EVENT_DRAW_TASK_ADDED, NULL);
    lv_obj_set_send_draw_task_events(chart, true);
    lv_obj_set_style_bg_color(chart, lv_color_hex(DS_C_CARD), 0);
    lv_obj_set_style_bg_opa(chart, LV_OPA_COVER, 0);
    lv_obj_set_hidden(chart, true);
    w->chart = chart;

    /* The image in the chart's place with its own buffer (cleared until the first drawing). */
    lv_obj_t *img = lv_image_create(w->card);
    lv_obj_set_pos(img, 0, DS_WSYS_CHART_Y);
    lv_obj_set_size(img, w->in_w, h);
    lv_draw_buf_t *buf = lv_draw_buf_create((uint32_t)w->in_w, (uint32_t)h, DS_WSYS_IMAGE_CF,
                                            LV_STRIDE_AUTO);
    if (buf != NULL) {
        lv_draw_buf_clear(buf, NULL);
        lv_image_set_src(img, buf);
        lv_obj_add_event_cb(img, on_image_delete, LV_EVENT_DELETE, buf);
    }
    w->image = img;
    w->buf = buf;
    return chart;
}

lv_chart_series_t *ds_wsys_series_add(ds_wsys_t *w, uint32_t color)
{
    return lv_chart_add_series(w->chart, lv_color_hex(color), LV_CHART_AXIS_PRIMARY_Y);
}

void ds_wsys_set_points(ds_wsys_t *w, lv_chart_series_t *ser, const ds_series_t *s, int32_t lo,
                        int32_t hi, int32_t unit)
{
    int32_t pts[DS_SYSTEM_POINTS];
    ds_system_points(s, lo, hi, pts);
    if (unit > 1) {
        for (int i = 0; i < DS_SYSTEM_POINTS; i++) {
            if (pts[i] != LV_CHART_POINT_NONE) {
                pts[i] = (int32_t)(((int64_t)pts[i] + unit / 2) / unit);
            }
        }
    }
    /* All at once: after 60 values the start of the series buffer returns to 0. */
    lv_chart_set_series_values(w->chart, ser, pts, DS_SYSTEM_POINTS);
    w->dirty = true;
}

/* --- Card ---------------------------------------------------------------------------- */

/* Card filling the box with the title row: icon in the type's color, title, stale mark. */
static void card_create(ds_wsys_t *w)
{
    w->card = ds_card_create(w->box);
    lv_obj_set_size(w->card, LV_PCT(100), LV_PCT(100));

    lv_obj_t *row = ds_scr_box(w->card);
    lv_obj_set_size(row, w->in_w, DS_WSYS_TITLE_H);
    lv_obj_set_pos(row, 0, 0);
    w->title_row = row;

    lv_obj_t *left = ds_scr_box(row);
    lv_obj_set_height(left, DS_WSYS_TITLE_H);
    lv_obj_set_flex_flow(left, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(left, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(left, DS_WSYS_ICON_GAP, 0);
    lv_obj_align(left, LV_ALIGN_LEFT_MID, 0, 0);
    ds_scr_label(left, &ds_icons_24, w->ops->color, w->ops->icon);
    ds_scr_label(left, &ds_font_20, DS_C_TEXT, w->ops->title);
    w->stale = ds_stale_mark_create(left);
    lv_obj_set_hidden(w->stale, true);
}

/* Removes the box's content (the card, the grey card) and forgets its objects. */
static void clear_content(ds_wsys_t *w)
{
    lv_obj_clean(w->box);
    w->card = NULL;
    w->title_row = NULL;
    w->stale = NULL;
    w->chart = NULL;
    w->image = NULL;
    w->buf = NULL;
    w->dirty = false;
    memset(w->ser, 0, sizeof(w->ser));
    w->value = NULL;
    memset(w->line, 0, sizeof(w->line));
    w->aux = NULL;
    w->bar = NULL;
    memset(w->rows, 0, sizeof(w->rows));
    w->mode = DS_WSYS_NONE;
}

static void show_unavailable(ds_wsys_t *w, const ds_topic_meta_t *meta)
{
    clear_content(w);
    const char *message;
    if (meta->status == DS_ST_DISABLED) {
        message = "Wyłączone w configu";
    } else {
        message = meta->error[0] != '\0' ? meta->error : "Błąd źródła";
    }
    lv_obj_t *card = ds_unavailable_card_create(w->box, w->ops->title, message);
    lv_obj_set_size(card, LV_PCT(100), LV_PCT(100));
    w->mode = DS_WSYS_UNAVAILABLE;
}

static void show_empty(ds_wsys_t *w)
{
    if (w->mode == DS_WSYS_EMPTY) {
        return;
    }
    clear_content(w);
    card_create(w);
    lv_obj_t *l = ds_wsys_label(w->card, &ds_font_16, DS_C_MUTED, w->in_w, LV_TEXT_ALIGN_LEFT);
    lv_label_set_text(l, "Brak danych");
    lv_obj_set_pos(l, 0, DS_WSYS_VALUE_Y);
    w->mode = DS_WSYS_EMPTY;
}

/* --- Widget -------------------------------------------------------------------------- */

void *ds_wsys_create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg,
                     const ds_wsys_ops_t *ops)
{
    ds_wsys_t *w = calloc(1, sizeof(*w));
    if (w == NULL) {
        return NULL;
    }
    w->ops = ops;
    w->layout = l;
    w->cfg = cfg;
    w->box = parent;
    lv_area_t a = ds_widget_rect(l->cols, l->rows, cfg->at, cfg->size);
    w->in_w = lv_area_get_width(&a) - 2 * DS_WSYS_PAD;
    w->in_h = lv_area_get_height(&a) - 2 * DS_WSYS_PAD;
    if (ops->chart) {
        w->view = ds_carousel_view();
        if (w->view != NULL) {
            lv_obj_add_event_cb(w->view, on_scroll, LV_EVENT_SCROLL, w);
        }
    }
    return w;
}

void ds_wsys_update(void *state, const ds_model_t *m, ds_slot_mask_t changed)
{
    ds_wsys_t *w = state;
    if (w == NULL || m == NULL) {
        return;
    }
    const char *name = ds_layout_widget_topic(w->layout, w->cfg, 0);
    if (name == NULL) {
        show_empty(w);
        return;
    }
    if (!ds_model_changed(m, changed, name)) {
        return;
    }
    ds_status_t st = ds_model_status(m, name);
    const ds_system_t *sys = ds_model_system(m, name);
    if (sys != NULL && (st == DS_ST_OK || st == DS_ST_STALE)) {
        if (w->mode != DS_WSYS_CARD) {
            clear_content(w);
            card_create(w);
            w->ops->build(w);
            w->mode = DS_WSYS_CARD;
        }
        lv_obj_set_hidden(w->stale, st != DS_ST_STALE);
        w->ops->fill(w, sys);
        draw_image(w);
        return;
    }
    const ds_topic_meta_t *meta = ds_model_meta(m, name);
    if (meta != NULL && (st == DS_ST_ERROR || st == DS_ST_DISABLED)) {
        show_unavailable(w, meta);
        return;
    }
    show_empty(w);
}

void ds_wsys_destroy(void *state)
{
    ds_wsys_t *w = state;
    if (w == NULL) {
        return;
    }
    /* The box's objects are gone; a tileview being deleted has no callbacks left. */
    if (w->view != NULL) {
        lv_obj_remove_event_cb_with_user_data(w->view, on_scroll, w);
    }
    free(w);
}
