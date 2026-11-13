/*
 * Widget "tasks" (layouts plan E6): Google Tasks grouped by task list (the former Work
 * screen's right column). Tapping a task sends tasks.complete, attached to the task list (it
 * survives the list's refresh); after success "Cofnij" sends tasks.uncomplete. A long press
 * refreshes the topic.
 *
 * A toast can outlive the widget, so the "Cofnij" callback takes no state pointer: it gets
 * the number of a record in a small table (the task id, which widget it came from) and the
 * widget is found by a handle in a table of live widgets (a destroyed one is not found).
 */
#include "ui/w_tasks.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "cJSON.h"
#include "model/ds_text.h"
#include "ui/ds_theme.h"
#include "ui/ds_toast.h"
#include "ui/w_work_util.h"

typedef struct {
    w_col_t col;
    /* Nonzero while registered in s_live (the handle of the toast's undo records). */
    uint32_t handle;
    /* Task being checked off (action attached to the list). */
    char completing_id[DS_STR_TASK_ID];
    /* Checked off, to stay struck through until it leaves the list (or is undone). */
    char done_id[DS_STR_TASK_ID];
} tasks_t;

/* --- Live widgets and undo records (what a toast callback may reach) ---------------------- */

#define MAX_LIVE 16
/* "Cofnij" shows one at a time; a displaced one is gone. */
#define MAX_UNDO 2

static struct {
    tasks_t *w[MAX_LIVE];
    uint32_t next_handle;
    struct {
        uint32_t seq; /* 0: free */
        uint32_t handle;
        char id[DS_STR_TASK_ID];
    } undo[MAX_UNDO];
    uint32_t next_seq;
    unsigned undo_pos;
} s_h;

static void live_add(tasks_t *st)
{
    for (int i = 0; i < MAX_LIVE; i++) {
        if (s_h.w[i] == NULL) {
            s_h.w[i] = st;
            st->handle = ++s_h.next_handle;
            return;
        }
    }
}

static void live_remove(tasks_t *st)
{
    for (int i = 0; i < MAX_LIVE; i++) {
        if (s_h.w[i] == st) {
            s_h.w[i] = NULL;
        }
    }
    /* Undo records of this widget stay: the daemon call needs no widget. */
    st->handle = 0;
}

static tasks_t *live_find(uint32_t handle)
{
    for (int i = 0; handle != 0 && i < MAX_LIVE; i++) {
        if (s_h.w[i] != NULL && s_h.w[i]->handle == handle) {
            return s_h.w[i];
        }
    }
    return NULL;
}

static uint32_t undo_add(const tasks_t *st, const char *id)
{
    unsigned i = s_h.undo_pos++ % MAX_UNDO;
    s_h.undo[i].seq = ++s_h.next_seq;
    s_h.undo[i].handle = st->handle;
    ds_text_copy(s_h.undo[i].id, sizeof(s_h.undo[i].id), id);
    return s_h.undo[i].seq;
}

/* Forgets the records of a widget whose tasks went away (lock, error). */
static void undo_drop(const tasks_t *st)
{
    for (int i = 0; i < MAX_UNDO; i++) {
        if (st->handle != 0 && s_h.undo[i].handle == st->handle) {
            s_h.undo[i].seq = 0;
        }
    }
}

/* --- Rows ------------------------------------------------------------------------------ */

static void fill(tasks_t *st, const ds_model_t *m, const ds_tasks_t *tasks);

static const ds_tasks_t *tasks_of(tasks_t *st, const ds_model_t *m)
{
    return m != NULL && st->col.topic != NULL ? ds_model_tasks(m, st->col.topic) : NULL;
}

/* Rebuilds the list when the topic has data. */
static void refill(tasks_t *st)
{
    const ds_model_t *m = ds_ui_model();
    const ds_tasks_t *tasks = tasks_of(st, m);
    if (tasks != NULL && w_view_has_data(w_view_of(m, st->col.topic))) {
        fill(st, m, tasks);
    }
}

static void on_uncomplete_done(void *user, const ds_action_result_t *res)
{
    (void)user;
    ds_scr_check_result(res);
}

/* Toast callback: no state pointer, only the record's number. */
static void on_undo(void *user)
{
    uint32_t seq = (uint32_t)(uintptr_t)user;
    for (int i = 0; i < MAX_UNDO; i++) {
        if (seq == 0 || s_h.undo[i].seq != seq) {
            continue;
        }
        s_h.undo[i].seq = 0;
        tasks_t *st = live_find(s_h.undo[i].handle);
        char *params = ds_scr_params1("id", s_h.undo[i].id);
        if (params != NULL) {
            ds_ui_action("tasks.uncomplete", params, on_uncomplete_done, NULL);
            cJSON_free(params);
        }
        /* A checked-off task returns to the list immediately (the daemon will refresh the topic). */
        if (st != NULL && strcmp(st->done_id, s_h.undo[i].id) == 0) {
            st->done_id[0] = '\0';
            refill(st);
        }
        return;
    }
}

static void on_complete_done(lv_obj_t *owner, const ds_action_result_t *res)
{
    tasks_t *st = lv_obj_get_user_data(owner);
    bool ok = ds_scr_check_result(res);
    uint32_t seq = 0;
    if (ok) {
        ds_text_copy(st->done_id, sizeof(st->done_id), st->completing_id);
        seq = undo_add(st, st->completing_id);
    }
    st->completing_id[0] = '\0';
    refill(st);
    if (ok) {
        ds_toast_undo("Odhaczono", on_undo, (void *)(uintptr_t)seq);
    }
}

static void on_task_clicked(lv_event_t *e)
{
    lv_obj_t *row = lv_event_get_current_target(e);
    uint32_t i = (uint32_t)(uintptr_t)lv_event_get_user_data(e);
    lv_obj_t *owner = lv_obj_get_parent(row);
    tasks_t *st = lv_obj_get_user_data(owner);
    const ds_tasks_t *tasks = st != NULL ? tasks_of(st, ds_ui_model()) : NULL;
    if (tasks == NULL || i >= tasks->n_tasks || tasks->tasks[i].id[0] == '\0' ||
        ds_scr_action_pending(owner)) {
        return;
    }
    const char *id = tasks->tasks[i].id;
    ds_text_copy(st->completing_id, sizeof(st->completing_id), id);
    char *params = ds_scr_params1("id", id);
    /* A row in progress: rebuilding the list shows the state (completing_id). */
    lv_obj_add_state(row, LV_STATE_DISABLED);
    if (!ds_scr_action(owner, DS_SCR_BUSY_NONE, "tasks.complete", params, on_complete_done)) {
        st->completing_id[0] = '\0';
        lv_obj_remove_state(row, LV_STATE_DISABLED);
    }
    cJSON_free(params);
}

static void add_task_row(tasks_t *st, const ds_model_t *m, const ds_task_t *t, uint32_t i)
{
    lv_obj_t *list = st->col.list;
    bool done = st->done_id[0] != '\0' && strcmp(t->id, st->done_id) == 0;
    bool busy = st->completing_id[0] != '\0' && strcmp(t->id, st->completing_id) == 0;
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
    lv_obj_t *title = w_label_2lines(col, t->title);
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

static void fill(tasks_t *st, const ds_model_t *m, const ds_tasks_t *tasks)
{
    lv_obj_t *list = st->col.list;
    int32_t scroll_y = ds_scr_list_begin(list);
    /* The checked-off task disappeared from the list: end of the marking. */
    bool done_listed = false;
    for (uint8_t i = 0; i < tasks->n_tasks; i++) {
        if (strcmp(tasks->tasks[i].id, st->done_id) == 0) {
            done_listed = true;
        }
    }
    if (!done_listed) {
        st->done_id[0] = '\0';
    }
    /* Groups by task list, in order of first appearance. */
    bool used[DS_MAX_ITEMS] = {false};
    for (uint8_t i = 0; i < tasks->n_tasks; i++) {
        if (used[i]) {
            continue;
        }
        const char *lt = tasks->tasks[i].list_title;
        w_group_header(list, lt[0] != '\0' ? lt : "Zadania", -1);
        for (uint8_t j = i; j < tasks->n_tasks; j++) {
            if (!used[j] && strcmp(tasks->tasks[j].list_title, lt) == 0) {
                used[j] = true;
                add_task_row(st, m, &tasks->tasks[j], j);
            }
        }
    }
    if (tasks->n_tasks == 0) {
        ds_scr_empty(list, DS_ICON_DONE, "Wszystko zrobione");
    }
    ds_scr_list_end(list, scroll_y);
}

/* --- Widget ------------------------------------------------------------------------- */

static void *create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    tasks_t *st = calloc(1, sizeof(*st));
    if (st == NULL) {
        return NULL;
    }
    w_col_create(&st->col, parent, ds_layout_widget_topic(l, cfg, 0), "Zadania", DS_ICON_TASK,
                 DS_C_TASKS, st);
    live_add(st);
    return st;
}

static void update(void *state, const ds_model_t *m, ds_slot_mask_t changed)
{
    tasks_t *st = state;
    if (st == NULL || m == NULL || !w_col_touched(&st->col, m, changed)) {
        return;
    }
    if (!w_view_has_data(w_view_of(m, st->col.topic))) {
        /* Without data (lock, error): end of checking off and "Cofnij" for old tasks. */
        ds_scr_action_cancel(st->col.list);
        st->completing_id[0] = '\0';
        st->done_id[0] = '\0';
        undo_drop(st);
    }
    const ds_tasks_t *tasks = tasks_of(st, m);
    ds_topic_view_t view = w_col_show(&st->col, m, tasks != NULL ? tasks->n_tasks : 0);
    if (w_view_has_data(view) && tasks != NULL) {
        fill(st, m, tasks);
    }
}

static void destroy(void *state)
{
    tasks_t *st = state;
    if (st == NULL) {
        return;
    }
    live_remove(st);
    free(st);
}

static const ds_widget_type_t k_type = {"tasks", 2, 3, create, update, destroy, NULL};

const ds_widget_type_t *ds_w_tasks_type(void)
{
    return &k_type;
}
