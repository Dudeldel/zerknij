/*
 * Screen shell: assembles the bar, carousel, window, notifications and the lock
 * layer on the active screen and decides what is visible.
 */
#include "ds_ui.h"

#include <stdio.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "ds_platform.h"
#include "model/ds_text.h"
#include "ui/ds_bar.h"
#include "ui/ds_carousel.h"
#include "ui/ds_locked.h"
#include "ui/ds_modal.h"
#include "ui/ds_theme.h"
#include "ui/ds_toast.h"
#include "ui/ds_widgets.h"

/* Period of the shell clock (carousel, notifications, lock clock): like the screen refresh. */
#define DS_UI_TICK_MS 33u
/* A change of the display's last activity time by more than this is a touch. */
#define DS_UI_TOUCH_TOLERANCE_MS 20

static const struct {
    const char *name;
    const char *icon;
    uint32_t color;
} k_screens[DS_SCR__COUNT] = {
    [DS_SCR_START] = {"Start", DS_ICON_SCHEDULE, DS_C_ACCENT},
    [DS_SCR_COMM] = {"Komunikacja", DS_ICON_FORUM, DS_C_CHAT},
    [DS_SCR_WORK] = {"Praca", DS_ICON_TICKET, DS_C_JIRA},
    [DS_SCR_AGENTS] = {"Agenci", DS_ICON_CLAUDE_LOGO, DS_C_CLAUDE},
    [DS_SCR_SYSTEM] = {"Komputer", DS_ICON_CPU, DS_C_SYS_CPU},
    [DS_SCR_MUSIC] = {"Muzyka", DS_ICON_SPOTIFY, DS_C_SPOTIFY},
    [DS_SCR_MACROS] = {"Makra", DS_ICON_BOLT, DS_C_MACROS},
};

/* Screen registry survives ds_ui_init (screens register once). */
static const ds_screen_ops_t *s_screens[DS_SCR__COUNT];

/* The ds_ui singleton. */
static struct {
    bool alive; /* objects exist (zeroed when the screen is removed, e.g. lv_deinit) */
    lv_display_t *disp;
    ds_ui_deps_t deps;
    const ds_model_t *model;
    bool connected;
    bool no_layout; /* the daemon has no layout (ds_ui_set_no_layout) */
    bool shell_shown;
    bool mode_set;          /* mode set (the first apply_state always applies) */
    ds_locked_mode_t mode;  /* current lock layer mode */
    lv_obj_t *root;         /* container of the whole shell on the active screen */
    lv_timer_t *timer;
    lv_obj_t *bar;
    lv_obj_t *carousel;
    uint32_t activity_ms; /* last known display activity time */
    bool touched;
    uint32_t touch_ms;
    /* Look set by ds_ui_set_screen_look (look_set false: the default from k_screens). */
    bool look_set[DS_SCR__COUNT];
    const char *look_icon[DS_SCR__COUNT];
    uint32_t look_color[DS_SCR__COUNT];
} s_ui;

/* --- Screens ----------------------------------------------------------------- */

/* Screen tile without ops: screen icon and name (for tasks 10 and 11). */
static void create_placeholder(lv_obj_t *tile, ds_screen_t s)
{
    lv_obj_t *box = lv_obj_create(tile);
    lv_obj_remove_style_all(box);
    lv_obj_set_size(box, LV_PCT(100), LV_PCT(100));
    lv_obj_set_scrollable(box, false);
    lv_obj_set_clickable(box, false);
    lv_obj_set_flex_flow(box, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(box, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_row(box, 16, 0);
    ds_source_icon_create(box, k_screens[s].icon, k_screens[s].color, 72);
    lv_obj_t *name = lv_label_create(box);
    lv_obj_add_style(name, &ds_style_title, 0);
    lv_label_set_text(name, k_screens[s].name);
}

static void build_screen(ds_screen_t s)
{
    /* A new tile starts from the default look (its screen sets its own in update). */
    if (s_ui.look_set[s]) {
        s_ui.look_set[s] = false;
        ds_carousel_refresh_tab(s);
    }
    lv_obj_t *tile = ds_carousel_tile(s);
    lv_obj_clean(tile);
    const ds_screen_ops_t *ops = s_screens[s];
    if (ops != NULL && ops->create != NULL) {
        ops->create(tile);
    } else {
        create_placeholder(tile, s);
    }
}

/* Whether the change covers one of a screen's topics (a full refresh covers all, slot or not). */
static bool screen_changed(const ds_model_t *m, const ds_screen_ops_t *ops, ds_slot_mask_t changed)
{
    for (const char *const *t = ops->topics; t != NULL && *t != NULL; t++) {
        if (ds_model_changed(m, changed, *t)) {
            return true;
        }
    }
    return false;
}

static void update_screens(const ds_model_t *m, ds_slot_mask_t changed)
{
    for (int s = 0; s < DS_SCR__COUNT; s++) {
        const ds_screen_ops_t *ops = s_screens[s];
        if (ops != NULL && ops->update != NULL && screen_changed(m, ops, changed)) {
            ops->update(m, changed);
        }
    }
}

/* --- Visibility ---------------------------------------------------------------- */

static ds_locked_mode_t current_mode(void)
{
    if (!s_ui.connected) {
        return DS_LOCKED_DISCONNECTED;
    }
    if (s_ui.model != NULL && ds_model_active(s_ui.model)) {
        return s_ui.no_layout ? DS_LOCKED_NO_LAYOUT : DS_LOCKED_HIDDEN;
    }
    return DS_LOCKED_SESSION;
}

/*
 * Bar and carousel only with a connection and an active session; otherwise the lock
 * layer. Layers changed only on a mode change (without invalidating the
 * whole screen on every model change).
 */
static void apply_state(void)
{
    ds_locked_mode_t mode = current_mode();
    if (s_ui.mode_set && mode == s_ui.mode) {
        return;
    }
    s_ui.mode_set = true;
    s_ui.mode = mode;
    bool shown = mode == DS_LOCKED_HIDDEN;

    /* First close the window and notifications, then change the layers. */
    ds_toast_set_enabled(shown);
    ds_modal_set_enabled(shown);
    lv_obj_set_hidden(s_ui.bar, !shown);
    lv_obj_set_hidden(s_ui.carousel, !shown);
    ds_locked_set(mode, s_ui.model);
    if (!shown) {
        ds_locked_raise();
    }

    if (shown && !s_ui.shell_shown) {
        /* Countdown to the carousel advance restarts after unlock. */
        ds_carousel_show(ds_carousel_current(), false);
    }
    s_ui.shell_shown = shown;
}

/* --- Shell clock --------------------------------------------------------------- */

static void detect_touch(uint32_t now)
{
    /* On every press the pointer records the display's activity time. */
    uint32_t activity = now - lv_display_get_inactive_time(s_ui.disp);
    if ((int32_t)(activity - s_ui.activity_ms) > DS_UI_TOUCH_TOLERANCE_MS) {
        s_ui.activity_ms = activity;
        /* A touch on the lock layer does not pause the carousel after returning. */
        if (s_ui.shell_shown) {
            s_ui.touched = true;
            s_ui.touch_ms = activity;
        }
    }
}

static void tick_cb(lv_timer_t *timer)
{
    (void)timer;
    if (!s_ui.alive) {
        return;
    }
    uint32_t now = lv_tick_get();
    detect_touch(now);
    if (s_ui.shell_shown) {
        bool paused = ds_modal_is_open() ||
                      (s_ui.touched && now - s_ui.touch_ms < DS_UI_TOUCH_PAUSE_MS);
        ds_carousel_tick(now, paused);
    }
    ds_toast_tick(now);
    ds_locked_tick(now);
}

static void on_root_delete(lv_event_t *e)
{
    (void)e;
    s_ui.alive = false;
}

/* --- API ------------------------------------------------------------------------ */

void ds_ui_init(lv_display_t *disp, const ds_ui_deps_t *deps)
{
    /* A second call without lv_deinit: first remove the previous shell. */
    if (s_ui.alive) {
        ds_modal_close();
        ds_toast_clear();
        lv_timer_delete(s_ui.timer);
        lv_obj_delete(s_ui.root);
    }
    memset(&s_ui, 0, sizeof(s_ui));
    s_ui.disp = disp;
    if (deps != NULL) {
        s_ui.deps = *deps;
    }

    lv_obj_t *scr = lv_display_get_screen_active(disp);
    lv_obj_set_scrollable(scr, false);
    uint32_t now = lv_tick_get();

    lv_obj_t *root = lv_obj_create(scr);
    lv_obj_remove_style_all(root);
    lv_obj_set_size(root, DS_UI_SCREEN_W, DS_UI_SCREEN_H);
    lv_obj_set_pos(root, 0, 0);
    lv_obj_set_scrollable(root, false);
    lv_obj_set_clickable(root, false);
    lv_obj_add_event_cb(root, on_root_delete, LV_EVENT_DELETE, NULL);
    s_ui.root = root;

    /* Drawing order: carousel, bar, window, notifications, lock. */
    s_ui.carousel = ds_carousel_create(root, now);
    s_ui.bar = ds_bar_create(root);
    ds_modal_init(root);
    ds_toast_init(root);
    ds_locked_create(root);
    s_ui.alive = true;

    for (int s = 0; s < DS_SCR__COUNT; s++) {
        build_screen((ds_screen_t)s);
    }

    s_ui.activity_ms = now - lv_display_get_inactive_time(disp);
    s_ui.timer = lv_timer_create(tick_cb, DS_UI_TICK_MS, NULL);
    ds_bar_set_connected(false);
    apply_state();
}

void ds_ui_model_changed(const ds_model_t *m, ds_slot_mask_t changed)
{
    s_ui.model = m;
    if (!s_ui.alive || m == NULL) {
        return;
    }
    ds_bar_update(m, changed);
    update_screens(m, changed);
    ds_locked_mode_t before = s_ui.mode;
    apply_state();
    /* In lock mode the time and date only on a clock change (a mode change refreshes by itself). */
    if (before == s_ui.mode &&
        (s_ui.mode == DS_LOCKED_SESSION || s_ui.mode == DS_LOCKED_NO_LAYOUT) &&
        ds_model_changed(m, changed, "clock")) {
        ds_locked_set(s_ui.mode, m);
    }
}

void ds_ui_event(const ds_event_t *ev)
{
    if (!s_ui.alive || ev == NULL) {
        return;
    }
    /* Outside active and without a connection notifications are disabled (ds_toast_set_enabled). */
    ds_toast_event(ev);
}

void ds_ui_connection(bool connected)
{
    s_ui.connected = connected;
    if (!s_ui.alive) {
        return;
    }
    ds_bar_set_connected(connected);
    if (!connected && s_ui.model != NULL) {
        /* The model is already cleared (ds_app): screens remove content also under the layer. */
        ds_bar_update(s_ui.model, DS_SLOT_MASK_ALL);
        update_screens(s_ui.model, DS_SLOT_MASK_ALL);
    }
    apply_state();
}

void ds_ui_set_no_layout(bool no_layout)
{
    s_ui.no_layout = no_layout;
    if (s_ui.alive) {
        apply_state();
    }
}

void ds_ui_set_offline_text(const char *text)
{
    ds_locked_set_offline_text(text);
}

void ds_ui_error(const char *message)
{
    if (!s_ui.alive) {
        return;
    }
    ds_toast_error(message);
}

void ds_ui_register_screen(ds_screen_t s, const ds_screen_ops_t *ops)
{
    if ((unsigned)s >= (unsigned)DS_SCR__COUNT) {
        return;
    }
    s_screens[s] = ops;
    if (!s_ui.alive) {
        return;
    }
    build_screen(s);
    if (ops != NULL && ops->update != NULL && s_ui.model != NULL) {
        ops->update(s_ui.model, DS_SLOT_MASK_ALL);
    }
}

void ds_ui_show_screen(ds_screen_t s, bool anim)
{
    if (!s_ui.alive || (unsigned)s >= (unsigned)DS_SCR__COUNT) {
        return;
    }
    ds_carousel_show(s, anim);
}

ds_screen_t ds_ui_current_screen(void)
{
    return s_ui.alive ? ds_carousel_current() : DS_SCR_START;
}

bool ds_ui_alive(void)
{
    return s_ui.alive;
}

const ds_model_t *ds_ui_model(void)
{
    return s_ui.model;
}

const char *ds_ui_screen_name(ds_screen_t s)
{
    return (unsigned)s < (unsigned)DS_SCR__COUNT ? k_screens[s].name : "";
}

const char *ds_ui_screen_icon(ds_screen_t s)
{
    if ((unsigned)s >= (unsigned)DS_SCR__COUNT) {
        return "";
    }
    return s_ui.look_set[s] ? s_ui.look_icon[s] : k_screens[s].icon;
}

uint32_t ds_ui_screen_color(ds_screen_t s)
{
    if ((unsigned)s >= (unsigned)DS_SCR__COUNT) {
        return DS_C_MUTED;
    }
    return s_ui.look_set[s] ? s_ui.look_color[s] : k_screens[s].color;
}

void ds_ui_set_screen_look(ds_screen_t s, const char *icon, uint32_t color)
{
    if (!s_ui.alive || (unsigned)s >= (unsigned)DS_SCR__COUNT) {
        return;
    }
    s_ui.look_set[s] = true;
    s_ui.look_icon[s] = icon != NULL ? icon : "";
    s_ui.look_color[s] = color;
    ds_carousel_refresh_tab(s);
}

uint32_t ds_ui_action(const char *name, const char *params_json, ds_ui_action_cb_t cb, void *user)
{
    if (s_ui.deps.action != NULL) {
        return s_ui.deps.action(name, params_json, cb, user);
    }
    if (cb != NULL) {
        ds_action_result_t res;
        memset(&res, 0, sizeof(res));
        ds_text_copy(res.error_code, sizeof(res.error_code), "unavailable");
        ds_text_copy(res.error_message, sizeof(res.error_message), "Brak połączenia z daemonem");
        cb(user, &res);
    }
    return 0;
}

void ds_ui_cancel(uint32_t action_id)
{
    if (s_ui.deps.cancel != NULL && action_id != 0) {
        s_ui.deps.cancel(action_id);
    }
}

bool ds_ui_fetch_art(ds_ui_http_cb_t cb, void *user)
{
    return s_ui.deps.fetch_art != NULL && s_ui.deps.fetch_art(cb, user);
}

const char *ds_ui_action_error_text(const ds_action_result_t *res)
{
    if (res != NULL && res->error_message[0] != '\0') {
        return res->error_message;
    }
    return "Akcja nie powiodła się";
}

/* --- Unavailable topic ------------------------------------------------------------ */

ds_topic_view_t ds_ui_topic_view(const ds_model_t *m, ds_topic_t t)
{
    if (m == NULL) {
        return DS_VIEW_EMPTY;
    }
    switch (ds_model_status(m, ds_topic_name(t))) {
    case DS_ST_OK:
        return DS_VIEW_DATA;
    case DS_ST_STALE:
        return DS_VIEW_STALE;
    case DS_ST_ERROR:
    case DS_ST_DISABLED:
        return DS_VIEW_UNAVAILABLE;
    default:
        return DS_VIEW_EMPTY;
    }
}

lv_obj_t *ds_ui_unavailable_card(lv_obj_t *parent, const ds_model_t *m, ds_topic_t t,
                                 const char *title)
{
    if (ds_ui_topic_view(m, t) != DS_VIEW_UNAVAILABLE) {
        return NULL;
    }
    const ds_topic_meta_t *meta = ds_model_meta(m, ds_topic_name(t));
    const char *message;
    if (meta->status == DS_ST_DISABLED) {
        message = "Wyłączone w configu";
    } else {
        message = meta->error[0] != '\0' ? meta->error : "Błąd źródła";
    }
    return ds_unavailable_card_create(parent, title, message);
}

/* --- Date ------------------------------------------------------------------------- */

static bool parse_2digits(const char *s, int *out)
{
    if (s[0] < '0' || s[0] > '9' || s[1] < '0' || s[1] > '9') {
        return false;
    }
    *out = (s[0] - '0') * 10 + (s[1] - '0');
    return true;
}

void ds_ui_format_date(char *out, size_t cap, const ds_clock_t *clock)
{
    static const char *const k_months[12] = {
        "stycznia", "lutego",   "marca",    "kwietnia",     "maja",      "czerwca",
        "lipca",    "sierpnia", "września", "października", "listopada", "grudnia",
    };
    if (out == NULL || cap == 0) {
        return;
    }
    out[0] = '\0';
    if (clock == NULL || clock->weekday[0] == '\0') {
        return;
    }
    /* date: "YYYY-MM-DD" */
    const char *d = clock->date;
    int month = 0;
    int day = 0;
    bool ok = strlen(d) == 10 && d[4] == '-' && d[7] == '-' && parse_2digits(d + 5, &month) &&
              parse_2digits(d + 8, &day) && month >= 1 && month <= 12 && day >= 1 && day <= 31;
    if (!ok) {
        ds_text_copy(out, cap, clock->weekday);
        return;
    }
    char buf[DS_STR_SHORT + 32];
    snprintf(buf, sizeof(buf), "%s, %d %s", clock->weekday, day, k_months[month - 1]);
    ds_text_copy(out, cap, buf);
}
