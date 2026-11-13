/*
 * Work screen: three columns Jira (tickets by status), Bitbucket (PRs for
 * review) and Google Tasks.
 *
 * Columns are created once, rows on a topic change. A ticket opens a window
 * with "Otwórz" (Open) and "Zmień status" (Change status) (a list of transitions from jira.transitions). Task:
 * tasks.complete attached to the task list (survives its refresh), after
 * success "Cofnij" (Undo) with tasks.uncomplete. A long press on a column (header
 * or empty space) refreshes the topic.
 */
#include "scr_work.h"

#include <stdio.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "cJSON.h"
#include "model/ds_text.h"
#include "ui/ds_modal.h"
#include "ui/ds_theme.h"
#include "ui/ds_toast.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"

/* Maximum transitions shown in the ticket window. */
#define MAX_TRANSITIONS 16
/* Transition id: digits (daemon: up to 10). */
#define TRANSITION_ID_CAP 16
/* Ticket key (daemon: up to 32 characters). */
#define KEY_CAP 40

typedef struct {
    ds_scr_panel_t panel;
    ds_scr_header_t head;
    lv_obj_t *list;
} column_t;

/* Screen state (part of the ds_ui singleton: objects on the Work tile). */
static struct {
    lv_obj_t *tile;
    column_t jira;
    column_t bitbucket;
    column_t tasks;
    /* Task being checked off (action attached to tasks.list). */
    char completing_id[DS_STR_TASK_ID];
    /* Checked off, to disappear from the list (or be undone). */
    char done_id[DS_STR_TASK_ID];
    /* Task for "Cofnij" (the last tile with "Cofnij"). */
    char undo_id[DS_STR_TASK_ID];
    /* Ticket window: valid until closed (on_modal_close zeroes it). */
    struct {
        bool open;
        char key[KEY_CAP];
        lv_obj_t *open_btn;
        lv_obj_t *change_btn;
        lv_obj_t *transitions;
        char ids[MAX_TRANSITIONS][TRANSITION_ID_CAP];
    } modal;
} s_work;

/* --- Helpers ----------------------------------------------------------------------- */

static bool has_data(ds_topic_view_t v)
{
    return v == DS_VIEW_DATA || v == DS_VIEW_STALE;
}

/* Text up to two lines with an ellipsis. */
static lv_obj_t *label_2lines(lv_obj_t *parent, const char *text)
{
    lv_obj_t *l = ds_scr_label(parent, &ds_font_16, DS_C_TEXT, text);
    lv_obj_set_width(l, LV_PCT(100));
    lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_DOTS);
    lv_obj_set_style_max_height(l, 2 * lv_font_get_line_height(&ds_font_16), 0);
    return l;
}

/* Group header: name and counter. */
static void group_header(lv_obj_t *list, const char *name, int32_t count)
{
    lv_obj_t *h = ds_scr_box(list);
    lv_obj_set_width(h, LV_PCT(100));
    lv_obj_set_flex_flow(h, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(h, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(h, 6, 0);
    lv_obj_set_style_pad_top(h, 6, 0);
    lv_obj_set_style_pad_left(h, 8, 0);
    lv_obj_t *l = ds_scr_label(h, &ds_font_16, DS_C_MUTED, name);
    ds_scr_one_line(l);
    lv_obj_set_style_max_width(l, 180, 0);
    if (count >= 0) {
        char n[16];
        snprintf(n, sizeof(n), "%d", (int)count);
        ds_scr_pill(h, n, DS_C_CHIP, DS_C_MUTED);
    }
}

/* --- Ticket window ----------------------------------------------------------------- */

static void on_modal_close(void *user)
{
    (void)user;
    /* Action results from the window will not reach the content being removed. */
    ds_scr_action_cancel(s_work.modal.open_btn);
    ds_scr_action_cancel(s_work.modal.change_btn);
    if (s_work.modal.transitions != NULL) {
        uint32_t n = lv_obj_get_child_count(s_work.modal.transitions);
        for (uint32_t i = 0; i < n; i++) {
            ds_scr_action_cancel(lv_obj_get_child(s_work.modal.transitions, (int32_t)i));
        }
    }
    memset(&s_work.modal, 0, sizeof(s_work.modal));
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
    (void)e;
    char *params = ds_scr_params1("key", s_work.modal.key);
    ds_scr_action(s_work.modal.open_btn, DS_SCR_BUSY_BUTTON, "jira.open", params, on_close_done);
    cJSON_free(params);
}

static void on_transition_done(lv_obj_t *owner, const ds_action_result_t *res)
{
    if (s_work.modal.change_btn != NULL && !ds_scr_action_pending(s_work.modal.change_btn)) {
        lv_obj_remove_state(s_work.modal.change_btn, LV_STATE_DISABLED);
    }
    if (!ds_scr_check_result(res)) {
        return;
    }
    /* New status from the result, and without it the transition name from the row. */
    char buf[KEY_CAP + DS_STR_NAME + 8];
    cJSON *root = res->result_json != NULL ? cJSON_Parse(res->result_json) : NULL;
    const char *status = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "status"));
    (void)owner;
    if (status != NULL && status[0] != '\0') {
        snprintf(buf, sizeof(buf), "%s → %s", s_work.modal.key, status);
    } else {
        snprintf(buf, sizeof(buf), "%s: zmieniono status", s_work.modal.key);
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
    uint32_t i = (uint32_t)(uintptr_t)lv_event_get_user_data(e);
    if (i >= MAX_TRANSITIONS || s_work.modal.ids[i][0] == '\0') {
        return;
    }
    char *params = ds_scr_params2("key", s_work.modal.key, "transition_id", s_work.modal.ids[i]);
    /* During a transition the transition list must not be rebuilt. */
    if (ds_scr_action(row, DS_SCR_BUSY_DISABLE, "jira.transition", params, on_transition_done) &&
        ds_scr_action_pending(row) && s_work.modal.change_btn != NULL) {
        lv_obj_add_state(s_work.modal.change_btn, LV_STATE_DISABLED);
    }
    cJSON_free(params);
}

static void show_transitions(cJSON *list)
{
    lv_obj_t *box = s_work.modal.transitions;
    lv_obj_clean(box);
    memset(s_work.modal.ids, 0, sizeof(s_work.modal.ids));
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
            ds_text_copy(s_work.modal.ids[n], TRANSITION_ID_CAP, id);
        }
        lv_obj_t *row = ds_scr_action_row(box, id_ok, on_transition_clicked, n);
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
    (void)owner;
    if (!ds_scr_check_result(res) || s_work.modal.transitions == NULL) {
        return;
    }
    cJSON *root = res->result_json != NULL ? cJSON_Parse(res->result_json) : NULL;
    show_transitions(cJSON_GetObjectItemCaseSensitive(root, "transitions"));
    cJSON_Delete(root);
}

static void on_change_clicked(lv_event_t *e)
{
    (void)e;
    char *params = ds_scr_params1("key", s_work.modal.key);
    ds_scr_action(s_work.modal.change_btn, DS_SCR_BUSY_BUTTON, "jira.transitions", params,
                  on_transitions_done);
    cJSON_free(params);
}

static void open_issue(const ds_jira_issue_t *is)
{
    if (strlen(is->key) >= KEY_CAP) {
        return;
    }
    lv_obj_t *content = ds_modal_open(is->key);
    if (content == NULL) {
        return;
    }
    ds_modal_set_on_close(on_modal_close, NULL);
    memset(&s_work.modal, 0, sizeof(s_work.modal));
    s_work.modal.open = true;
    ds_text_copy(s_work.modal.key, sizeof(s_work.modal.key), is->key);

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
    s_work.modal.open_btn = ds_action_button_create(buttons, DS_ICON_OPEN, "Otwórz");
    lv_obj_add_event_cb(s_work.modal.open_btn, on_open_clicked, LV_EVENT_CLICKED, NULL);
    s_work.modal.change_btn = ds_action_button_create(buttons, DS_ICON_SYNC, "Zmień status");
    lv_obj_add_event_cb(s_work.modal.change_btn, on_change_clicked, LV_EVENT_CLICKED, NULL);

    lv_obj_t *tr = ds_scr_box(content);
    lv_obj_set_size(tr, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(tr, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(tr, 6, 0);
    s_work.modal.transitions = tr;
}

/* --- Jira --------------------------------------------------------------------------- */

static void on_issue_clicked(lv_event_t *e)
{
    uint32_t i = (uint32_t)(uintptr_t)lv_event_get_user_data(e);
    const ds_model_t *m = ds_ui_model();
    const ds_jira_t *jira = m != NULL ? ds_model_jira(m, "jira") : NULL;
    if (jira == NULL || i >= jira->n_issues || jira->issues[i].key[0] == '\0') {
        return;
    }
    open_issue(&jira->issues[i]);
}

static void add_issue_row(lv_obj_t *list, const ds_jira_issue_t *is, uint32_t i)
{
    lv_obj_t *row = ds_scr_action_row(list, is->key[0] != '\0', on_issue_clicked, i);
    ds_scr_label(row, &ds_font_16, DS_C_JIRA, is->key);
    label_2lines(row, is->summary);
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

static void fill_jira(const ds_model_t *m)
{
    lv_obj_t *list = s_work.jira.list;
    const ds_jira_t *jira = ds_model_jira(m, "jira");
    if (jira == NULL) {
        return;
    }
    int32_t scroll_y = ds_scr_list_begin(list);
    /* Group order: as in counts, then statuses outside counts in ticket order. */
    /* Work buffer (about 4 KB) off the stack. */
    static char statuses[2 * DS_MAX_ITEMS][DS_STR_NAME];
    int32_t counts[2 * DS_MAX_ITEMS];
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
                    group_header(list, statuses[g][0] != '\0' ? statuses[g] : "Bez statusu",
                                 counts[g]);
                    any = true;
                }
                add_issue_row(list, &jira->issues[i], i);
            }
        }
    }
    if (jira->n_issues == 0) {
        ds_scr_empty(list, DS_ICON_DONE, "Brak ticketów");
    }
    ds_scr_list_end(list, scroll_y);
}

/* --- Bitbucket ---------------------------------------------------------------------- */

static void on_pr_clicked(lv_event_t *e)
{
    lv_obj_t *row = lv_event_get_current_target(e);
    uint32_t i = (uint32_t)(uintptr_t)lv_event_get_user_data(e);
    const ds_model_t *m = ds_ui_model();
    const ds_bitbucket_t *bb = m != NULL ? ds_model_bitbucket(m, "bitbucket") : NULL;
    if (bb == NULL || i >= bb->n_reviews || bb->reviews[i].id[0] == '\0') {
        return;
    }
    char *params = ds_scr_params1("id", bb->reviews[i].id);
    ds_scr_action(row, DS_SCR_BUSY_DISABLE, "bitbucket.open", params, NULL);
    cJSON_free(params);
}

static void add_pr_row(lv_obj_t *list, const ds_bitbucket_review_t *pr, uint32_t i)
{
    lv_obj_t *row = ds_scr_action_row(list, pr->id[0] != '\0', on_pr_clicked, i);
    lv_obj_t *top = ds_scr_box(row);
    lv_obj_set_width(top, LV_PCT(100));
    lv_obj_set_flex_flow(top, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(top, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(top, 6, 0);
    char ref[DS_STR_NAME + 16];
    snprintf(ref, sizeof(ref), "%s#%d", pr->repo, (int)pr->number);
    char text[DS_STR_NAME];
    ds_text_copy(text, sizeof(text), pr->repo[0] != '\0' ? ref : pr->id);
    lv_obj_t *l = ds_scr_label(top, &ds_font_16, DS_C_BITBUCKET, text);
    lv_obj_set_flex_grow(l, 1);
    ds_scr_one_line(l);
    if (strcmp(pr->my_state, "approved") == 0) {
        ds_scr_pill(top, "zatwierdzony", DS_C_OK_BG, DS_C_OK_TEXT);
    } else if (strcmp(pr->my_state, "changes_requested") == 0) {
        ds_scr_pill(top, "zmiany", DS_C_DANGER_BG, DS_C_DANGER_TEXT);
    } else if (pr->draft) {
        ds_scr_pill(top, "szkic", DS_C_CHIP, DS_C_MUTED);
    }
    label_2lines(row, pr->title);
    if (pr->author[0] != '\0') {
        ds_scr_label_dots(row, &ds_font_16, DS_C_MUTED, pr->author);
    }
}

static void fill_bitbucket(const ds_model_t *m)
{
    lv_obj_t *list = s_work.bitbucket.list;
    const ds_bitbucket_t *bb = ds_model_bitbucket(m, "bitbucket");
    if (bb == NULL) {
        return;
    }
    int32_t scroll_y = ds_scr_list_begin(list);
    for (uint8_t i = 0; i < bb->n_reviews; i++) {
        add_pr_row(list, &bb->reviews[i], i);
    }
    if (bb->n_reviews == 0) {
        ds_scr_empty(list, DS_ICON_DONE, "Brak PR-ów do przeglądu");
    }
    ds_scr_list_end(list, scroll_y);
}

/* --- Tasks -------------------------------------------------------------------------- */

static void fill_tasks(const ds_model_t *m);

static void on_uncomplete_done(lv_obj_t *owner, const ds_action_result_t *res)
{
    (void)owner;
    ds_scr_check_result(res);
}

static void on_undo(void *user)
{
    (void)user;
    if (s_work.tile == NULL || s_work.undo_id[0] == '\0') {
        return;
    }
    /* A checked-off task returns to the list immediately (the daemon will refresh the topic). */
    if (strcmp(s_work.done_id, s_work.undo_id) == 0) {
        s_work.done_id[0] = '\0';
    }
    char *params = ds_scr_params1("id", s_work.undo_id);
    ds_scr_action(s_work.tasks.head.box, DS_SCR_BUSY_NONE, "tasks.uncomplete", params,
                  on_uncomplete_done);
    cJSON_free(params);
    s_work.undo_id[0] = '\0';
    const ds_model_t *m = ds_ui_model();
    if (m != NULL && has_data(ds_ui_topic_view(m, DS_T_TASKS))) {
        fill_tasks(m);
    }
}

static void on_complete_done(lv_obj_t *owner, const ds_action_result_t *res)
{
    (void)owner;
    bool ok = ds_scr_check_result(res);
    if (ok) {
        ds_text_copy(s_work.done_id, sizeof(s_work.done_id), s_work.completing_id);
        ds_text_copy(s_work.undo_id, sizeof(s_work.undo_id), s_work.completing_id);
    }
    s_work.completing_id[0] = '\0';
    const ds_model_t *m = ds_ui_model();
    if (m != NULL && has_data(ds_ui_topic_view(m, DS_T_TASKS))) {
        fill_tasks(m);
    }
    if (ok) {
        ds_toast_undo("Odhaczono", on_undo, NULL);
    }
}

static void on_task_clicked(lv_event_t *e)
{
    uint32_t i = (uint32_t)(uintptr_t)lv_event_get_user_data(e);
    const ds_model_t *m = ds_ui_model();
    lv_obj_t *owner = s_work.tasks.list;
    const ds_tasks_t *tasks = m != NULL ? ds_model_tasks(m, "tasks") : NULL;
    if (tasks == NULL || i >= tasks->n_tasks || tasks->tasks[i].id[0] == '\0' ||
        ds_scr_action_pending(owner)) {
        return;
    }
    const char *id = tasks->tasks[i].id;
    ds_text_copy(s_work.completing_id, sizeof(s_work.completing_id), id);
    char *params = ds_scr_params1("id", id);
    /* A row in progress: rebuilding the list shows the state (completing_id). */
    lv_obj_t *row = lv_event_get_current_target(e);
    lv_obj_add_state(row, LV_STATE_DISABLED);
    if (!ds_scr_action(owner, DS_SCR_BUSY_NONE, "tasks.complete", params, on_complete_done)) {
        s_work.completing_id[0] = '\0';
        lv_obj_remove_state(row, LV_STATE_DISABLED);
    }
    cJSON_free(params);
}

static void add_task_row(lv_obj_t *list, const ds_model_t *m, const ds_task_t *t, uint32_t i)
{
    bool done = s_work.done_id[0] != '\0' && strcmp(t->id, s_work.done_id) == 0;
    bool busy = s_work.completing_id[0] != '\0' && strcmp(t->id, s_work.completing_id) == 0;
    lv_obj_t *row = ds_scr_action_row(list, t->id[0] != '\0' && !done, on_task_clicked, i);
    if (busy) {
        lv_obj_add_state(row, LV_STATE_DISABLED);
    }
    lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
    lv_obj_set_style_pad_column(row, 8, 0);
    ds_scr_label(row, &ds_icons_24, DS_C_TASKS, done ? DS_ICON_CHECK : DS_ICON_UNCHECKED);
    lv_obj_t *col = ds_scr_box(row);
    lv_obj_set_flex_grow(col, 1);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(col, 1, 0);
    lv_obj_set_style_pad_top(col, 2, 0);
    lv_obj_t *title = label_2lines(col, t->title);
    if (done) {
        lv_obj_set_style_text_decor(title, LV_TEXT_DECOR_STRIKETHROUGH, 0);
        lv_obj_set_style_text_color(title, lv_color_hex(DS_C_MUTED), 0);
    }
    char due[48];
    uint32_t color = DS_C_MUTED;
    ds_scr_due_text(m, t->due, due, sizeof(due), &color);
    if (due[0] != '\0') {
        ds_scr_label(col, &ds_font_16, color, due);
    }
}

static void fill_tasks(const ds_model_t *m)
{
    lv_obj_t *list = s_work.tasks.list;
    const ds_tasks_t *tasks = ds_model_tasks(m, "tasks");
    if (tasks == NULL) {
        return;
    }
    int32_t scroll_y = ds_scr_list_begin(list);
    /* The checked-off task disappeared from the list: end of the marking. */
    bool done_listed = false;
    for (uint8_t i = 0; i < tasks->n_tasks; i++) {
        if (strcmp(tasks->tasks[i].id, s_work.done_id) == 0) {
            done_listed = true;
        }
    }
    if (!done_listed) {
        s_work.done_id[0] = '\0';
    }
    /* Groups by task list, in order of first appearance. */
    bool used[DS_MAX_ITEMS] = {false};
    for (uint8_t i = 0; i < tasks->n_tasks; i++) {
        if (used[i]) {
            continue;
        }
        const char *lt = tasks->tasks[i].list_title;
        group_header(list, lt[0] != '\0' ? lt : "Zadania", -1);
        for (uint8_t j = i; j < tasks->n_tasks; j++) {
            if (!used[j] && strcmp(tasks->tasks[j].list_title, lt) == 0) {
                used[j] = true;
                add_task_row(list, m, &tasks->tasks[j], j);
            }
        }
    }
    if (tasks->n_tasks == 0) {
        ds_scr_empty(list, DS_ICON_DONE, "Wszystko zrobione");
    }
    ds_scr_list_end(list, scroll_y);
}

/* --- Build and update ----------------------------------------------------------------- */

static void create_column(column_t *c, lv_obj_t *parent, ds_topic_t t, const char *title,
                          const char *icon, uint32_t color)
{
    ds_scr_panel_create(&c->panel, parent, t, title);
    lv_obj_set_flex_grow(c->panel.slot, 1);
    lv_obj_set_height(c->panel.slot, LV_PCT(100));
    lv_obj_set_style_pad_hor(c->panel.card, 8, 0);
    lv_obj_set_style_pad_bottom(c->panel.card, 6, 0);
    lv_obj_set_style_pad_row(c->panel.card, 4, 0);
    ds_scr_header_create(&c->head, c->panel.card, icon, color, title);
    lv_obj_set_style_pad_hor(c->head.box, 4, 0);
    c->list = ds_scr_list(c->panel.card);
    /* A long press on a row passes to the card: column refresh. */
    lv_obj_set_event_bubble(c->list, true);
}

static void on_row_delete(lv_event_t *e)
{
    (void)e;
    s_work.tile = NULL;
}

static void create(lv_obj_t *tile)
{
    memset(&s_work, 0, sizeof(s_work));
    s_work.tile = tile;
    lv_obj_set_scrollable(tile, false);

    lv_obj_t *row = ds_scr_box(tile);
    lv_obj_set_size(row, LV_PCT(100), LV_PCT(100));
    lv_obj_set_overflow_visible(row, true);
    lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
    lv_obj_set_style_pad_all(row, DS_SCR_PAD, 0);
    lv_obj_set_style_pad_column(row, DS_SCR_GAP, 0);
    lv_obj_add_event_cb(row, on_row_delete, LV_EVENT_DELETE, NULL);

    create_column(&s_work.jira, row, DS_T_JIRA, "Jira", DS_ICON_JIRA, DS_C_JIRA);
    create_column(&s_work.bitbucket, row, DS_T_BITBUCKET, "Bitbucket", DS_ICON_BITBUCKET,
                  DS_C_BITBUCKET);
    create_column(&s_work.tasks, row, DS_T_TASKS, "Zadania", DS_ICON_TASK, DS_C_TASKS);
}

static void update_column(column_t *c, const ds_model_t *m, int32_t count,
                          void (*fill)(const ds_model_t *))
{
    ds_topic_view_t view = ds_scr_panel_update(&c->panel, m);
    ds_scr_header_set(&c->head, view, count);
    if (has_data(view)) {
        fill(m);
    } else {
        lv_obj_clean(c->list);
    }
}

static bool issue_listed(const ds_model_t *m, const char *key)
{
    const ds_jira_t *jira = ds_model_jira(m, "jira");
    if (jira == NULL || !has_data(ds_ui_topic_view(m, DS_T_JIRA))) {
        return false;
    }
    for (uint8_t i = 0; i < jira->n_issues; i++) {
        if (strcmp(jira->issues[i].key, key) == 0) {
            return true;
        }
    }
    return false;
}

static void update(const ds_model_t *m, ds_slot_mask_t changed)
{
    if (s_work.tile == NULL || m == NULL) {
        return;
    }
    if (ds_model_changed(m, changed, "jira")) {
        update_column(&s_work.jira, m, ds_model_count(m, "jira"), fill_jira);
        /* The ticket from the window disappeared from the data (lock, error, not in issues): the window is stale. */
        if (s_work.modal.open && !issue_listed(m, s_work.modal.key)) {
            ds_modal_close();
        }
    }
    if (ds_model_changed(m, changed, "bitbucket")) {
        const ds_bitbucket_t *bb = ds_model_bitbucket(m, "bitbucket");
        update_column(&s_work.bitbucket, m, bb != NULL ? bb->n_reviews : 0, fill_bitbucket);
    }
    if (ds_model_changed(m, changed, "tasks")) {
        if (!has_data(ds_ui_topic_view(m, DS_T_TASKS))) {
            /* Without data (lock, error): end of checking off and "Cofnij" for old tasks. */
            ds_scr_action_cancel(s_work.tasks.list);
            s_work.completing_id[0] = '\0';
            s_work.done_id[0] = '\0';
            s_work.undo_id[0] = '\0';
        }
        const ds_tasks_t *tasks = ds_model_tasks(m, "tasks");
        update_column(&s_work.tasks, m, tasks != NULL ? tasks->n_tasks : 0, fill_tasks);
    }
}

static const char *const k_topics[] = {"jira", "bitbucket", "tasks", NULL};

static const ds_screen_ops_t k_ops = {
    create,
    update,
    k_topics,
};

const ds_screen_ops_t *ds_scr_work_ops(void)
{
    return &k_ops;
}
