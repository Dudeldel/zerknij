/*
 * Widget "mic": the "Mikrofon" card with the state and a toggle (ported from the Music
 * screen). The toggle owns its mic.set_mute action (ds_scr_action): inactive while it runs,
 * its result sets the position (an error restores the previous one), and the topic does not
 * move it meanwhile. Narrower than W_MIC_ICON_MIN_W the card has no icon.
 */
#include "ui/w_mic.h"

#include <stdio.h>
#include <stdlib.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "cJSON.h"
#include "model/ds_topics.h"
#include "ui/ds_theme.h"
#include "ui/ds_ui.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"
#include "ui/w_generic.h"

#define W_MIC_ICON 40
#define W_MIC_ICON_MIN_W 300

typedef struct {
    char topic[DS_STR_TOPIC];
    lv_obj_t *root; /* the box's only child, user data: this state */
    lv_obj_t *icon; /* NULL in a narrow card */
    lv_obj_t *state;
    lv_obj_t *sw;
    bool ok;           /* the topic has data: the toggle is active */
    bool prev_checked; /* toggle position before the tap */
} w_mic_t;

static void set_checked(w_mic_t *st, bool checked)
{
    if (checked) {
        lv_obj_add_state(st->sw, LV_STATE_CHECKED);
    } else {
        lv_obj_remove_state(st->sw, LV_STATE_CHECKED);
    }
}

/* Icon and description by toggle position (on = the microphone works), the toggle's state. */
static void refresh(w_mic_t *st)
{
    bool on = lv_obj_has_state(st->sw, LV_STATE_CHECKED);
    if (st->icon != NULL) {
        uint32_t color = !st->ok ? DS_C_MUTED : (on ? DS_C_OK : DS_C_DANGER);
        lv_color_t c = lv_color_hex(color);
        lv_obj_set_style_bg_color(st->icon, c, 0);
        lv_obj_set_style_bg_grad_color(st->icon, lv_color_darken(c, 38), 0);
        lv_obj_set_style_shadow_color(st->icon, c, 0);
        lv_label_set_text(lv_obj_get_child(st->icon, 0),
                          on || !st->ok ? DS_ICON_MIC : DS_ICON_MIC_OFF);
    }
    lv_label_set_text(st->state, !st->ok ? "niedostępny" : (on ? "włączony" : "wyciszony"));
    if (st->ok && !ds_scr_action_pending(st->sw)) {
        lv_obj_remove_state(st->sw, LV_STATE_DISABLED);
    } else {
        lv_obj_add_state(st->sw, LV_STATE_DISABLED);
    }
}

/* Position from the mic.set_mute result ({"muted": bool}); false when it cannot be read. */
static bool result_muted(const ds_action_result_t *res, bool *muted)
{
    if (res->result_json == NULL) {
        return false;
    }
    cJSON *root = cJSON_Parse(res->result_json);
    cJSON *v = cJSON_GetObjectItemCaseSensitive(root, "muted");
    bool ok = cJSON_IsBool(v);
    if (ok) {
        *muted = cJSON_IsTrue(v);
    }
    cJSON_Delete(root);
    return ok;
}

static void on_done(lv_obj_t *owner, const ds_action_result_t *res)
{
    /* The toggle owns the action, so the widget is alive. */
    w_mic_t *st = lv_obj_get_user_data(owner);
    bool muted = false;
    if (res->ok && result_muted(res, &muted)) {
        set_checked(st, !muted);
    } else if (!res->ok) {
        set_checked(st, st->prev_checked);
    }
    refresh(st);
    if (!res->ok) {
        ds_ui_error(ds_ui_action_error_text(res));
    }
}

static void on_changed(lv_event_t *e)
{
    lv_obj_t *sw = lv_event_get_current_target_obj(e);
    w_mic_t *st = lv_obj_get_user_data(sw);
    bool on = lv_obj_has_state(sw, LV_STATE_CHECKED);
    if (!st->ok || ds_scr_action_pending(sw)) {
        set_checked(st, !on);
        return;
    }
    st->prev_checked = !on;
    ds_scr_action(sw, DS_SCR_BUSY_NONE, "mic.set_mute",
                  on ? "{\"muted\":false}" : "{\"muted\":true}", on_done);
    refresh(st);
}

static void *mic_create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    w_mic_t *st = calloc(1, sizeof(*st));
    if (st == NULL) {
        return NULL;
    }
    const char *topic = ds_layout_widget_topic(l, cfg, 0);
    snprintf(st->topic, sizeof(st->topic), "%s", topic != NULL ? topic : "");
    int32_t w = ds_wg_box_w(parent);
    int32_t h = ds_wg_box_h(parent);
    st->root = ds_scr_box(parent);
    lv_obj_set_size(st->root, w, h);
    lv_obj_set_user_data(st->root, st);

    lv_obj_t *card = ds_card_create(st->root);
    lv_obj_set_size(card, LV_PCT(100), LV_PCT(100));
    lv_obj_set_flex_flow(card, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(card, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(card, 12, 0);
    lv_obj_set_style_pad_ver(card, 10, 0);

    if (w >= W_MIC_ICON_MIN_W) {
        st->icon = ds_source_icon_create(card, DS_ICON_MIC, DS_C_OK, W_MIC_ICON);
    }
    lv_obj_t *col = ds_scr_box(card);
    lv_obj_set_flex_grow(col, 1);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    ds_scr_label_dots(col, &ds_font_20, DS_C_TEXT, "Mikrofon");
    st->state = ds_scr_label_dots(col, &ds_font_16, DS_C_MUTED, "");

    st->sw = lv_switch_create(card);
    lv_obj_set_size(st->sw, 64, 34);
    lv_obj_set_style_bg_color(st->sw, lv_color_hex(DS_C_OK),
                              LV_PART_INDICATOR | LV_STATE_CHECKED);
    lv_obj_set_style_recolor_opa(st->sw, LV_OPA_TRANSP, LV_STATE_DISABLED);
    lv_obj_set_style_opa(st->sw, LV_OPA_50, LV_STATE_DISABLED);
    lv_obj_set_user_data(st->sw, st);
    lv_obj_add_event_cb(st->sw, on_changed, LV_EVENT_VALUE_CHANGED, NULL);
    refresh(st);
    return st;
}

static void mic_update(void *state, const ds_model_t *m, ds_slot_mask_t changed)
{
    w_mic_t *st = state;
    if (st == NULL || !ds_model_changed(m, changed, st->topic)) {
        return;
    }
    ds_wg_state_t view = ds_wg_state(m, st->topic);
    const ds_mic_t *mic = ds_model_mic(m, st->topic);
    st->ok = mic != NULL && (view == DS_WG_DATA || view == DS_WG_STALE);
    /* While an action runs its result sets the position, not the topic. */
    if (!ds_scr_action_pending(st->sw)) {
        set_checked(st, st->ok && !mic->muted);
    }
    refresh(st);
}

static void mic_destroy(void *state)
{
    free(state);
}

static const ds_widget_type_t k_type = {"mic", 2, 1, mic_create, mic_update, mic_destroy, NULL};

const ds_widget_type_t *ds_w_mic_type(void)
{
    return &k_type;
}

lv_obj_t *ds_w_mic_switch(lv_obj_t *box)
{
    lv_obj_t *root = box != NULL ? lv_obj_get_child(box, 0) : NULL;
    w_mic_t *st = root != NULL ? lv_obj_get_user_data(root) : NULL;
    return st != NULL ? st->sw : NULL;
}
