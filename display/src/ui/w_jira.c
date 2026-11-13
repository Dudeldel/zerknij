/*
 * Widget "jira" (layouts plan E6): tickets grouped by status (the former Work screen's left
 * column). A ticket opens a window with "Otwórz" and "Zmień status" (a list of transitions
 * from jira.transitions); a long press refreshes the topic.
 *
 * The window's content is deleted asynchronously, so its handlers reach the widget state only
 * while the window is ours: on_close detaches them (modal.open false, pending actions
 * cancelled) and destroy closes the window first.
 */
#include "ui/w_jira.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "cJSON.h"
#include "model/ds_text.h"
#include "ui/ds_modal.h"
#include "ui/ds_theme.h"
#include "ui/ds_toast.h"
#include "ui/ds_widgets.h"
#include "ui/w_work_util.h"

/* Maximum transitions shown in the ticket window. */
#define MAX_TRANSITIONS 16
/* Transition id: digits (daemon: up to 10). */
#define TRANSITION_ID_CAP 16
/* Ticket key (daemon: up to 32 characters). */
#define KEY_CAP 40

typedef struct {
    w_col_t col;
    /* Ticket window: valid until closed (on_modal_close zeroes it). */
    struct {
        bool open;
        char key[KEY_CAP];
        lv_obj_t *open_btn;
        lv_obj_t *change_btn;
        lv_obj_t *transitions;
        char ids[MAX_TRANSITIONS][TRANSITION_ID_CAP];
    } modal;
} jira_t;

/* The state of a window object (set with lv_obj_set_user_data on the objects with handlers). */
static jira_t *state_of(lv_obj_t *obj)
{
    return lv_obj_get_user_data(obj);
}

/* --- Ticket window ----------------------------------------------------------------- */

static void on_modal_close(void *user)
{
    jira_t *st = user;
    /* Action results from the window will not reach the content being removed. */
    ds_scr_action_cancel(st->modal.open_btn);
    ds_scr_action_cancel(st->modal.change_btn);
    if (st->modal.transitions != NULL) {
        uint32_t n = lv_obj_get_child_count(st->modal.transitions);
        for (uint32_t i = 0; i < n; i++) {
            ds_scr_action_cancel(lv_obj_get_child(st->modal.transitions, (int32_t)i));
        }
    }
    memset(&st->modal, 0, sizeof(st->modal));
}

static void on_close_done(lv_obj_t *owner, const ds_action_result_t *res)
{
    (void)owner;
    if (ds_scr_check_result(res)) {
        ds_modal_close();
    }
}

static void on_open_clicked(lv_event_t *e)
{
    jira_t *st = lv_event_get_user_data(e);
    char *params = ds_scr_params1("key", st->modal.key);
    ds_scr_action(st->modal.open_btn, DS_SCR_BUSY_BUTTON, "jira.open", params, on_close_done);
    cJSON_free(params);
}

static void on_transition_done(lv_obj_t *owner, const ds_action_result_t *res)
{
    jira_t *st = state_of(owner);
    if (st->modal.change_btn != NULL && !ds_scr_action_pending(st->modal.change_btn)) {
        lv_obj_remove_state(st->modal.change_btn, LV_STATE_DISABLED);
    }
    if (!ds_scr_check_result(res)) {
        return;
    }
    /* New status from the result, and without it the transition name from the row. */
    char buf[KEY_CAP + DS_STR_NAME + 8];
    cJSON *root = res->result_json != NULL ? cJSON_Parse(res->result_json) : NULL;
    const char *status = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "status"));
    if (status != NULL && status[0] != '\0') {
        snprintf(buf, sizeof(buf), "%s → %s", st->modal.key, status);
    } else {
        snprintf(buf, sizeof(buf), "%s: zmieniono status", st->modal.key);
    }
    cJSON_Delete(root);
    char text[DS_STR_TEXT];
    ds_text_copy(text, sizeof(text), buf);
    ds_modal_close();
    ds_toast_info("jira", text);
}

static void on_transition_clicked(lv_event_t *e)
{
    lv_obj_t *row = lv_event_get_current_target(e);
    jira_t *st = state_of(row);
    uint32_t i = (uint32_t)(uintptr_t)lv_event_get_user_data(e);
    if (i >= MAX_TRANSITIONS || st->modal.ids[i][0] == '\0') {
        return;
    }
    char *params = ds_scr_params2("key", st->modal.key, "transition_id", st->modal.ids[i]);
    /* During a transition the transition list must not be rebuilt. */
    if (ds_scr_action(row, DS_SCR_BUSY_DISABLE, "jira.transition", params, on_transition_done) &&
        ds_scr_action_pending(row) && st->modal.change_btn != NULL) {
        lv_obj_add_state(st->modal.change_btn, LV_STATE_DISABLED);
    }
    cJSON_free(params);
}

static void show_transitions(jira_t *st, cJSON *list)
{
    lv_obj_t *box = st->modal.transitions;
    lv_obj_clean(box);
    memset(st->modal.ids, 0, sizeof(st->modal.ids));
    ds_scr_label(box, &ds_font_16, DS_C_MUTED, "Wybierz nowy status");
    uint32_t n = 0;
    cJSON *t = NULL;
    cJSON_ArrayForEach(t, list)
    {
        const char *id = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(t, "id"));
        const char *name = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(t, "name"));
        const char *to = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(t, "to_status"));
        if (n >= MAX_TRANSITIONS || id == NULL || name == NULL) {
            continue;
        }
        bool id_ok = strlen(id) < TRANSITION_ID_CAP;
        if (id_ok) {
            ds_text_copy(st->modal.ids[n], TRANSITION_ID_CAP, id);
        }
        lv_obj_t *row = ds_scr_action_row(box, id_ok, on_transition_clicked, n);
        lv_obj_set_user_data(row, st);
        lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
        lv_obj_set_flex_align(row, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
        lv_obj_set_style_pad_column(row, 10, 0);
        lv_obj_set_style_pad_ver(row, 10, 0);
        lv_obj_set_style_bg_color(row, lv_color_hex(DS_C_BG), 0);
        lv_obj_set_style_bg_opa(row, LV_OPA_COVER, 0);
        lv_obj_set_style_bg_color(row, lv_color_hex(DS_C_PRESSED), LV_STATE_PRESSED);
        lv_obj_t *l = ds_scr_label(row, &ds_font_20, DS_C_TEXT, name);
        lv_obj_set_flex_grow(l, 1);
        ds_scr_one_line(l);
        if (to != NULL && to[0] != '\0') {
            char buf[DS_STR_NAME + 8];
            snprintf(buf, sizeof(buf), "→ %s", to);
            char text[DS_STR_NAME];
            ds_text_copy(text, sizeof(text), buf);
            ds_scr_label(row, &ds_font_16, DS_C_MUTED, text);
        }
        n++;
    }
    if (n == 0) {
        ds_scr_label(box, &ds_font_20, DS_C_MUTED, "Brak dostępnych przejść");
    }
}

static void on_transitions_done(lv_obj_t *owner, const ds_action_result_t *res)
{
    jira_t *st = state_of(owner);
    if (!ds_scr_check_result(res) || st->modal.transitions == NULL) {
        return;
    }
    cJSON *root = res->result_json != NULL ? cJSON_Parse(res->result_json) : NULL;
    show_transitions(st, cJSON_GetObjectItemCaseSensitive(root, "transitions"));
    cJSON_Delete(root);
}

static void on_change_clicked(lv_event_t *e)
{
    jira_t *st = lv_event_get_user_data(e);
    char *params = ds_scr_params1("key", st->modal.key);
    ds_scr_action(st->modal.change_btn, DS_SCR_BUSY_BUTTON, "jira.transitions", params,
                  on_transitions_done);
    cJSON_free(params);
}

static void open_issue(jira_t *st, const ds_jira_issue_t *is)
{
    if (strlen(is->key) >= KEY_CAP) {
        return;
    }
    lv_obj_t *content = ds_modal_open(is->key);
    if (content == NULL) {
        return;
    }
    /* The window opened before closed the previous one (its owner was detached by on_close). */
    memset(&st->modal, 0, sizeof(st->modal));
    ds_modal_set_on_close(on_modal_close, st);
    st->modal.open = true;
    ds_text_copy(st->modal.key, sizeof(st->modal.key), is->key);

    lv_obj_t *summary = ds_scr_label(content, &ds_font_20, DS_C_TEXT, is->summary);
    lv_obj_set_width(summary, LV_PCT(100));
    lv_label_set_long_mode(summary, LV_LABEL_LONG_MODE_WRAP);

    lv_obj_t *meta = ds_scr_box(content);
    lv_obj_set_width(meta, LV_PCT(100));
    lv_obj_set_flex_flow(meta, LV_FLEX_FLOW_ROW_WRAP);
    lv_obj_set_style_pad_column(meta, 6, 0);
    lv_obj_set_style_pad_row(meta, 6, 0);
    if (is->status[0] != '\0') {
        ds_scr_pill(meta, is->status, DS_C_JIRA, DS_C_WHITE);
    }
    const char *extra[] = {is->type, is->priority, is->project};
    for (size_t i = 0; i < sizeof(extra) / sizeof(extra[0]); i++) {
        if (extra[i][0] != '\0') {
            ds_scr_pill(meta, extra[i], DS_C_CHIP, DS_C_MUTED);
        }
    }

    lv_obj_t *buttons = ds_scr_box(content);
    lv_obj_set_width(buttons, LV_PCT(100));
    lv_obj_set_flex_flow(buttons, LV_FLEX_FLOW_ROW);
    lv_obj_set_style_pad_column(buttons, 12, 0);
    lv_obj_set_style_pad_ver(buttons, 6, 0);
    lv_obj_set_overflow_visible(buttons, true);
    st->modal.open_btn = ds_action_button_create(buttons, DS_ICON_OPEN, "Otwórz");
    lv_obj_add_event_cb(st->modal.open_btn, on_open_clicked, LV_EVENT_CLICKED, st);
    st->modal.change_btn = ds_action_button_create(buttons, DS_ICON_SYNC, "Zmień status");
    lv_obj_add_event_cb(st->modal.change_btn, on_change_clicked, LV_EVENT_CLICKED, st);
    lv_obj_set_user_data(st->modal.change_btn, st);

    lv_obj_t *tr = ds_scr_box(content);
    lv_obj_set_size(tr, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(tr, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(tr, 6, 0);
    st->modal.transitions = tr;
}

/* --- Tickets ------------------------------------------------------------------------ */

static void on_issue_clicked(lv_event_t *e)
{
    lv_obj_t *row = lv_event_get_current_target(e);
    uint32_t i = (uint32_t)(uintptr_t)lv_event_get_user_data(e);
    jira_t *st = state_of(lv_obj_get_parent(row));
    const ds_model_t *m = ds_ui_model();
    const ds_jira_t *jira =
        m != NULL && st != NULL && st->col.topic != NULL ? ds_model_jira(m, st->col.topic) : NULL;
    if (jira == NULL || i >= jira->n_issues || jira->issues[i].key[0] == '\0') {
        return;
    }
    open_issue(st, &jira->issues[i]);
}

static void add_issue_row(lv_obj_t *list, const ds_jira_issue_t *is, uint32_t i)
{
    lv_obj_t *row = ds_scr_action_row(list, is->key[0] != '\0', on_issue_clicked, i);
    ds_scr_label(row, &ds_font_16, DS_C_JIRA, is->key);
    w_label_2lines(row, is->summary);
}

static bool status_listed(char (*seen)[DS_STR_NAME], uint32_t n, const char *status)
{
    for (uint32_t i = 0; i < n; i++) {
        if (strcmp(seen[i], status) == 0) {
            return true;
        }
    }
    return false;
}

static void fill(jira_t *st, const ds_jira_t *jira)
{
    lv_obj_t *list = st->col.list;
    /* Work buffers (about 4 KB) off the stack. */
    char(*statuses)[DS_STR_NAME] = malloc(sizeof(char[2 * DS_MAX_ITEMS][DS_STR_NAME]));
    if (statuses == NULL) {
        return;
    }
    int32_t counts[2 * DS_MAX_ITEMS];
    int32_t scroll_y = ds_scr_list_begin(list);
    /* Group order: as in counts, then statuses outside counts in ticket order. */
    uint32_t n = 0;
    for (uint8_t i = 0; i < jira->n_counts; i++) {
        ds_text_copy(statuses[n], DS_STR_NAME, jira->counts[i].status);
        counts[n++] = jira->counts[i].n;
    }
    for (uint8_t i = 0; i < jira->n_issues; i++) {
        if (!status_listed(statuses, n, jira->issues[i].status)) {
            ds_text_copy(statuses[n], DS_STR_NAME, jira->issues[i].status);
            counts[n++] = -1;
        }
    }
    for (uint32_t g = 0; g < n; g++) {
        bool any = false;
        for (uint8_t i = 0; i < jira->n_issues; i++) {
            if (strcmp(jira->issues[i].status, statuses[g]) == 0) {
                if (!any) {
                    w_group_header(list, statuses[g][0] != '\0' ? statuses[g] : "Bez statusu",
                                   counts[g]);
                    any = true;
                }
                add_issue_row(list, &jira->issues[i], i);
            }
        }
    }
    free(statuses);
    if (jira->n_issues == 0) {
        ds_scr_empty(list, DS_ICON_DONE, "Brak ticketów");
    }
    ds_scr_list_end(list, scroll_y);
}

static bool issue_listed(const ds_model_t *m, const char *topic, const char *key)
{
    const ds_jira_t *jira = topic != NULL ? ds_model_jira(m, topic) : NULL;
    if (jira == NULL || !w_view_has_data(w_view_of(m, topic))) {
        return false;
    }
    for (uint8_t i = 0; i < jira->n_issues; i++) {
        if (strcmp(jira->issues[i].key, key) == 0) {
            return true;
        }
    }
    return false;
}

/* --- Widget ------------------------------------------------------------------------- */

static void *create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    jira_t *st = calloc(1, sizeof(*st));
    if (st == NULL) {
        return NULL;
    }
    w_col_create(&st->col, parent, ds_layout_widget_topic(l, cfg, 0), "Jira", DS_ICON_JIRA,
                 DS_C_JIRA, st);
    return st;
}

static void update(void *state, const ds_model_t *m, ds_slot_mask_t changed)
{
    jira_t *st = state;
    if (st == NULL || m == NULL || !w_col_touched(&st->col, m, changed)) {
        return;
    }
    const ds_jira_t *jira = st->col.topic != NULL ? ds_model_jira(m, st->col.topic) : NULL;
    int32_t count = st->col.topic != NULL ? ds_model_count(m, st->col.topic) : 0;
    ds_topic_view_t view = w_col_show(&st->col, m, count);
    if (w_view_has_data(view) && jira != NULL) {
        fill(st, jira);
    }
    /* The ticket from the window left the data (lock, error, not in issues): the window is stale. */
    if (st->modal.open && !issue_listed(m, st->col.topic, st->modal.key)) {
        ds_modal_close();
    }
}

static void destroy(void *state)
{
    jira_t *st = state;
    if (st == NULL) {
        return;
    }
    /* The window may be ours: detach its handlers while the state lives. */
    if (st->modal.open) {
        ds_modal_close();
    }
    free(st);
}

static const ds_widget_type_t k_type = {"jira", 2, 3, create, update, destroy, NULL};

const ds_widget_type_t *ds_w_jira_type(void)
{
    return &k_type;
}
