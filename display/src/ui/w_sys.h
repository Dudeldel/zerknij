/*
 * Shared part of the Computer widgets (cpu, memory, temperature, network, disk,
 * processes; layouts plan E8): each reads the system topic (its first layout topic) and
 * draws one card filling its box, like the cards of the former Computer screen.
 *
 * The card is created on the first DATA or STALE; later topics (every 2 s) only change
 * texts, chart points, the bar and the visibility of objects, without creating and
 * removing objects (ESP). UNAVAILABLE gives the grey card with the widget's title and the
 * error, no data (start, lock, disconnect, a topic that is off) a card with only the title
 * and "Brak danych"; returning to data creates the card anew.
 *
 * A chart is hidden and drawn (lv_snapshot) into an image shown in its place, once per
 * change of its points (issue #100: the area fill costs two draw tasks per line segment,
 * which in every frame of a swipe made the board stutter). Each widget draws its image
 * only while its box can be seen; data arriving while its tile is out of view is drawn on
 * the carousel's next LV_EVENT_SCROLL that brings it into view (a hook per instance on
 * ds_carousel_view(), removed when the widget is destroyed).
 */
#ifndef DS_W_SYS_H
#define DS_W_SYS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "lvgl.h"
#include "model/ds_layout.h"
#include "model/ds_model.h"
#include "model/ds_topics.h"

/* Card interior, from the top: title row, 6 px, values, 6 px, chart (the rest). */
#define DS_WSYS_PAD 14
#define DS_WSYS_TITLE_H 24
#define DS_WSYS_VALUE_Y 30
#define DS_WSYS_VALUE_H 48
#define DS_WSYS_CHART_Y 84
#define DS_WSYS_ROW_H 24

/* Process list row. */
typedef struct {
    lv_obj_t *row;
    lv_obj_t *name;
    lv_obj_t *value;
} ds_wsys_row_t;

typedef struct ds_wsys ds_wsys_t;

/* One Computer widget type. */
typedef struct {
    const char *title; /* card title, also of the grey card */
    const char *icon;  /* DS_ICON_* in ds_icons_24 */
    uint32_t color;    /* icon color */
    bool chart;        /* draws a chart image (hooks the carousel's scroll) */
    /* Builds the card's content under the title row (w->card, w->in_w, w->in_h). */
    void (*build)(ds_wsys_t *w);
    /* Fills the content from the topic (every update with data). */
    void (*fill)(ds_wsys_t *w, const ds_system_t *s);
} ds_wsys_ops_t;

/* State of one widget instance; the type's fields are used by its build and fill. */
struct ds_wsys {
    const ds_wsys_ops_t *ops;
    const ds_layout_t *layout;
    const ds_layout_widget_t *cfg;
    lv_obj_t *box;
    lv_obj_t *view; /* carousel tileview with the scroll hook, NULL without */
    int mode;
    int32_t in_w, in_h; /* card interior */

    lv_obj_t *card;
    lv_obj_t *title_row; /* full-width row: the title on the left, room on the right */
    lv_obj_t *stale;

    /* Chart and its image (buf owned by the image, freed in its LV_EVENT_DELETE). */
    lv_obj_t *chart;
    lv_obj_t *image;
    lv_draw_buf_t *buf;
    bool dirty; /* chart points changed since the image was drawn */
    lv_chart_series_t *ser[2];

    /* Texts and parts of the types. */
    lv_obj_t *value;
    lv_obj_t *line[2];
    lv_obj_t *aux;
    lv_obj_t *bar;
    ds_wsys_row_t rows[2][DS_SYSTEM_TOP];
};

/* ds_widget_type_t callbacks shared by the six types (create takes the type's ops). */
void *ds_wsys_create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg,
                     const ds_wsys_ops_t *ops);
void ds_wsys_update(void *state, const ds_model_t *m, ds_slot_mask_t changed);
void ds_wsys_destroy(void *state);

/* --- Helpers for build and fill ---------------------------------------------------- */

/* Label on one line of fixed width, with an ellipsis. */
lv_obj_t *ds_wsys_label(lv_obj_t *parent, const lv_font_t *font, uint32_t color, int32_t w,
                        lv_text_align_t align);

/* Changes a label's text only for different content (no invalidation every 2 s). */
void ds_wsys_set_text(lv_obj_t *l, const char *text);

/* "23%", or "—" for DS_SYSTEM_NONE. */
void ds_wsys_fmt_pct(int32_t pct, char *out, size_t cap);

/* Values row under the title (in_w × DS_WSYS_VALUE_H at DS_WSYS_VALUE_Y). */
lv_obj_t *ds_wsys_value_box(ds_wsys_t *w);

/* Large value (ds_font_28) of width wd, vertically centered on the left of box. */
lv_obj_t *ds_wsys_big_value(lv_obj_t *box, int32_t wd);

/*
 * Hidden line chart with the range lo–hi from DS_WSYS_CHART_Y to the card's bottom and
 * its image in the same place (w->chart, w->image, w->buf).
 */
lv_obj_t *ds_wsys_chart_create(ds_wsys_t *w, int32_t lo, int32_t hi);

/* Series in color on the chart's primary axis. */
lv_chart_series_t *ds_wsys_series_add(ds_wsys_t *w, uint32_t color);

/*
 * Points of history s (range lo–hi) in chart units (divided by unit, rounded), all at
 * once; marks the image for drawing.
 */
void ds_wsys_set_points(ds_wsys_t *w, lv_chart_series_t *ser, const ds_series_t *s, int32_t lo,
                        int32_t hi, int32_t unit);

#endif /* DS_W_SYS_H */
