/*
 * Screen shell (ds_ui singleton): bar, screen carousel, notifications,
 * windows and the lock layer.
 *
 * All objects lie on the display's active screen (no lv_layer_top),
 * so a screenshot covers everything. The ds_bar, ds_carousel, ds_toast,
 * ds_modal and ds_locked modules are parts of this singleton: ds_ui_init zeroes their state.
 *
 * Privacy: outside the active state and without a connection only the lock
 * layer (clock) is visible; the bar and carousel are hidden, the window closed and the
 * notification queue cleared. Connected to a daemon without layouts (ds_ui_set_no_layout)
 * the same layer shows the clock and "Brak układu: zaktualizuj daemona" in the active state.
 */
#ifndef DS_UI_H
#define DS_UI_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "lvgl.h"
#include "model/ds_model.h"
#include "model/ds_proto.h"

/* Dimensions: bar at the top, carousel tiles below it, screen strip (icons) at the bottom. */
#define DS_UI_SCREEN_W 800
#define DS_UI_SCREEN_H 480
#define DS_UI_BAR_H 44
#define DS_UI_NAV_H 40
#define DS_UI_TILE_H (DS_UI_SCREEN_H - DS_UI_BAR_H - DS_UI_NAV_H)

/* At most this many screens (tiles and tabs). */
#define DS_UI_MAX_SCREENS DS_LAYOUT_MAX_SCREENS

/*
 * Carousel: advance every 15 s unless the layout sets another interval or turns it off
 * (layout.auto_advance, layout.advance_ms); a touch pauses scrolling for 60 s.
 */
#define DS_UI_AUTO_ADVANCE_MS DS_LAYOUT_ADVANCE_MS
#define DS_UI_TOUCH_PAUSE_MS 60000u

/* Compatible with ds_action_cb and ds_http_cb from the app layer (task 8). */
typedef void (*ds_ui_action_cb_t)(void *user, const ds_action_result_t *res);
typedef void (*ds_ui_http_cb_t)(void *user, int status, const uint8_t *data, size_t len,
                                const char *content_type);

/* Dependencies on the app layer (ds_app_action, ds_app_cancel, ds_app_fetch_art); tests supply fakes. */
typedef struct {
    uint32_t (*action)(const char *name, const char *params_json, ds_ui_action_cb_t cb,
                       void *user);
    void (*cancel)(uint32_t action_id);
    bool (*fetch_art)(ds_ui_http_cb_t cb, void *user);
} ds_ui_deps_t;

/*
 * Creates the shell on the display's active screen disp (one container over the whole
 * screen). Requires a prior ds_theme_init(disp). deps copied; NULL or empty fields: actions
 * end immediately with an unavailable error. Starts without a connection ("Brak połączenia
 * z daemonem" layer), with an empty carousel, no counters and no macros button: screens,
 * their tabs and the bar's counters come from the layout (layouts spec §8,
 * ds_ui_apply_layout). ds_ui_model_changed applies ds_model_layout(m) on every change mask
 * with the layout's bit (DS_SLOT_MASK_ALL counts), never while ds_ui_set_no_layout(true)
 * holds (then the carousel is empty). A second call without lv_deinit removes the previous
 * shell and its widgets; the new shell builds screens only from the next layout change, so it
 * needs a new model too (ds_main_start: ds_app_init frees the old one), not a model whose
 * unchanged layout is merely re-sent.
 *
 * Order in the program (ds_main_start): ds_theme_init, ds_widget_register_all, ds_ui_init,
 * ds_app_set_listener, ds_app_init. The ds_app listener survives ds_app_init, so the order
 * of ds_app_set_listener and ds_app_init is arbitrary, but ds_ui_init comes before them:
 * the first reports (on_connection(false) on a failed attempt) then reach a ready shell.
 * The listener calls ds_ui_model_changed(ds_app_model(), changed), ds_ui_event and
 * ds_ui_connection.
 */
void ds_ui_init(lv_display_t *disp, const ds_ui_deps_t *deps);

/*
 * Rebuilds the carousel with one tile and tab per screen of l (name, icon and
 * color from the macro vocabulary, ds_macro_look's fallbacks), the widgets on them
 * (scr_layout.h) and the bar's counters from l->bar (kind OTHER skipped) and its macros
 * button (l->macros_screen, hidden when -1). The window is closed first (its content may
 * belong to a widget). The current screen is kept when it still exists, otherwise the
 * first. NULL, zero screens or ds_ui_set_no_layout(true): an empty carousel without tabs.
 * The carousel's auto-advance follows l (NULL: every DS_UI_AUTO_ADVANCE_MS).
 * With a model the widgets and counters then get a full refresh. l must stay valid until
 * the next call (the model's layout does, see ds_layout.h and ds_model_release_retired).
 * Nothing without a shell.
 */
void ds_ui_apply_layout(const ds_layout_t *l);

/* Number of screens in the carousel (the layout's). */
int ds_ui_screen_count(void);

/* Model after a change (pointer remembered: the model outlives the UI). */
void ds_ui_model_changed(const ds_model_t *m, ds_slot_mask_t changed);

/* Daemon event: notification (only in the active state with a connection). */
void ds_ui_event(const ds_event_t *ev);

/* Connection state to the daemon; false shows the "Brak połączenia z daemonem" layer. */
void ds_ui_connection(bool connected);

/*
 * The daemon has no layout (its hello lacks the layout topic): with a connection and an
 * active session the shell shows the "Brak układu: zaktualizuj daemona" layer instead of
 * the bar and carousel. false (the next connection with a layout) hides it. Back to false
 * on ds_ui_init.
 */
void ds_ui_set_no_layout(bool no_layout);

/*
 * Text of the no-connection layer instead of "Brak połączenia z daemonem"
 * (NULL restores the default), e.g. when the token is missing from the URL. After ds_ui_init:
 * a new shell starts with the default text.
 */
void ds_ui_set_offline_text(const char *text);

/* Error to show (red tile), e.g. an action error. */
void ds_ui_error(const char *message);

/* Scrolls the carousel to screen s (an index; nothing when out of range). */
void ds_ui_show_screen(int s, bool anim);

/* Index of the active screen in the carousel; -1 with no screens. */
int ds_ui_current_screen(void);

/* The shell exists (false before ds_ui_init and after lv_deinit). */
bool ds_ui_alive(void);

/* Last model from ds_ui_model_changed (NULL before the first). */
const ds_model_t *ds_ui_model(void);

/* Name of the layout's screen s; "" out of range. */
const char *ds_ui_screen_name(int s);

/* Screen icon (DS_ICON_*, a ds_icons_24/32 character) and its color (DS_C_*). */
const char *ds_ui_screen_icon(int s);
uint32_t ds_ui_screen_color(int s);

/* --- For widgets: actions through dependencies --------------------------- */

/* Like ds_app_action: 0 and an immediate cb with an unavailable error when it cannot be sent. */
uint32_t ds_ui_action(const char *name, const char *params_json, ds_ui_action_cb_t cb, void *user);
void ds_ui_cancel(uint32_t action_id);
bool ds_ui_fetch_art(ds_ui_http_cb_t cb, void *user);

/*
 * Action error message for ds_toast_error: error_message from the daemon or
 * (outside active the daemon does not send it) a fixed text.
 */
const char *ds_ui_action_error_text(const ds_action_result_t *res);

/* --- For widgets: unavailable topic ---------------------------------------- */

typedef enum {
    DS_VIEW_DATA,        /* ok: normal data */
    DS_VIEW_STALE,       /* stale: data and ds_stale_mark_create at the title */
    DS_VIEW_UNAVAILABLE, /* error, disabled: ds_ui_unavailable_card */
    DS_VIEW_EMPTY        /* no state or redacted: no content */
} ds_topic_view_t;

ds_topic_view_t ds_ui_topic_view(const ds_model_t *m, ds_topic_t t);

/*
 * Grey unavailable-topic card: for error the error.message message,
 * for disabled "Wyłączone w configu". NULL for other states.
 */
lv_obj_t *ds_ui_unavailable_card(lv_obj_t *parent, const ds_model_t *m, ds_topic_t t,
                                 const char *title);

/* Date in Polish from the clock topic, e.g. "wtorek, 6 października"; empty when missing. */
void ds_ui_format_date(char *out, size_t cap, const ds_clock_t *clock);

#endif /* DS_UI_H */
