/* Top bar: time and date, source counters, macros icon, weather, microphone, connection. */
#include "ds_bar.h"

#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "assets/ds_weather_icons.h"
#include "ds_platform.h"
#include "ui/ds_chats_view.h"
#include "ui/ds_theme.h"
#include "ui/ds_toast.h"
#include "ui/ds_ui.h"
#include "ui/ds_widgets.h"

#define DS_BAR_ICON 30
/*
 * Counter: 30 px icon from x = 2, badge at its top right corner. The right
 * edge of the badge at most at DS_BAR_BADGE_RIGHT: a wider one (e.g. "99+") extends
 * further left over the icon, so at least
 * DS_BAR_COUNTER_W + DS_BAR_COUNTER_GAP + 2 - DS_BAR_BADGE_RIGHT = 10 px remain up to the next icon.
 */
#define DS_BAR_COUNTER_W 62
#define DS_BAR_COUNTER_GAP 2
#define DS_BAR_BADGE_LEFT 24
#define DS_BAR_BADGE_RIGHT 56
/*
 * Macros icon after the counters (same icon spacing as between counters), with no
 * room for a badge: ends at the right edge of the icon.
 */
#define DS_BAR_MACROS_W (2 + DS_BAR_ICON)
#define DS_BAR_MIC 36
#define DS_BAR_DOT 10
/* Background of the light button on the bar and the line separating groups. */
#define DS_C_BAR_BUTTON 0xf1e8dd
#define DS_C_BAR_DIVIDER 0xe6dccf

/*
 * Typed counters by the layout's bar kind: topic is the counted one (chats: ds_chats_count),
 * also another topic whose change refreshes the counter.
 */
static const struct {
    const char *topic;
    const char *also;
    const char *icon;
    uint32_t color;
} k_kinds[] = {
    [DS_LAYOUT_BAR_MAIL] = {"mail", NULL, DS_ICON_MAIL, DS_C_MAIL},
    [DS_LAYOUT_BAR_CHATS] = {"chat", "discord", DS_ICON_CHAT, DS_C_CHAT},
    [DS_LAYOUT_BAR_MESSENGERS] = {"messengers", NULL, DS_ICON_SMS, DS_C_MESSENGER},
    [DS_LAYOUT_BAR_JIRA] = {"jira", NULL, DS_ICON_JIRA, DS_C_JIRA},
    [DS_LAYOUT_BAR_BITBUCKET] = {"bitbucket", NULL, DS_ICON_BITBUCKET, DS_C_BITBUCKET},
};

/* The fixed mode's counters (ds_bar_counter_t order) and their screens. */
static const ds_layout_bar_t k_fixed[DS_BAR__COUNT] = {
    [DS_BAR_MAIL] = {DS_LAYOUT_BAR_MAIL, "mail", DS_SCR_COMM},
    [DS_BAR_CHAT] = {DS_LAYOUT_BAR_CHATS, "chat", DS_SCR_COMM},
    [DS_BAR_MESSENGERS] = {DS_LAYOUT_BAR_MESSENGERS, "messengers", DS_SCR_COMM},
    [DS_BAR_JIRA] = {DS_LAYOUT_BAR_JIRA, "jira", DS_SCR_WORK},
    [DS_BAR_PRS] = {DS_LAYOUT_BAR_BITBUCKET, "bitbucket", DS_SCR_WORK},
};

/* Counters at most: the layout's bar or the fixed five. */
#define DS_BAR_MAX_COUNTERS (DS_LAYOUT_MAX_BAR > DS_BAR__COUNT ? DS_LAYOUT_MAX_BAR : DS_BAR__COUNT)

/* A counter on the bar: what it counts (a copy of its bar entry) and its objects. */
typedef struct {
    ds_layout_bar_t entry;
    lv_obj_t *box;
    lv_obj_t *icon;
    lv_obj_t *badge;
} ds_bar_entry_t;

/* Part of the ds_ui singleton. */
static struct {
    lv_obj_t *bar;
    lv_obj_t *time;
    lv_obj_t *date;
    lv_obj_t *counters_box; /* row of the counters and the macros button */
    ds_bar_entry_t counters[DS_BAR_MAX_COUNTERS];
    int n_counters;
    lv_obj_t *macros;
    int macros_screen;
    lv_obj_t *weather;
    lv_obj_t *weather_icon;
    lv_obj_t *weather_temp;
    lv_obj_t *mic;
    lv_obj_t *mic_glyph;
    lv_obj_t *dot;
    bool mic_busy;
    uint32_t mic_gen; /* bar number: an action result from the previous shell is skipped */
} s_bar;

static lv_obj_t *plain_box(lv_obj_t *parent)
{
    lv_obj_t *o = lv_obj_create(parent);
    lv_obj_remove_style_all(o);
    lv_obj_set_scrollable(o, false);
    lv_obj_set_clickable(o, false);
    return o;
}

static void on_counter_clicked(lv_event_t *e)
{
    int i = (int)(intptr_t)lv_event_get_user_data(e);
    if (i >= 0 && i < s_bar.n_counters && s_bar.counters[i].entry.screen >= 0) {
        ds_ui_show_screen(s_bar.counters[i].entry.screen, true);
    }
}

static void on_macros_clicked(lv_event_t *e)
{
    (void)e;
    if (s_bar.macros_screen >= 0) {
        ds_ui_show_screen(s_bar.macros_screen, true);
    }
}

static void set_mic_busy(bool busy)
{
    s_bar.mic_busy = busy;
    if (busy) {
        lv_obj_add_state(s_bar.mic, LV_STATE_DISABLED);
    } else {
        lv_obj_remove_state(s_bar.mic, LV_STATE_DISABLED);
    }
}

static void on_mic_result(void *user, const ds_action_result_t *res)
{
    /* After lv_deinit or a repeated ds_ui_init the button from this action no longer exists. */
    if (!ds_ui_alive() || (uint32_t)(uintptr_t)user != s_bar.mic_gen) {
        return;
    }
    set_mic_busy(false);
    if (res != NULL && !res->ok) {
        ds_toast_error(ds_ui_action_error_text(res));
    }
}

static void on_mic_clicked(lv_event_t *e)
{
    (void)e;
    if (s_bar.mic_busy) {
        return;
    }
    /* Without a connection on_mic_result arrives immediately and clears the state. */
    set_mic_busy(true);
    ds_ui_action("mic.toggle_mute", NULL, on_mic_result, (void *)(uintptr_t)s_bar.mic_gen);
}

/* Clickable container of width w with a source icon; a tap calls cb with user. */
static lv_obj_t *create_icon_box(lv_obj_t *parent, int32_t w, const char *icon, uint32_t color,
                                 lv_event_cb_t cb, void *user)
{
    lv_obj_t *box = lv_obj_create(parent);
    lv_obj_remove_style_all(box);
    lv_obj_set_size(box, w, DS_UI_BAR_H);
    lv_obj_set_scrollable(box, false);
    lv_obj_set_overflow_visible(box, true);
    lv_obj_add_event_cb(box, cb, LV_EVENT_CLICKED, user);

    lv_obj_t *glyph = ds_source_icon_create(box, icon, color, DS_BAR_ICON);
    /* Icon slightly lower (the badge above it covers less of the glyph), same for every icon. */
    lv_obj_align(glyph, LV_ALIGN_LEFT_MID, 2, 3);
    return box;
}

/*
 * Icon and color of a counter: the typed kind's, for a module's counter its screen's look
 * (a neutral icon without a screen).
 */
static void counter_look(const ds_layout_bar_t *e, const char **icon, uint32_t *color)
{
    if (e->kind == DS_LAYOUT_BAR_COUNTER) {
        bool screen = e->screen >= 0 && e->screen < ds_ui_screen_count();
        *icon = screen ? ds_ui_screen_icon(e->screen) : DS_ICON_DASHBOARD;
        *color = screen ? ds_ui_screen_color(e->screen) : DS_C_MUTED;
        return;
    }
    *icon = k_kinds[e->kind].icon;
    *color = k_kinds[e->kind].color;
}

static void add_counter(lv_obj_t *parent, const ds_layout_bar_t *e)
{
    if (s_bar.n_counters >= DS_BAR_MAX_COUNTERS) {
        return;
    }
    int i = s_bar.n_counters++;
    ds_bar_entry_t *c = &s_bar.counters[i];
    c->entry = *e;
    const char *icon;
    uint32_t color;
    counter_look(e, &icon, &color);
    lv_obj_t *box = create_icon_box(parent, DS_BAR_COUNTER_W, icon, color, on_counter_clicked,
                                    (void *)(intptr_t)i);
    c->icon = lv_obj_get_child(box, 0);

    lv_obj_t *badge = ds_badge_create(box);
    lv_obj_set_style_pad_hor(badge, 4, 0);
    lv_obj_set_style_min_width(badge, 22, 0);
    lv_obj_set_pos(badge, DS_BAR_BADGE_LEFT, 0);
    c->badge = badge;
    c->box = box;
}

/* The counters (kind OTHER skipped) and the macros button (hidden for macros_screen -1). */
static void build_counters(const ds_layout_bar_t *entries, int n, int macros_screen)
{
    lv_obj_clean(s_bar.counters_box);
    memset(s_bar.counters, 0, sizeof(s_bar.counters));
    s_bar.n_counters = 0;
    for (int i = 0; i < n; i++) {
        if ((unsigned)entries[i].kind <= (unsigned)DS_LAYOUT_BAR_COUNTER) {
            add_counter(s_bar.counters_box, &entries[i]);
        }
    }
    /* Macros: no counter and badge, in the macros color from the Macros screen. */
    s_bar.macros_screen = macros_screen;
    s_bar.macros = create_icon_box(s_bar.counters_box, DS_BAR_MACROS_W, DS_ICON_BOLT, DS_C_MACROS,
                                   on_macros_clicked, NULL);
    lv_obj_set_hidden(s_bar.macros, macros_screen < 0);
}

static void divider(lv_obj_t *parent)
{
    lv_obj_t *d = plain_box(parent);
    lv_obj_set_size(d, 1, 24);
    lv_obj_set_style_bg_color(d, lv_color_hex(DS_C_BAR_DIVIDER), 0);
    lv_obj_set_style_bg_opa(d, LV_OPA_COVER, 0);
}

lv_obj_t *ds_bar_create(lv_obj_t *parent)
{
    lv_obj_t *bar = lv_obj_create(parent);
    lv_obj_remove_style_all(bar);
    s_bar.bar = bar;
    s_bar.mic_busy = false;
    s_bar.mic_gen++;
    lv_obj_set_size(bar, DS_UI_SCREEN_W, DS_UI_BAR_H);
    lv_obj_set_pos(bar, 0, 0);
    lv_obj_set_scrollable(bar, false);
    lv_obj_set_clickable(bar, false);
    lv_obj_set_style_bg_color(bar, lv_color_hex(DS_C_CARD), 0);
    lv_obj_set_style_bg_opa(bar, LV_OPA_COVER, 0);
    lv_obj_set_style_shadow_color(bar, lv_color_hex(DS_C_SHADOW), 0);
    lv_obj_set_style_shadow_width(bar, 12, 0);
    lv_obj_set_style_shadow_offset_y(bar, 2, 0);
    lv_obj_set_style_shadow_opa(bar, (lv_opa_t)(255 * 10 / 100), 0);
    lv_obj_set_style_pad_hor(bar, 12, 0);
    lv_obj_set_style_pad_column(bar, 6, 0);
    lv_obj_set_flex_flow(bar, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(bar, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);

    s_bar.time = lv_label_create(bar);
    lv_obj_set_style_text_font(s_bar.time, &ds_font_28, 0);
    lv_obj_set_style_text_color(s_bar.time, lv_color_hex(DS_C_TEXT), 0);
    lv_label_set_text(s_bar.time, "");

    s_bar.date = lv_label_create(bar);
    lv_obj_add_style(s_bar.date, &ds_style_muted, 0);
    lv_obj_set_style_translate_y(s_bar.date, 2, 0);
    /* The date takes the free space; the longest dates are shortened with an ellipsis. */
    lv_obj_set_flex_grow(s_bar.date, 1);
    lv_label_set_long_mode(s_bar.date, LV_LABEL_LONG_MODE_DOTS);
    lv_label_set_text(s_bar.date, "");

    lv_obj_t *counters = plain_box(bar);
    lv_obj_set_size(counters, LV_SIZE_CONTENT, DS_UI_BAR_H);
    lv_obj_set_overflow_visible(counters, true);
    lv_obj_set_flex_flow(counters, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(counters, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(counters, DS_BAR_COUNTER_GAP, 0);
    s_bar.counters_box = counters;
    build_counters(k_fixed, DS_BAR__COUNT, DS_SCR_MACROS);

    divider(bar);

    s_bar.weather = plain_box(bar);
    lv_obj_set_size(s_bar.weather, LV_SIZE_CONTENT, DS_UI_BAR_H);
    lv_obj_set_flex_flow(s_bar.weather, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(s_bar.weather, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER,
                          LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(s_bar.weather, 2, 0);
    s_bar.weather_icon = lv_image_create(s_bar.weather);
    lv_image_set_src(s_bar.weather_icon, ds_weather_icon(-1, true, false));
    /* 64 px icon scaled to 32 px (256 = 100%). */
    lv_image_set_inner_align(s_bar.weather_icon, LV_IMAGE_ALIGN_CENTER);
    lv_image_set_scale(s_bar.weather_icon, 128);
    lv_obj_set_size(s_bar.weather_icon, 36, 36);
    s_bar.weather_temp = lv_label_create(s_bar.weather);
    lv_obj_set_style_text_font(s_bar.weather_temp, &ds_font_20, 0);
    lv_label_set_text(s_bar.weather_temp, "");
    lv_obj_set_hidden(s_bar.weather, true);

    divider(bar);

    s_bar.mic = lv_button_create(bar);
    lv_obj_set_size(s_bar.mic, DS_BAR_MIC, DS_BAR_MIC);
    lv_obj_set_style_radius(s_bar.mic, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_pad_all(s_bar.mic, 0, 0);
    lv_obj_set_style_shadow_width(s_bar.mic, 0, 0);
    lv_obj_set_style_bg_color(s_bar.mic, lv_color_hex(DS_C_BAR_BUTTON), 0);
    lv_obj_set_style_bg_grad_dir(s_bar.mic, LV_GRAD_DIR_NONE, 0);
    lv_obj_set_style_recolor_opa(s_bar.mic, LV_OPA_TRANSP, LV_STATE_DISABLED);
    lv_obj_set_style_opa(s_bar.mic, LV_OPA_50, LV_STATE_DISABLED);
    lv_obj_add_event_cb(s_bar.mic, on_mic_clicked, LV_EVENT_CLICKED, NULL);
    s_bar.mic_glyph = lv_label_create(s_bar.mic);
    lv_obj_set_style_text_font(s_bar.mic_glyph, &ds_icons_24, 0);
    lv_obj_set_style_text_color(s_bar.mic_glyph, lv_color_hex(DS_C_TEXT), 0);
    lv_label_set_text(s_bar.mic_glyph, DS_ICON_MIC);
    lv_obj_center(s_bar.mic_glyph);

    s_bar.dot = plain_box(bar);
    lv_obj_set_size(s_bar.dot, DS_BAR_DOT, DS_BAR_DOT);
    lv_obj_set_style_radius(s_bar.dot, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_opa(s_bar.dot, LV_OPA_COVER, 0);
    ds_bar_set_connected(false);
    return bar;
}

static void update_clock(const ds_model_t *m)
{
    const ds_clock_t *clock = ds_model_clock(m, "clock");
    if (clock != NULL && clock->time[0] != '\0') {
        lv_label_set_text(s_bar.time, clock->time);
    } else {
        char hhmm[6];
        ds_platform_local_hhmm(hhmm);
        lv_label_set_text(s_bar.time, hhmm);
    }
    char date[96];
    ds_ui_format_date(date, sizeof(date), clock);
    lv_label_set_text(s_bar.date, date);
}

static int round_temp(double t)
{
    return (int)(t >= 0.0 ? t + 0.5 : t - 0.5);
}

static void update_weather(const ds_model_t *m)
{
    ds_status_t st = ds_model_status(m, "weather");
    const ds_weather_t *w = ds_model_weather(m, "weather");
    bool show = w != NULL && (st == DS_ST_OK || st == DS_ST_STALE);
    lv_obj_set_hidden(s_bar.weather, !show);
    if (!show) {
        return;
    }
    lv_image_set_src(s_bar.weather_icon, ds_weather_icon(w->weather_code, w->is_day, false));
    lv_label_set_text_fmt(s_bar.weather_temp, "%d°", round_temp(w->temp_c));
}

static void update_counter(const ds_model_t *m, const ds_bar_entry_t *c)
{
    int32_t n;
    if (c->entry.kind == DS_LAYOUT_BAR_CHATS) {
        n = ds_chats_count(m); /* Chat also counts Discord (decision 11). */
    } else if (c->entry.kind == DS_LAYOUT_BAR_COUNTER) {
        n = ds_model_count(m, c->entry.topic);
    } else {
        n = ds_model_count(m, k_kinds[c->entry.kind].topic);
    }
    lv_obj_t *badge = c->badge;
    ds_badge_set(badge, n);
    if (n > 0) {
        /* A wide badge shifts left so as not to go under the next icon. */
        lv_obj_update_layout(badge);
        int32_t x = DS_BAR_BADGE_RIGHT - lv_obj_get_width(badge);
        lv_obj_set_x(badge, x < DS_BAR_BADGE_LEFT ? x : DS_BAR_BADGE_LEFT);
    }
    /* Without data (error, disabled, no state): dimmed icon. */
    lv_obj_set_style_opa(c->icon, n < 0 ? LV_OPA_40 : LV_OPA_COVER, 0);
}

/* Whether a change covers a counter's topics. */
static bool counter_changed(const ds_model_t *m, ds_slot_mask_t changed, const ds_layout_bar_t *e)
{
    if (e->kind == DS_LAYOUT_BAR_COUNTER) {
        return ds_model_changed(m, changed, e->topic);
    }
    return ds_model_changed(m, changed, k_kinds[e->kind].topic) ||
           (k_kinds[e->kind].also != NULL && ds_model_changed(m, changed, k_kinds[e->kind].also));
}

static void update_mic(const ds_model_t *m)
{
    const ds_mic_t *mic = ds_model_mic(m, "mic");
    bool muted = ds_model_status(m, "mic") == DS_ST_OK && mic != NULL && mic->muted;
    lv_obj_set_style_bg_color(s_bar.mic, lv_color_hex(muted ? DS_C_DANGER : DS_C_BAR_BUTTON), 0);
    lv_obj_set_style_text_color(s_bar.mic_glyph, muted ? lv_color_white() : lv_color_hex(DS_C_TEXT),
                                0);
    lv_label_set_text(s_bar.mic_glyph, muted ? DS_ICON_MIC_OFF : DS_ICON_MIC);
}

void ds_bar_update(const ds_model_t *m, ds_slot_mask_t changed)
{
    if (m == NULL) {
        return;
    }
    if (ds_model_changed(m, changed, "clock")) {
        update_clock(m);
    }
    if (ds_model_changed(m, changed, "weather")) {
        update_weather(m);
    }
    for (int c = 0; c < s_bar.n_counters; c++) {
        if (counter_changed(m, changed, &s_bar.counters[c].entry)) {
            update_counter(m, &s_bar.counters[c]);
        }
    }
    if (ds_model_changed(m, changed, "mic")) {
        update_mic(m);
    }
}

void ds_bar_set_connected(bool connected)
{
    lv_obj_set_style_bg_color(s_bar.dot, lv_color_hex(connected ? DS_C_OK : DS_C_DANGER), 0);
}

void ds_bar_set_layout(const ds_layout_t *l)
{
    if (s_bar.counters_box == NULL) {
        return;
    }
    if (l == NULL) {
        build_counters(NULL, 0, -1);
        return;
    }
    build_counters(l->bar, l->n_bar, l->macros_screen);
}

int ds_bar_counter_count(void)
{
    return s_bar.n_counters;
}

lv_obj_t *ds_bar_counter(int i)
{
    return i >= 0 && i < s_bar.n_counters ? s_bar.counters[i].box : NULL;
}

lv_obj_t *ds_bar_counter_badge(int i)
{
    return i >= 0 && i < s_bar.n_counters ? s_bar.counters[i].badge : NULL;
}

lv_obj_t *ds_bar_macros_button(void)
{
    return s_bar.macros;
}

lv_obj_t *ds_bar_mic_button(void)
{
    return s_bar.mic;
}
