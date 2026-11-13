/* Notifications: a tile sliding in from the top, event queue, error and "Cofnij" (Undo). */
#include "ds_toast.h"

#include <stdio.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "model/ds_text.h"
#include "ui/ds_locked.h"
#include "ui/ds_theme.h"
#include "ui/ds_ui.h"
#include "ui/ds_widgets.h"

#define DS_TOAST_W 520
/* The tile stops below the bar (does not cover the counters). */
#define DS_TOAST_TOP (DS_UI_BAR_H + 8)
#define DS_TOAST_ICON 40

/* INFO looks like EVENT, but when displaced does not return to the queue (it concerned a moment). */
typedef enum {
    DS_TOAST_KIND_EVENT,
    DS_TOAST_KIND_INFO,
    DS_TOAST_KIND_ERROR,
    DS_TOAST_KIND_UNDO
} ds_toast_kind_t;

/* Notification ready to show: header (may be empty) and title. */
typedef struct {
    ds_toast_kind_t kind;
    const char *icon;
    uint32_t color;
    char header[DS_STR_NAME];
    char title[DS_STR_TEXT];
    void (*on_undo)(void *);
    void *user;
} ds_toast_entry_t;

/* Part of the ds_ui singleton. */
static struct {
    lv_obj_t *parent;
    bool enabled;
    /* Queue of pending ones (ring). */
    ds_toast_entry_t queue[DS_TOAST_QUEUE_MAX];
    size_t head;
    size_t len;
    /* Shown tile. */
    lv_obj_t *obj;
    ds_toast_entry_t cur;
    uint32_t until_ms;
    /* "Cofnij" displaced by an error or information: returns after them if its time is still running. */
    bool has_saved_undo;
    ds_toast_entry_t saved_undo;
    uint32_t saved_undo_until_ms;
} s_toast;

/* --- Sources ----------------------------------------------------------------- */

typedef struct {
    const char *topic;
    const char *name;
    const char *icon;
    uint32_t color;
} ds_source_t;

static const ds_source_t k_sources[] = {
    {"mail", "Poczta", DS_ICON_MAIL, DS_C_MAIL},
    {"chat", "Chat", DS_ICON_CHAT, DS_C_CHAT},
    {"discord", "Discord", DS_ICON_DISCORD, DS_C_DISCORD},
    {"messengers", "Komunikatory", DS_ICON_SMS, DS_C_MESSENGER},
    {"jira", "Jira", DS_ICON_JIRA, DS_C_JIRA},
    {"bitbucket", "Bitbucket", DS_ICON_BITBUCKET, DS_C_BITBUCKET},
    {"calendar", "Kalendarz", DS_ICON_EVENT, DS_C_CALENDAR},
    {"tasks", "Zadania", DS_ICON_TASK, DS_C_TASKS},
    {"claude_sessions", "Claude", DS_ICON_CLAUDE_LOGO, DS_C_CLAUDE},
    {"media", "Muzyka", DS_ICON_SPOTIFY, DS_C_SPOTIFY},
    {"macros", "Makra", DS_ICON_BOLT, DS_C_MACROS},
};

static const ds_source_t k_source_other = {"", "Nowe", DS_ICON_MORE, DS_C_ACCENT};

static const ds_source_t *source_for(const char *topic)
{
    for (size_t i = 0; i < sizeof(k_sources) / sizeof(k_sources[0]); i++) {
        if (strcmp(topic, k_sources[i].topic) == 0) {
            return &k_sources[i];
        }
    }
    return &k_source_other;
}

/* Macro label from the model, and without it the id. */
static const char *macro_name(const char *id)
{
    const ds_model_t *m = ds_ui_model();
    const ds_macros_t *macros = m != NULL ? ds_model_macros(m, "macros") : NULL;
    if (macros != NULL) {
        for (uint8_t i = 0; i < macros->n_macros; i++) {
            const ds_macro_t *mac = &macros->macros[i];
            if (strcmp(mac->id, id) == 0 && mac->label[0] != '\0') {
                return mac->label;
            }
        }
    }
    return id;
}

/* Event into a notification; false for events without a notification. */
static bool entry_from_event(const ds_event_t *ev, ds_toast_entry_t *e)
{
    char buf[DS_STR_TEXT + DS_STR_NAME];
    memset(e, 0, sizeof(*e));
    e->kind = DS_TOAST_KIND_EVENT;

    switch (ev->kind) {
    case DS_EV_NEW_ITEM: {
        const ds_source_t *src = source_for(ev->topic);
        e->icon = src->icon;
        e->color = src->color;
        if (ev->count <= 1 && ev->title[0] != '\0') {
            ds_text_copy(e->header, sizeof(e->header), src->name);
            ds_text_copy(e->title, sizeof(e->title), ev->title);
        } else {
            snprintf(buf, sizeof(buf), "%s: %d nowe", src->name, (int)(ev->count > 0 ? ev->count : 1));
            ds_text_copy(e->title, sizeof(e->title), buf);
        }
        return true;
    }
    case DS_EV_MEETING_SOON: {
        int32_t s = ev->starts_in_s > 0 ? ev->starts_in_s : 0;
        int32_t min = (s + 59) / 60;
        snprintf(buf, sizeof(buf), "Spotkanie za %d min", (int)(min > 0 ? min : 1));
        e->icon = DS_ICON_MEET;
        e->color = DS_C_CALENDAR;
        if (ev->title[0] != '\0') {
            ds_text_copy(e->header, sizeof(e->header), buf);
            ds_text_copy(e->title, sizeof(e->title), ev->title);
        } else {
            ds_text_copy(e->title, sizeof(e->title), buf);
        }
        return true;
    }
    case DS_EV_CLAUDE_FINISHED:
    case DS_EV_CLAUDE_NEEDS_INPUT:
    case DS_EV_CODEX_FINISHED:
    case DS_EV_CODEX_NEEDS_INPUT: {
        bool codex = ev->kind == DS_EV_CODEX_FINISHED || ev->kind == DS_EV_CODEX_NEEDS_INPUT;
        bool finished = ev->kind == DS_EV_CLAUDE_FINISHED || ev->kind == DS_EV_CODEX_FINISHED;
        const char *head;
        if (codex) {
            head = finished ? "Codex skończył" : "Codex czeka na odpowiedź";
        } else {
            head = finished ? "Claude skończył" : "Claude czeka na odpowiedź";
        }
        e->icon = finished ? DS_ICON_DONE : DS_ICON_HOURGLASS;
        e->color = codex ? DS_C_CODEX : DS_C_CLAUDE;
        if (ev->project[0] != '\0') {
            ds_text_copy(e->header, sizeof(e->header), head);
            ds_text_copy(e->title, sizeof(e->title), ev->project);
        } else {
            ds_text_copy(e->title, sizeof(e->title), head);
        }
        return true;
    }
    case DS_EV_MACRO_FINISHED:
        snprintf(buf, sizeof(buf), "Makro %s: %s", macro_name(ev->macro_id),
                 ev->ok ? "gotowe" : "błąd");
        ds_text_copy(e->title, sizeof(e->title), buf);
        e->icon = ev->ok ? DS_ICON_BOLT : DS_ICON_ERROR;
        e->color = ev->ok ? DS_C_MACROS : DS_C_DANGER;
        return true;
    case DS_EV_MEET_AUTOJOIN_FAILED:
        ds_text_copy(e->title, sizeof(e->title), "Nie udało się dołączyć do spotkania");
        e->icon = DS_ICON_MEET;
        e->color = DS_C_DANGER;
        return true;
    default:
        return false;
    }
}

/* --- Tile ----------------------------------------------------------------------- */

static void anim_y_cb(void *obj, int32_t v)
{
    lv_obj_set_y((lv_obj_t *)obj, v);
}

static void hide_current(void)
{
    if (s_toast.obj != NULL) {
        lv_anim_delete(s_toast.obj, anim_y_cb);
        lv_obj_delete(s_toast.obj);
        s_toast.obj = NULL;
    }
    memset(&s_toast.cur, 0, sizeof(s_toast.cur));
}

static void on_undo_clicked(lv_event_t *e)
{
    (void)e;
    void (*cb)(void *) = s_toast.cur.on_undo;
    void *user = s_toast.cur.user;
    /* First the tile disappears (cb may show a new one), then the undo. */
    lv_obj_t *obj = s_toast.obj;
    s_toast.obj = NULL;
    memset(&s_toast.cur, 0, sizeof(s_toast.cur));
    if (obj != NULL) {
        /* Removal after the button event is handled; invisible until then. */
        lv_anim_delete(obj, anim_y_cb);
        lv_obj_set_hidden(obj, true);
        lv_obj_delete_async(obj);
    }
    if (cb != NULL) {
        cb(user);
    }
}

static lv_obj_t *icon_create(lv_obj_t *parent, const ds_toast_entry_t *e)
{
    if (e->kind != DS_TOAST_KIND_ERROR) {
        return ds_source_icon_create(parent, e->icon, e->color, DS_TOAST_ICON);
    }
    /* On a red background: a translucent white circle with a white glyph. */
    lv_obj_t *box = lv_obj_create(parent);
    lv_obj_remove_style_all(box);
    lv_obj_set_size(box, DS_TOAST_ICON, DS_TOAST_ICON);
    lv_obj_set_style_radius(box, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(box, lv_color_white(), 0);
    lv_obj_set_style_bg_opa(box, LV_OPA_20, 0);
    lv_obj_set_scrollable(box, false);
    lv_obj_set_clickable(box, false);
    lv_obj_t *g = lv_label_create(box);
    lv_obj_set_style_text_font(g, &ds_icons_24, 0);
    lv_obj_set_style_text_color(g, lv_color_white(), 0);
    lv_label_set_text(g, e->icon);
    lv_obj_center(g);
    return box;
}

/* Shows e until until_ms (slides in from the top). */
static void show(const ds_toast_entry_t *e, uint32_t until_ms)
{
    hide_current();
    s_toast.cur = *e;
    bool error = e->kind == DS_TOAST_KIND_ERROR;

    lv_obj_t *t = ds_card_create(s_toast.parent);
    s_toast.obj = t;
    lv_obj_set_width(t, DS_TOAST_W);
    lv_obj_set_style_min_height(t, 68, 0);
    lv_obj_set_style_pad_all(t, 12, 0);
    lv_obj_set_style_pad_column(t, 12, 0);
    lv_obj_set_style_shadow_width(t, 28, 0);
    lv_obj_set_style_shadow_offset_y(t, 6, 0);
    lv_obj_set_style_shadow_opa(t, (lv_opa_t)(255 * 22 / 100), 0);
    lv_obj_set_style_border_width(t, 1, 0);
    lv_obj_set_style_border_color(t, lv_color_hex(0xece3d8), 0);
    if (error) {
        lv_obj_set_style_bg_color(t, lv_color_hex(DS_C_DANGER), 0);
        lv_obj_set_style_border_width(t, 0, 0);
        lv_obj_set_style_shadow_color(t, lv_color_hex(DS_C_DANGER), 0);
        lv_obj_set_style_shadow_opa(t, LV_OPA_40, 0);
    }
    lv_obj_set_flex_flow(t, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(t, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_clickable(t, true);

    icon_create(t, e);

    lv_obj_t *col = lv_obj_create(t);
    lv_obj_remove_style_all(col);
    lv_obj_set_height(col, LV_SIZE_CONTENT);
    lv_obj_set_flex_grow(col, 1);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(col, 2, 0);
    lv_obj_set_scrollable(col, false);
    lv_obj_set_clickable(col, false);

    if (e->header[0] != '\0') {
        lv_obj_t *h = lv_label_create(col);
        lv_obj_add_style(h, &ds_style_muted, 0);
        lv_obj_set_width(h, LV_PCT(100));
        lv_label_set_long_mode(h, LV_LABEL_LONG_MODE_DOTS);
        lv_label_set_text(h, e->header);
    }
    lv_obj_t *title = lv_label_create(col);
    lv_obj_set_style_text_font(title, &ds_font_20, 0);
    lv_obj_set_style_text_color(title, error ? lv_color_white() : lv_color_hex(DS_C_TEXT), 0);
    lv_obj_set_width(title, LV_PCT(100));
    /* Error message up to two lines, the rest on one with an ellipsis. */
    if (error) {
        lv_label_set_long_mode(title, LV_LABEL_LONG_MODE_WRAP);
        lv_obj_set_style_max_height(title, 2 * lv_font_get_line_height(&ds_font_20), 0);
    } else {
        lv_label_set_long_mode(title, LV_LABEL_LONG_MODE_DOTS);
    }
    lv_label_set_text(title, e->title);

    if (e->kind == DS_TOAST_KIND_UNDO) {
        lv_obj_t *btn = ds_action_button_create(t, DS_ICON_UNDO, "Cofnij");
        lv_obj_set_height(btn, 44);
        lv_obj_add_event_cb(btn, on_undo_clicked, LV_EVENT_CLICKED, NULL);
    }
    s_toast.until_ms = until_ms;
    /* The lock layer always above the tile. */
    ds_locked_raise();

    /* Slide in from the top. */
    lv_obj_update_layout(t);
    int32_t h = lv_obj_get_height(t);
    lv_obj_align(t, LV_ALIGN_TOP_MID, 0, -h - 20);
    lv_anim_t a;
    lv_anim_init(&a);
    lv_anim_set_var(&a, t);
    lv_anim_set_exec_cb(&a, anim_y_cb);
    lv_anim_set_values(&a, -h - 20, DS_TOAST_TOP);
    lv_anim_set_duration(&a, DS_TOAST_SLIDE_MS);
    lv_anim_set_path_cb(&a, lv_anim_path_ease_out);
    lv_anim_start(&a);
}

/* --- Queue ---------------------------------------------------------------------- */

static void push_back(const ds_toast_entry_t *e)
{
    if (s_toast.len == DS_TOAST_QUEUE_MAX) {
        /* Overflow: the oldest pending one is dropped. */
        s_toast.head = (s_toast.head + 1) % DS_TOAST_QUEUE_MAX;
        s_toast.len--;
    }
    s_toast.queue[(s_toast.head + s_toast.len) % DS_TOAST_QUEUE_MAX] = *e;
    s_toast.len++;
}

static void push_front(const ds_toast_entry_t *e)
{
    if (s_toast.len == DS_TOAST_QUEUE_MAX) {
        return; /* the displaced one is older than all pending ones: it is dropped */
    }
    s_toast.head = (s_toast.head + DS_TOAST_QUEUE_MAX - 1) % DS_TOAST_QUEUE_MAX;
    s_toast.queue[s_toast.head] = *e;
    s_toast.len++;
}

static void show_next(void)
{
    if (s_toast.obj != NULL || s_toast.len == 0) {
        return;
    }
    ds_toast_entry_t e = s_toast.queue[s_toast.head];
    s_toast.head = (s_toast.head + 1) % DS_TOAST_QUEUE_MAX;
    s_toast.len--;
    show(&e, lv_tick_get() + DS_TOAST_EVENT_MS);
}

/*
 * Error, information and "Cofnij" immediately. A displaced event notification
 * returns to the front of the queue; a "Cofnij" displaced by an error or information
 * returns after them (until its time runs out), and a new "Cofnij" replaces
 * the previous one.
 */
static void show_now(const ds_toast_entry_t *e, uint32_t duration_ms)
{
    if (e->kind == DS_TOAST_KIND_UNDO) {
        s_toast.has_saved_undo = false;
    }
    if (s_toast.obj != NULL) {
        if (s_toast.cur.kind == DS_TOAST_KIND_EVENT) {
            push_front(&s_toast.cur);
        } else if (s_toast.cur.kind == DS_TOAST_KIND_UNDO &&
                   (e->kind == DS_TOAST_KIND_ERROR || e->kind == DS_TOAST_KIND_INFO)) {
            s_toast.saved_undo = s_toast.cur;
            s_toast.saved_undo_until_ms = s_toast.until_ms;
            s_toast.has_saved_undo = true;
        }
    }
    show(e, lv_tick_get() + duration_ms);
}

/* --- API ------------------------------------------------------------------------- */

void ds_toast_init(lv_obj_t *parent)
{
    memset(&s_toast, 0, sizeof(s_toast));
    s_toast.parent = parent;
}

void ds_toast_set_enabled(bool enabled)
{
    if (!ds_ui_alive()) {
        return;
    }
    s_toast.enabled = enabled;
    if (!enabled) {
        ds_toast_clear();
    }
}

void ds_toast_event(const ds_event_t *ev)
{
    if (!ds_ui_alive() || !s_toast.enabled || ev == NULL) {
        return;
    }
    ds_toast_entry_t e;
    if (!entry_from_event(ev, &e)) {
        return;
    }
    push_back(&e);
    show_next();
}

void ds_toast_error(const char *message)
{
    if (!ds_ui_alive() || !s_toast.enabled) {
        return;
    }
    ds_toast_entry_t e;
    memset(&e, 0, sizeof(e));
    e.kind = DS_TOAST_KIND_ERROR;
    e.icon = DS_ICON_ERROR;
    e.color = DS_C_DANGER;
    ds_text_copy(e.title, sizeof(e.title), message != NULL ? message : "");
    show_now(&e, DS_TOAST_ERROR_MS);
}

void ds_toast_info(const char *topic, const char *text)
{
    if (!ds_ui_alive() || !s_toast.enabled) {
        return;
    }
    const ds_source_t *src = source_for(topic != NULL ? topic : "");
    ds_toast_entry_t e;
    memset(&e, 0, sizeof(e));
    e.kind = DS_TOAST_KIND_INFO;
    e.icon = src->icon;
    e.color = src->color;
    if (src != &k_source_other) {
        ds_text_copy(e.header, sizeof(e.header), src->name);
    }
    ds_text_copy(e.title, sizeof(e.title), text != NULL ? text : "");
    show_now(&e, DS_TOAST_INFO_MS);
}

void ds_toast_undo(const char *text, void (*on_undo)(void *), void *user)
{
    if (!ds_ui_alive() || !s_toast.enabled) {
        return;
    }
    ds_toast_entry_t e;
    memset(&e, 0, sizeof(e));
    e.kind = DS_TOAST_KIND_UNDO;
    e.icon = DS_ICON_CHECK;
    e.color = DS_C_OK;
    ds_text_copy(e.title, sizeof(e.title), text != NULL ? text : "");
    e.on_undo = on_undo;
    e.user = user;
    show_now(&e, DS_TOAST_UNDO_MS);
}

void ds_toast_clear(void)
{
    if (!ds_ui_alive()) {
        return;
    }
    hide_current();
    s_toast.has_saved_undo = false;
    memset(&s_toast.saved_undo, 0, sizeof(s_toast.saved_undo));
    s_toast.head = 0;
    s_toast.len = 0;
    memset(s_toast.queue, 0, sizeof(s_toast.queue));
}

void ds_toast_tick(uint32_t now_ms)
{
    if (!ds_ui_alive()) {
        return;
    }
    if (s_toast.obj != NULL && (int32_t)(now_ms - s_toast.until_ms) >= 0) {
        hide_current();
    }
    if (s_toast.obj == NULL && s_toast.has_saved_undo) {
        s_toast.has_saved_undo = false;
        if ((int32_t)(s_toast.saved_undo_until_ms - now_ms) > 0) {
            show(&s_toast.saved_undo, s_toast.saved_undo_until_ms);
        }
    }
    show_next();
}

size_t ds_toast_queue_len(void)
{
    return ds_ui_alive() ? s_toast.len : 0;
}

lv_obj_t *ds_toast_current(void)
{
    return ds_ui_alive() ? s_toast.obj : NULL;
}
