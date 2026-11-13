/*
 * Computer screen: four cards with charts (processor, memory, temperature,
 * network) in two rows and on the right a disk card with top-3 process lists.
 *
 * The cards are created on the first DATA or STALE; subsequent topics (every 2 s)
 * only change texts, chart points, the network scale, the bar and the visibility of
 * objects, without creating and removing objects (ESP). UNAVAILABLE and EMPTY
 * remove the cards, returning creates them anew.
 *
 * Each chart is hidden and drawn (lv_snapshot) into an image shown in its place,
 * once per change of its points: the area fill costs two draw tasks per line
 * segment, which in every frame of a swipe made the screen stutter on the board.
 * The images are drawn only when the screen can be seen; data arriving while
 * another screen is shown is drawn when the carousel scrolls this one into view.
 */
#include "scr_system.h"

#include <stdio.h>
#include <string.h>

#include "src/misc/cache/instance/lv_image_cache.h"

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "ui/ds_fmt.h"
#include "ui/ds_system_view.h"
#include "ui/ds_theme.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"

/* Layout of the 800×396 tile: margin from the edges, between cards, card sizes. */
#define DS_SYS_PAD 16
#define DS_SYS_GAP 12
#define DS_SYS_CARD_W 248
#define DS_SYS_CARD_H 176
#define DS_SYS_SIDE_H 364
/* Card interior (indent of the card style 14). */
#define DS_SYS_IN_W 220

/* Chart card, from the top: title, 6 px, values, 6 px, chart. */
#define DS_SYS_TITLE_H 24
#define DS_SYS_VALUE_Y 30
#define DS_SYS_VALUE_H 48
#define DS_SYS_CHART_Y 84
#define DS_SYS_CHART_H 64
#define DS_SYS_ICON_GAP 8
/* Memory: percentage on the left, two lines on the right. */
#define DS_SYS_MEM_PCT_W 80
#define DS_SYS_MEM_LINES_W 136
/* Network: 24 px arrow icon, 4 px gap, throughput. */
#define DS_SYS_NET_ICON_W 24
#define DS_SYS_NET_GAP 4
#define DS_SYS_NET_SCALE_W 130

/* Disk and processes card. */
#define DS_SYS_DISK_PCT_W 70
#define DS_SYS_BAR_Y 32
#define DS_SYS_BAR_H 10
#define DS_SYS_DISK_TEXT_Y 48
#define DS_SYS_PROC_GAP 20
#define DS_SYS_SUB_GAP 8
#define DS_SYS_ROW_H 24
#define DS_SYS_NAME_W 148
#define DS_SYS_PROC_VALUE_W 64

/* Fill under the line: 40% opacity at the top edge of the chart, 0 at the bottom. */
#define DS_SYS_FILL_OPA 102

/*
 * Network chart in kB/s: lv_chart converts a value through lv_map in int32
 * ((v − min) · height), so B/s at a scale from about 30 MiB/s would overflow the
 * multiplication. The scale is a multiple of MiB/s, so the range in kB/s is exact.
 */
#define DS_SYS_NET_UNIT 1024

/*
 * Chart image format: RGB565 like the ESP panel; elsewhere ARGB8888, the format the
 * test screenshots are drawn in, so a chart blends into its image exactly as it
 * would straight onto the screen. The chart has the card's opaque background,
 * because RGB565 has no alpha channel.
 */
#if LV_COLOR_DEPTH == 16
#define DS_SYS_IMAGE_CF LV_COLOR_FORMAT_RGB565
#else
#define DS_SYS_IMAGE_CF LV_COLOR_FORMAT_ARGB8888
#endif

static const char *const k_topics[] = {"system", "session", NULL};

typedef enum { DS_SYS_NONE, DS_SYS_CARDS, DS_SYS_UNAVAILABLE, DS_SYS_EMPTY } ds_sys_mode_t;

/* Process list row. */
typedef struct {
    lv_obj_t *row;
    lv_obj_t *name;
    lv_obj_t *value;
} ds_sys_row_t;

/* Part of the ds_ui singleton: objects of the current tile. */
static struct {
    lv_obj_t *root;
    lv_obj_t *scroller; /* the carousel's tileview, parent of the tile */
    ds_sys_mode_t mode;
    lv_obj_t *charts[4];
    lv_obj_t *images[4];
    lv_draw_buf_t *bufs[4]; /* owned by the images (freed in their LV_EVENT_DELETE) */
    bool dirty;             /* chart points changed since the images were drawn */
    lv_chart_series_t *cpu_ser;
    lv_chart_series_t *mem_ser;
    lv_chart_series_t *temp_ser;
    lv_chart_series_t *down_ser;
    lv_chart_series_t *up_ser;
    lv_obj_t *stale;
    lv_obj_t *cpu_value;
    lv_obj_t *mem_value;
    lv_obj_t *mem_used;
    lv_obj_t *mem_swap;
    lv_obj_t *temp_value;
    lv_obj_t *no_sensor;
    lv_obj_t *net_down;
    lv_obj_t *net_up;
    lv_obj_t *net_scale;
    lv_obj_t *disk_pct;
    lv_obj_t *disk_bar;
    lv_obj_t *disk_text;
    ds_sys_row_t cpu_rows[DS_SYSTEM_TOP];
    ds_sys_row_t mem_rows[DS_SYSTEM_TOP];
} s_sys;

lv_obj_t *ds_scr_system_chart(ds_scr_system_chart_t which)
{
    if ((unsigned)which > (unsigned)DS_SCR_SYSTEM_NET || s_sys.mode != DS_SYS_CARDS) {
        return NULL;
    }
    return s_sys.charts[which];
}

lv_obj_t *ds_scr_system_chart_image(ds_scr_system_chart_t which)
{
    if ((unsigned)which > (unsigned)DS_SCR_SYSTEM_NET || s_sys.mode != DS_SYS_CARDS) {
        return NULL;
    }
    return s_sys.images[which];
}

/* --- Helpers --------------------------------------------------------------------- */

/* Label on one line of fixed width, with an ellipsis. */
static lv_obj_t *line_label(lv_obj_t *parent, const lv_font_t *font, uint32_t color, int32_t w,
                            lv_text_align_t align)
{
    lv_obj_t *l = ds_scr_label(parent, font, color, "");
    lv_obj_set_width(l, w);
    ds_scr_one_line(l);
    lv_obj_set_style_text_align(l, align, 0);
    return l;
}

/* Text change only for different content (without invalidating every 2 s). */
static void set_text(lv_obj_t *l, const char *text)
{
    if (strcmp(lv_label_get_text(l), text) != 0) {
        lv_label_set_text(l, text);
    }
}

static void fmt_pct(int32_t pct, char *out, size_t cap)
{
    if (pct == DS_SYSTEM_NONE) {
        snprintf(out, cap, "%s", "—");
    } else {
        snprintf(out, cap, "%d%%", (int)pct);
    }
}

/* Title row: icon in the series color and title; returns the icon and title container. */
static lv_obj_t *title_row(lv_obj_t *card, const char *icon, uint32_t color, const char *title,
                           lv_obj_t **row_out)
{
    lv_obj_t *row = ds_scr_box(card);
    lv_obj_set_size(row, DS_SYS_IN_W, DS_SYS_TITLE_H);
    lv_obj_set_pos(row, 0, 0);

    lv_obj_t *left = ds_scr_box(row);
    lv_obj_set_height(left, DS_SYS_TITLE_H);
    lv_obj_set_flex_flow(left, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(left, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(left, DS_SYS_ICON_GAP, 0);
    lv_obj_align(left, LV_ALIGN_LEFT_MID, 0, 0);
    ds_scr_label(left, &ds_icons_24, color, icon);
    ds_scr_label(left, &ds_font_20, DS_C_TEXT, title);
    if (row_out != NULL) {
        *row_out = row;
    }
    return left;
}

static lv_obj_t *card_at(lv_obj_t *parent, int32_t x, int32_t y, int32_t h)
{
    lv_obj_t *card = ds_card_create(parent);
    lv_obj_set_size(card, DS_SYS_CARD_W, h);
    lv_obj_set_pos(card, x, y);
    return card;
}

static lv_obj_t *value_box(lv_obj_t *card)
{
    lv_obj_t *box = ds_scr_box(card);
    lv_obj_set_size(box, DS_SYS_IN_W, DS_SYS_VALUE_H);
    lv_obj_set_pos(box, 0, DS_SYS_VALUE_Y);
    return box;
}

/* Large value (ds_font_28) vertically centered, on the left. */
static lv_obj_t *big_value(lv_obj_t *box, int32_t w)
{
    lv_obj_t *l = line_label(box, &ds_font_28, DS_C_TEXT, w, LV_TEXT_ALIGN_LEFT);
    lv_obj_align(l, LV_ALIGN_LEFT_MID, 0, 0);
    return l;
}

/* --- Charts ----------------------------------------------------------------------- */

/* Fill opacity at point y: 40% · (chart bottom − y) / chart height. */
static lv_opa_t fill_opa(const lv_area_t *c, int32_t h, int32_t y)
{
    int32_t d = c->y1 + h - y;
    if (d <= 0) {
        return 0;
    }
    if (d >= h) {
        return DS_SYS_FILL_OPA;
    }
    return (lv_opa_t)(DS_SYS_FILL_OPA * d / h);
}

/*
 * Gradient under the series line (like lv_example_chart_area_gradient): under each
 * segment a triangle down to the lower end and a rectangle down to the chart bottom, in the color of
 * the line from the draw task (works with two series).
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

/* Image in the chart's place with its own buffer (cleared until the first drawing). */
static lv_obj_t *image_create(lv_obj_t *card, lv_draw_buf_t **buf_out)
{
    lv_obj_t *img = lv_image_create(card);
    lv_obj_set_pos(img, 0, DS_SYS_CHART_Y);
    lv_obj_set_size(img, DS_SYS_IN_W, DS_SYS_CHART_H);
    lv_draw_buf_t *buf =
        lv_draw_buf_create(DS_SYS_IN_W, DS_SYS_CHART_H, DS_SYS_IMAGE_CF, LV_STRIDE_AUTO);
    if (buf != NULL) {
        lv_draw_buf_clear(buf, NULL);
        lv_image_set_src(img, buf);
        lv_obj_add_event_cb(img, on_image_delete, LV_EVENT_DELETE, buf);
    }
    *buf_out = buf;
    return img;
}

/*
 * Draws the charts into their images when their points changed and the screen can be
 * seen (also partly, during a swipe). Hidden images (temperature without a sensor)
 * are skipped; they are drawn with the data that shows them again.
 */
static void draw_images(void)
{
    if (!s_sys.dirty || s_sys.mode != DS_SYS_CARDS || !lv_obj_is_visible(s_sys.root)) {
        return;
    }
    s_sys.dirty = false;
    /* Cards created in this update have no coordinates yet. */
    lv_obj_update_layout(s_sys.root);
    for (int i = 0; i < 4; i++) {
        lv_draw_buf_t *buf = s_sys.bufs[i];
        if (buf == NULL || lv_obj_is_hidden(s_sys.images[i])) {
            continue;
        }
        if (lv_snapshot_take_to_draw_buf(s_sys.charts[i], DS_SYS_IMAGE_CF, buf) != LV_RESULT_OK) {
            continue;
        }
        lv_image_cache_drop(buf);
        lv_obj_invalidate(s_sys.images[i]);
    }
}

/* Any carousel scroll (finger, animation, a tile set without one) comes before drawing. */
static void on_scroll(lv_event_t *e)
{
    (void)e;
    draw_images();
}

/* Hidden chart drawing into its image (which = slot in charts and images). */
static lv_obj_t *chart_create(lv_obj_t *card, ds_scr_system_chart_t which, int32_t lo, int32_t hi)
{
    lv_obj_t *chart = lv_chart_create(card);
    lv_obj_set_size(chart, DS_SYS_IN_W, DS_SYS_CHART_H);
    lv_obj_set_pos(chart, 0, DS_SYS_CHART_Y);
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
    s_sys.charts[which] = chart;
    s_sys.images[which] = image_create(card, &s_sys.bufs[which]);
    return chart;
}

static lv_chart_series_t *series_add(lv_obj_t *chart, uint32_t color)
{
    return lv_chart_add_series(chart, lv_color_hex(color), LV_CHART_AXIS_PRIMARY_Y);
}

/* Series points from history (range lo–hi), in chart units (unit: divisor). */
static void set_points(lv_obj_t *chart, lv_chart_series_t *ser, const ds_series_t *s, int32_t lo,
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
    lv_chart_set_series_values(chart, ser, pts, DS_SYSTEM_POINTS);
}

/* --- Building cards --------------------------------------------------------------- */

static void build_cpu(lv_obj_t *root)
{
    lv_obj_t *card = card_at(root, DS_SYS_PAD, DS_SYS_PAD, DS_SYS_CARD_H);
    lv_obj_t *left = title_row(card, DS_ICON_CPU, DS_C_SYS_CPU, "Procesor", NULL);
    s_sys.stale = ds_stale_mark_create(left);
    lv_obj_set_hidden(s_sys.stale, true);
    s_sys.cpu_value = big_value(value_box(card), DS_SYS_IN_W);
    s_sys.cpu_ser = series_add(chart_create(card, DS_SCR_SYSTEM_CPU, 0, 100), DS_C_SYS_CPU);
}

static void build_mem(lv_obj_t *root)
{
    lv_obj_t *card =
        card_at(root, DS_SYS_PAD + DS_SYS_CARD_W + DS_SYS_GAP, DS_SYS_PAD, DS_SYS_CARD_H);
    title_row(card, DS_ICON_RAM, DS_C_SYS_RAM, "Pamięć", NULL);
    lv_obj_t *box = value_box(card);
    s_sys.mem_value = big_value(box, DS_SYS_MEM_PCT_W);
    int32_t lh = lv_font_get_line_height(&ds_font_16);
    s_sys.mem_used = line_label(box, &ds_font_16, DS_C_MUTED, DS_SYS_MEM_LINES_W,
                                LV_TEXT_ALIGN_RIGHT);
    lv_obj_align(s_sys.mem_used, LV_ALIGN_RIGHT_MID, 0, -lh / 2);
    s_sys.mem_swap = line_label(box, &ds_font_16, DS_C_MUTED, DS_SYS_MEM_LINES_W,
                                LV_TEXT_ALIGN_RIGHT);
    lv_obj_align(s_sys.mem_swap, LV_ALIGN_RIGHT_MID, 0, lh - lh / 2);
    s_sys.mem_ser = series_add(chart_create(card, DS_SCR_SYSTEM_RAM, 0, 100), DS_C_SYS_RAM);
}

static void build_temp(lv_obj_t *root)
{
    lv_obj_t *card =
        card_at(root, DS_SYS_PAD, DS_SYS_PAD + DS_SYS_CARD_H + DS_SYS_GAP, DS_SYS_CARD_H);
    title_row(card, DS_ICON_TEMP, DS_C_SYS_TEMP, "Temperatura", NULL);
    s_sys.temp_value = big_value(value_box(card), DS_SYS_IN_W);
    s_sys.temp_ser =
        series_add(chart_create(card, DS_SCR_SYSTEM_TEMP, 20, 100), DS_C_SYS_TEMP);

    /* In place of the chart, when there is no sensor. */
    s_sys.no_sensor =
        line_label(card, &ds_font_16, DS_C_MUTED, DS_SYS_IN_W, LV_TEXT_ALIGN_CENTER);
    lv_label_set_text(s_sys.no_sensor, "Brak czujnika temperatury");
    int32_t lh = lv_font_get_line_height(&ds_font_16);
    lv_obj_set_pos(s_sys.no_sensor, 0, DS_SYS_CHART_Y + (DS_SYS_CHART_H - lh) / 2);
    lv_obj_set_hidden(s_sys.no_sensor, true);
}

/* Network line: arrow in the series color and throughput. */
static lv_obj_t *net_line(lv_obj_t *box, int32_t y, const char *icon, uint32_t color)
{
    lv_obj_t *icon_l = ds_scr_label(box, &ds_icons_24, color, icon);
    lv_obj_set_pos(icon_l, 0, y);
    lv_obj_t *l = line_label(box, &ds_font_20, DS_C_TEXT,
                             DS_SYS_IN_W - DS_SYS_NET_ICON_W - DS_SYS_NET_GAP, LV_TEXT_ALIGN_LEFT);
    int32_t lh = lv_font_get_line_height(&ds_font_20);
    lv_obj_set_pos(l, DS_SYS_NET_ICON_W + DS_SYS_NET_GAP, y + (DS_SYS_ROW_H - lh) / 2);
    return l;
}

static void build_net(lv_obj_t *root)
{
    lv_obj_t *card = card_at(root, DS_SYS_PAD + DS_SYS_CARD_W + DS_SYS_GAP,
                             DS_SYS_PAD + DS_SYS_CARD_H + DS_SYS_GAP, DS_SYS_CARD_H);
    lv_obj_t *row = NULL;
    title_row(card, DS_ICON_NETWORK, DS_C_SYS_NET_DOWN, "Sieć", &row);
    s_sys.net_scale =
        line_label(row, &ds_font_16, DS_C_MUTED, DS_SYS_NET_SCALE_W, LV_TEXT_ALIGN_RIGHT);
    lv_obj_align(s_sys.net_scale, LV_ALIGN_RIGHT_MID, 0, 0);

    lv_obj_t *box = value_box(card);
    s_sys.net_down = net_line(box, 0, DS_ICON_DOWN, DS_C_SYS_NET_DOWN);
    s_sys.net_up = net_line(box, DS_SYS_ROW_H, DS_ICON_UP, DS_C_SYS_NET_UP);

    lv_obj_t *chart = chart_create(card, DS_SCR_SYSTEM_NET, 0, 1);
    /* Download first, then upload. */
    s_sys.down_ser = series_add(chart, DS_C_SYS_NET_DOWN);
    s_sys.up_ser = series_add(chart, DS_C_SYS_NET_UP);
}

static void proc_rows(lv_obj_t *card, int32_t y, ds_sys_row_t rows[DS_SYSTEM_TOP])
{
    for (int i = 0; i < DS_SYSTEM_TOP; i++) {
        lv_obj_t *row = ds_scr_box(card);
        lv_obj_set_size(row, DS_SYS_IN_W, DS_SYS_ROW_H);
        lv_obj_set_pos(row, 0, y + i * DS_SYS_ROW_H);
        rows[i].row = row;
        rows[i].name = line_label(row, &ds_font_16, DS_C_TEXT, DS_SYS_NAME_W, LV_TEXT_ALIGN_LEFT);
        lv_obj_align(rows[i].name, LV_ALIGN_LEFT_MID, 0, 0);
        rows[i].value =
            line_label(row, &ds_font_16, DS_C_MUTED, DS_SYS_PROC_VALUE_W, LV_TEXT_ALIGN_RIGHT);
        lv_obj_align(rows[i].value, LV_ALIGN_RIGHT_MID, 0, 0);
    }
}

static void build_side(lv_obj_t *root)
{
    lv_obj_t *card =
        card_at(root, DS_SYS_PAD + 2 * (DS_SYS_CARD_W + DS_SYS_GAP), DS_SYS_PAD, DS_SYS_SIDE_H);
    int32_t lh = lv_font_get_line_height(&ds_font_16);

    /* Disk: title with percentage, bar, used out of total. */
    lv_obj_t *row = NULL;
    title_row(card, DS_ICON_DISK, DS_C_SYS_DISK, "Dysk", &row);
    s_sys.disk_pct =
        line_label(row, &ds_font_20, DS_C_TEXT, DS_SYS_DISK_PCT_W, LV_TEXT_ALIGN_RIGHT);
    lv_obj_align(s_sys.disk_pct, LV_ALIGN_RIGHT_MID, 0, 0);

    lv_obj_t *bar = lv_bar_create(card);
    lv_obj_set_size(bar, DS_SYS_IN_W, DS_SYS_BAR_H);
    lv_obj_set_pos(bar, 0, DS_SYS_BAR_Y);
    lv_bar_set_range(bar, 0, 100);
    lv_obj_set_style_radius(bar, DS_SYS_BAR_H / 2, LV_PART_MAIN);
    lv_obj_set_style_radius(bar, DS_SYS_BAR_H / 2, LV_PART_INDICATOR);
    lv_obj_set_style_bg_opa(bar, LV_OPA_COVER, LV_PART_MAIN);
    lv_obj_set_style_bg_color(bar, lv_color_hex(DS_C_CHIP), LV_PART_MAIN);
    lv_obj_set_style_bg_opa(bar, LV_OPA_COVER, LV_PART_INDICATOR);
    lv_obj_set_style_bg_color(bar, lv_color_hex(DS_C_SYS_DISK), LV_PART_INDICATOR);
    lv_obj_set_style_pad_all(bar, 0, LV_PART_MAIN);
    s_sys.disk_bar = bar;

    s_sys.disk_text = line_label(card, &ds_font_16, DS_C_MUTED, DS_SYS_IN_W, LV_TEXT_ALIGN_LEFT);
    lv_obj_set_pos(s_sys.disk_text, 0, DS_SYS_DISK_TEXT_Y);

    /* Processes: header, then CPU and RAM lists. */
    int32_t y = DS_SYS_DISK_TEXT_Y + lh + DS_SYS_PROC_GAP;
    title_row(card, DS_ICON_PROCESSES, DS_C_MUTED, "Procesy", &row);
    lv_obj_set_pos(row, 0, y);
    y += DS_SYS_TITLE_H + DS_SYS_SUB_GAP;

    lv_obj_t *sub = ds_scr_label(card, &ds_font_16, DS_C_MUTED, "CPU");
    lv_obj_set_pos(sub, 0, y);
    y += lh;
    proc_rows(card, y, s_sys.cpu_rows);
    y += DS_SYSTEM_TOP * DS_SYS_ROW_H + DS_SYS_SUB_GAP;

    sub = ds_scr_label(card, &ds_font_16, DS_C_MUTED, "RAM");
    lv_obj_set_pos(sub, 0, y);
    y += lh;
    proc_rows(card, y, s_sys.mem_rows);
}

static void build_cards(lv_obj_t *root)
{
    build_cpu(root);
    build_mem(root);
    build_temp(root);
    build_net(root);
    build_side(root);
}

/* --- Filling ---------------------------------------------------------------------- */

/* List rows: n processes, an empty list is "—" in the first row without a value. */
static void fill_rows(ds_sys_row_t rows[DS_SYSTEM_TOP], int n, const char *const names[],
                      const char *const values[])
{
    for (int i = 0; i < DS_SYSTEM_TOP; i++) {
        bool shown = i < n || (n == 0 && i == 0);
        lv_obj_set_hidden(rows[i].row, !shown);
        if (!shown) {
            continue;
        }
        if (n == 0) {
            set_text(rows[i].name, "—");
            lv_obj_set_hidden(rows[i].value, true);
        } else {
            set_text(rows[i].name, names[i]);
            set_text(rows[i].value, values[i]);
            lv_obj_set_hidden(rows[i].value, false);
        }
    }
}

static void fill_processes(const ds_system_t *s)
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
    fill_rows(s_sys.cpu_rows, n, names, values);

    n = s->n_top_mem < DS_SYSTEM_TOP ? s->n_top_mem : DS_SYSTEM_TOP;
    for (int i = 0; i < n; i++) {
        names[i] = s->top_mem[i].name;
        ds_fmt_bytes(s->top_mem[i].memory_bytes, buf[i], sizeof(buf[i]));
        values[i] = buf[i];
    }
    fill_rows(s_sys.mem_rows, n, names, values);
}

static void fill(const ds_system_t *s, bool stale)
{
    char buf[64];
    char pair[48];

    lv_obj_set_hidden(s_sys.stale, !stale);

    /* Processor. */
    fmt_pct(s->cpu_pct, buf, sizeof(buf));
    set_text(s_sys.cpu_value, buf);
    set_points(s_sys.charts[DS_SCR_SYSTEM_CPU], s_sys.cpu_ser, &s->cpu_history, 0, 100, 1);

    /* Memory. */
    fmt_pct(s->mem_pct, buf, sizeof(buf));
    set_text(s_sys.mem_value, buf);
    ds_fmt_bytes_pair(s->mem_used, s->mem_total, pair, sizeof(pair));
    set_text(s_sys.mem_used, pair);
    if (s->swap_total == 0) {
        set_text(s_sys.mem_swap, "swap —");
    } else {
        ds_fmt_bytes_pair(s->swap_used, s->swap_total, pair, sizeof(pair));
        snprintf(buf, sizeof(buf), "swap %s", pair);
        set_text(s_sys.mem_swap, buf);
    }
    set_points(s_sys.charts[DS_SCR_SYSTEM_RAM], s_sys.mem_ser, &s->mem_history, 0, 100, 1);

    /* Temperature: without a sensor a label instead of a chart. */
    if (s->temp_present && s->temp_c != DS_SYSTEM_NONE) {
        snprintf(buf, sizeof(buf), "%d °C", (int)s->temp_c);
    } else {
        snprintf(buf, sizeof(buf), "%s", "—");
    }
    set_text(s_sys.temp_value, buf);
    lv_obj_set_hidden(s_sys.images[DS_SCR_SYSTEM_TEMP], !s->temp_present);
    lv_obj_set_hidden(s_sys.no_sensor, s->temp_present);
    set_points(s_sys.charts[DS_SCR_SYSTEM_TEMP], s_sys.temp_ser, &s->temp_history, 20, 100, 1);

    /* Network: scale from the steps, chart in kB/s. */
    ds_fmt_rate(s->net_down, buf, sizeof(buf));
    set_text(s_sys.net_down, buf);
    ds_fmt_rate(s->net_up, buf, sizeof(buf));
    set_text(s_sys.net_up, buf);
    int32_t scale = ds_system_net_scale(s);
    char rate[32];
    ds_fmt_rate(scale, rate, sizeof(rate));
    snprintf(buf, sizeof(buf), "skala %s", rate);
    set_text(s_sys.net_scale, buf);
    lv_obj_t *net = s_sys.charts[DS_SCR_SYSTEM_NET];
    lv_chart_set_axis_range(net, LV_CHART_AXIS_PRIMARY_Y, 0, scale / DS_SYS_NET_UNIT);
    set_points(net, s_sys.down_ser, &s->net_down_history, 0, scale, DS_SYS_NET_UNIT);
    set_points(net, s_sys.up_ser, &s->net_up_history, 0, scale, DS_SYS_NET_UNIT);

    /* Disk. */
    int32_t disk = s->disk_present ? s->disk_pct : DS_SYSTEM_NONE;
    fmt_pct(disk, buf, sizeof(buf));
    set_text(s_sys.disk_pct, buf);
    int32_t bar = disk == DS_SYSTEM_NONE ? 0 : disk;
    if (lv_bar_get_value(s_sys.disk_bar) != bar) {
        lv_bar_set_value(s_sys.disk_bar, bar, LV_ANIM_OFF);
    }
    if (s->disk_present) {
        ds_fmt_bytes_pair(s->disk_used, s->disk_total, pair, sizeof(pair));
        set_text(s_sys.disk_text, pair);
    } else {
        set_text(s_sys.disk_text, "brak danych");
    }

    fill_processes(s);

    s_sys.dirty = true;
    draw_images();
}

/* --- Screen --------------------------------------------------------------------------- */

/* Removes the tile content (cards, the unavailable card or a label). */
static void clear_content(void)
{
    lv_obj_t *root = s_sys.root;
    lv_obj_t *scroller = s_sys.scroller;
    lv_obj_clean(root);
    memset(&s_sys, 0, sizeof(s_sys));
    s_sys.root = root;
    s_sys.scroller = scroller;
    s_sys.mode = DS_SYS_NONE;
}

static void on_root_delete(lv_event_t *e)
{
    (void)e;
    /* A no-op when the tileview itself is being deleted (its callbacks are gone). */
    if (s_sys.scroller != NULL) {
        lv_obj_remove_event_cb(s_sys.scroller, on_scroll);
    }
    memset(&s_sys, 0, sizeof(s_sys));
}

static void create(lv_obj_t *tile)
{
    memset(&s_sys, 0, sizeof(s_sys));
    lv_obj_t *root = ds_scr_box(tile);
    lv_obj_set_size(root, LV_PCT(100), LV_PCT(100));
    lv_obj_add_event_cb(root, on_root_delete, LV_EVENT_DELETE, NULL);
    s_sys.root = root;
    s_sys.scroller = lv_obj_get_parent(tile);
    if (s_sys.scroller != NULL) {
        lv_obj_add_event_cb(s_sys.scroller, on_scroll, LV_EVENT_SCROLL, NULL);
    }
}

static void update(const ds_model_t *m, ds_slot_mask_t changed)
{
    (void)changed;
    if (s_sys.root == NULL || m == NULL) {
        return;
    }
    ds_topic_view_t view = ds_ui_topic_view(m, DS_T_SYSTEM);
    const ds_system_t *sys = ds_model_system(m, "system");
    if (sys != NULL && (view == DS_VIEW_DATA || view == DS_VIEW_STALE)) {
        if (s_sys.mode != DS_SYS_CARDS) {
            clear_content();
            build_cards(s_sys.root);
            s_sys.mode = DS_SYS_CARDS;
        }
        fill(sys, view == DS_VIEW_STALE);
        return;
    }
    if (view == DS_VIEW_UNAVAILABLE) {
        clear_content();
        lv_obj_t *box = ds_scr_box(s_sys.root);
        lv_obj_set_width(box, DS_UI_SCREEN_W - 2 * DS_SYS_PAD);
        lv_obj_set_pos(box, DS_SYS_PAD, DS_SYS_PAD);
        ds_ui_unavailable_card(box, m, DS_T_SYSTEM, "Komputer");
        s_sys.mode = DS_SYS_UNAVAILABLE;
        return;
    }
    if (s_sys.mode != DS_SYS_EMPTY) {
        clear_content();
        lv_obj_t *l = ds_scr_label(s_sys.root, &ds_font_16, DS_C_MUTED, "Brak danych o komputerze");
        lv_obj_center(l);
        s_sys.mode = DS_SYS_EMPTY;
    }
}

static const ds_screen_ops_t s_ops = {create, update, k_topics};

const ds_screen_ops_t *ds_scr_system_ops(void)
{
    return &s_ops;
}
