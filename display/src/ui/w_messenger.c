#include "ui/w_messenger.h"

#include <stdlib.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "cJSON.h"
#include "ui/ds_theme.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"
#include "ui/w_comm_util.h"

/* State of one messenger widget. */
typedef struct {
    ds_scr_panel_t panel;
    bool whatsapp;
    lv_obj_t *badge;
    lv_obj_t *stale;
    lv_obj_t *dot;
    lv_obj_t *status;
} msgr_t;

static void on_clicked(lv_event_t *e)
{
    msgr_t *w = lv_event_get_user_data(e);
    char *params = ds_scr_params1("app", w->whatsapp ? "whatsapp" : "messenger");
    ds_scr_action(w->panel.card, DS_SCR_BUSY_DISABLE, "messengers.open", params, NULL);
    cJSON_free(params);
}

/* From this box height (two rows) the card draws a larger icon and text. */
#define BIG_FROM_H 170

static void *create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    bool big = ds_wc_box_height(l, cfg) >= BIG_FROM_H;
    msgr_t *w = calloc(1, sizeof(*w));
    if (w == NULL) {
        return NULL;
    }
    w->whatsapp = cfg->app == DS_LAYOUT_APP_WHATSAPP;
    const char *name = w->whatsapp ? "WhatsApp" : "Messenger";
    ds_scr_panel_create(&w->panel, parent, DS_T_MESSENGERS, name);
    ds_wc_panel_fill(&w->panel);
    lv_obj_t *card = w->panel.card;
    lv_obj_set_flex_flow(card, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(card, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(card, 14, 0);
    lv_obj_set_style_pad_hor(card, 16, 0);
    lv_obj_set_style_opa(card, LV_OPA_60, LV_STATE_DISABLED);
    lv_obj_set_style_bg_color(card, lv_color_hex(DS_C_PRESSED), LV_STATE_PRESSED);
    lv_obj_add_event_cb(card, on_clicked, LV_EVENT_SHORT_CLICKED, w);

    lv_obj_t *icon = ds_source_icon_create(card, w->whatsapp ? DS_ICON_WHATSAPP : DS_ICON_MESSENGER,
                                           w->whatsapp ? DS_C_WHATSAPP : DS_C_MESSENGER, big ? 64 : 48);
    w->badge = ds_badge_create(icon);
    lv_obj_align(w->badge, LV_ALIGN_TOP_RIGHT, 12, -10);

    lv_obj_t *col = ds_scr_box(card);
    lv_obj_set_flex_grow(col, 1);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(col, 2, 0);
    lv_obj_t *title = ds_scr_box(col);
    lv_obj_set_flex_flow(title, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(title, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(title, 8, 0);
    ds_scr_label(title, big ? &ds_font_28 : &ds_font_20, DS_C_TEXT, name);
    w->stale = ds_stale_mark_create(title);
    lv_obj_set_hidden(w->stale, true);
    lv_obj_t *st = ds_scr_box(col);
    lv_obj_set_flex_flow(st, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(st, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(st, 6, 0);
    w->dot = ds_scr_box(st);
    lv_obj_set_size(w->dot, big ? 10 : 8, big ? 10 : 8);
    lv_obj_set_style_radius(w->dot, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_opa(w->dot, LV_OPA_COVER, 0);
    w->status = ds_scr_label(st, big ? &ds_font_20 : &ds_font_16, DS_C_MUTED, "");

    ds_scr_label(card, big ? &ds_icons_32 : &ds_icons_24, DS_C_MUTED, DS_ICON_OPEN);
    return w;
}

static void update(void *state, const ds_model_t *m, ds_slot_mask_t changed)
{
    msgr_t *w = state;
    (void)changed;
    if (w == NULL || m == NULL) {
        return;
    }
    const ds_messengers_t *ms = ds_model_messengers(m, "messengers");
    const ds_messenger_app_t *a = ms == NULL ? NULL : w->whatsapp ? &ms->whatsapp : &ms->messenger;
    ds_topic_view_t view = ds_scr_panel_update(&w->panel, m);
    bool data = a != NULL && (view == DS_VIEW_DATA || view == DS_VIEW_STALE);
    lv_obj_set_hidden(w->stale, view != DS_VIEW_STALE);
    ds_badge_set(w->badge, data ? a->unread : 0);
    if (!data) {
        lv_label_set_text(w->status, "");
        lv_obj_set_hidden(w->dot, true);
        return;
    }
    lv_obj_set_hidden(w->dot, false);
    lv_obj_set_style_bg_color(w->dot, lv_color_hex(a->open ? DS_C_OK : DS_C_PAST), 0);
    lv_label_set_text(w->status, a->open ? "otwarty" : "zamknięty");
}

static void destroy(void *state)
{
    free(state);
}

static const ds_widget_type_t k_type = {"messenger", 3, 1, create, update, destroy, NULL};

const ds_widget_type_t *ds_w_messenger_type(void)
{
    return &k_type;
}
