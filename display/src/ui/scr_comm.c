/*
 * Communication screen: a 2×2 grid with the Poczta, Czaty, Messenger
 * and WhatsApp tiles.
 *
 * The "Czaty" tile joins the chat and discord topics (ds_chats_build, state rules
 * in ds_chats_view.h): rows of both sources from the newest message, with the
 * source icon; a Chat row opens the space (chat.open), a Discord row
 * brings up the app window (discord.open). The panel topic is chat, so
 * a long press refreshes chat.
 *
 * Tiles are created once; mail and conversation rows are rebuilt when
 * the topic changes (a row with a pending action cancels it when removed).
 * Tapping the Poczta or Czaty tile (outside a row) opens a window with the full
 * list, long-pressing the tile (also on a row) refreshes the topic.
 */
#include "scr_comm.h"

#include <stdio.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "cJSON.h"
#include "model/ds_text.h"
#include "ui/ds_chats_view.h"
#include "ui/ds_modal.h"
#include "ui/ds_theme.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"

/* Height of the bottom row (messengers). */
#define MSGR_H 84
/* Rows on a tile (the rest in the window). */
#define TILE_ROWS 4

typedef enum { MODAL_NONE, MODAL_MAIL, MODAL_CHAT } modal_kind_t;

typedef struct {
    ds_scr_panel_t panel;
    const char *app; /* messengers.open {app} */
    lv_obj_t *badge;
    lv_obj_t *stale;
    lv_obj_t *dot;
    lv_obj_t *status;
} msgr_t;

/* Screen state (part of the ds_ui singleton: objects on the Communication tile). */
static struct {
    lv_obj_t *tile;
    ds_scr_panel_t mail;
    ds_scr_header_t mail_head;
    lv_obj_t *mail_list;
    /* "Czaty" tile (panel topic chat, data from chat and discord). */
    ds_scr_panel_t chat;
    ds_scr_header_t chat_head;
    lv_obj_t *chat_list;
    /* List of the last rebuild of a tile or window (large for the stack). */
    ds_chats_t chats;
    msgr_t msgr[2];
    /* Window with the full list (valid until closed, see on_modal_close). */
    modal_kind_t modal;
    lv_obj_t *modal_note;
    lv_obj_t *modal_list;
} s_comm;

/* --- Helpers -------------------------------------------------------------------- */

/* Sender name from "First Last <address>"; without a name just the address. */
static void sender_name(char *out, size_t cap, const char *from)
{
    const char *lt = strstr(from, " <");
    if (lt != NULL && lt > from) {
        size_t n = (size_t)(lt - from);
        char buf[DS_STR_TEXT];
        if (n >= sizeof(buf)) {
            n = sizeof(buf) - 1;
        }
        memcpy(buf, from, n);
        buf[n] = '\0';
        /* Name in quotes: "Jan Kowalski" <address>. */
        if (n >= 2 && buf[0] == '"' && buf[n - 1] == '"') {
            buf[n - 1] = '\0';
            ds_text_copy(out, cap, buf + 1);
            return;
        }
        ds_text_copy(out, cap, buf);
        return;
    }
    if (from[0] == '<') {
        ds_text_copy(out, cap, from + 1);
        size_t len = strlen(out);
        if (len > 0 && out[len - 1] == '>') {
            out[len - 1] = '\0';
        }
        return;
    }
    ds_text_copy(out, cap, from);
}

static const char *account_label(const ds_model_t *m, const char *account_id)
{
    const ds_mail_t *mail = ds_model_mail(m, "mail");
    for (uint8_t i = 0; mail != NULL && i < mail->n_accounts; i++) {
        if (strcmp(mail->accounts[i].id, account_id) == 0) {
            return mail->accounts[i].label;
        }
    }
    return "";
}

/*
 * First line of a row: optional source icon (icon NULL: no icon),
 * main text and room for the right part (time, counter).
 */
static lv_obj_t *row_top(lv_obj_t *row, const char *icon, uint32_t icon_color, const char *text)
{
    lv_obj_t *top = ds_scr_box(row);
    lv_obj_set_width(top, LV_PCT(100));
    lv_obj_set_flex_flow(top, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(top, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(top, 8, 0);
    if (icon != NULL) {
        ds_scr_label(top, &ds_icons_24, icon_color, icon);
    }
    lv_obj_t *l = ds_scr_label(top, &ds_font_20, DS_C_TEXT, text);
    lv_obj_set_flex_grow(l, 1);
    ds_scr_one_line(l);
    return top;
}

static void cancel_children(lv_obj_t *list)
{
    if (list == NULL) {
        return;
    }
    uint32_t n = lv_obj_get_child_count(list);
    for (uint32_t i = 0; i < n; i++) {
        ds_scr_action_cancel(lv_obj_get_child(list, (int32_t)i));
    }
}

/* --- Row actions ------------------------------------------------------------------- */

static void on_modal_row_done(lv_obj_t *owner, const ds_action_result_t *res)
{
    (void)owner;
    if (ds_scr_check_result(res)) {
        ds_modal_close();
    }
}

/* A row in the window closes the window after opening, on a tile only the error. */
static ds_scr_done_fn done_for(lv_obj_t *row)
{
    return s_comm.modal_list != NULL && lv_obj_get_parent(row) == s_comm.modal_list
               ? on_modal_row_done
               : NULL;
}

static void on_mail_row(lv_event_t *e)
{
    lv_obj_t *row = lv_event_get_current_target(e);
    uint32_t i = (uint32_t)(uintptr_t)lv_event_get_user_data(e);
    const ds_model_t *m = ds_ui_model();
    const ds_mail_t *mail = m != NULL ? ds_model_mail(m, "mail") : NULL;
    if (mail == NULL || i >= mail->n_messages || mail->messages[i].id[0] == '\0') {
        return;
    }
    char *params = ds_scr_params1("id", mail->messages[i].id);
    ds_scr_action(row, DS_SCR_BUSY_DISABLE, "mail.open", params, done_for(row));
    cJSON_free(params);
}

static void on_chat_row(lv_event_t *e)
{
    lv_obj_t *row = lv_event_get_current_target(e);
    uint32_t i = (uint32_t)(uintptr_t)lv_event_get_user_data(e);
    const ds_model_t *m = ds_ui_model();
    const ds_chat_t *chat = m != NULL ? ds_model_chat(m, "chat") : NULL;
    if (chat == NULL || i >= chat->n_spaces || chat->spaces[i].id[0] == '\0') {
        return;
    }
    char *params = ds_scr_params1("id", chat->spaces[i].id);
    ds_scr_action(row, DS_SCR_BUSY_DISABLE, "chat.open", params, done_for(row));
    cJSON_free(params);
}

static void on_discord_row(lv_event_t *e)
{
    lv_obj_t *row = lv_event_get_current_target(e);
    uint32_t i = (uint32_t)(uintptr_t)lv_event_get_user_data(e);
    const ds_model_t *m = ds_ui_model();
    const ds_discord_t *discord = m != NULL ? ds_model_discord(m, "discord") : NULL;
    /* The conversation is gone or Discord disappeared from the bus: nothing to bring up. */
    if (discord == NULL || !discord->running || i >= discord->n_conversations) {
        return;
    }
    ds_scr_action(row, DS_SCR_BUSY_DISABLE, "discord.open", "{}", done_for(row));
}

/* --- Rows ------------------------------------------------------------------------- */

static void add_mail_row(lv_obj_t *list, const ds_model_t *m, uint32_t i, bool with_account)
{
    /* Called for an existing message only (fill_mail). */
    const ds_mail_message_t *msg = &ds_model_mail(m, "mail")->messages[i];
    lv_obj_t *row = ds_scr_action_row(list, msg->id[0] != '\0', on_mail_row, i);
    char name[DS_STR_TEXT];
    sender_name(name, sizeof(name), msg->from);
    lv_obj_t *top = row_top(row, NULL, 0, name);
    char hhmm[6];
    ds_scr_hhmm(m, msg->received_at, hhmm);
    const char *acc = with_account ? account_label(m, msg->account_id) : "";
    if (acc[0] != '\0') {
        char buf[DS_STR_NAME + 16];
        snprintf(buf, sizeof(buf), "%s · %s", acc, msg->received_at > 0 ? hhmm : "");
        ds_scr_label(top, &ds_font_16, DS_C_MUTED, buf);
    } else if (msg->received_at > 0) {
        ds_scr_label(top, &ds_font_16, DS_C_MUTED, hhmm);
    }
    ds_scr_label_dots(row, &ds_font_16, DS_C_MUTED, msg->subject);
}

/*
 * Content of a conversation row (Chat or Discord): source icon, name, pill
 * with the unread count in the source color and "sender: text" (just the text
 * without a sender or when the sender equals the conversation name).
 */
static void fill_conversation_row(lv_obj_t *row, const char *icon, uint32_t color,
                                  const char *name, int32_t unread, const ds_chat_last_t *last)
{
    lv_obj_t *top = row_top(row, icon, color, name);
    if (unread > 0) {
        char n[16];
        snprintf(n, sizeof(n), "%d", (int)unread);
        ds_scr_pill(top, n, color, DS_C_WHITE);
    }
    char buf[DS_STR_NAME + DS_STR_TEXT + 4];
    if (!last->present) {
        buf[0] = '\0';
    } else if (last->sender[0] == '\0' || strcmp(last->sender, name) == 0) {
        /* 1:1 conversation: the sender is the conversation name. */
        snprintf(buf, sizeof(buf), "%s", last->text);
    } else {
        snprintf(buf, sizeof(buf), "%s: %s", last->sender, last->text);
    }
    char text[DS_STR_TEXT];
    ds_text_copy(text, sizeof(text), buf);
    ds_scr_label_dots(row, &ds_font_16, DS_C_MUTED, text);
}

static void add_chat_row(lv_obj_t *list, const ds_model_t *m, uint32_t i)
{
    /* Rows from ds_chats_build: only for a topic with data. */
    const ds_chat_space_t *sp = &ds_model_chat(m, "chat")->spaces[i];
    lv_obj_t *row = ds_scr_action_row(list, sp->id[0] != '\0', on_chat_row, i);
    fill_conversation_row(row, DS_ICON_CHAT, DS_C_CHAT, sp->name, sp->unread, &sp->last);
}

static void add_discord_row(lv_obj_t *list, const ds_model_t *m, uint32_t i)
{
    const ds_discord_conversation_t *c = &ds_model_discord(m, "discord")->conversations[i];
    lv_obj_t *row = ds_scr_action_row(list, true, on_discord_row, i);
    fill_conversation_row(row, DS_ICON_DISCORD, DS_C_DISCORD, c->name, c->unread, &c->last);
}

static void fill_mail(lv_obj_t *list, const ds_model_t *m, uint32_t max, bool with_account)
{
    int32_t y = ds_scr_list_begin(list);
    const ds_mail_t *mail = ds_model_mail(m, "mail");
    uint32_t n = mail == NULL ? 0 : mail->n_messages < max ? mail->n_messages : max;
    for (uint32_t i = 0; i < n; i++) {
        add_mail_row(list, m, i, with_account);
    }
    if (n == 0) {
        ds_scr_empty(list, DS_ICON_DONE, "Brak nowych wiadomości");
    }
    ds_scr_list_end(list, y);
}

/* First max rows of s_comm.chats (result of ds_chats_build for the same m). */
static void fill_chats(lv_obj_t *list, const ds_model_t *m, uint32_t max)
{
    int32_t y = ds_scr_list_begin(list);
    const ds_chats_t *c = &s_comm.chats;
    uint32_t shown = c->n_rows < max ? c->n_rows : max;
    for (uint32_t i = 0; i < shown; i++) {
        const ds_chats_row_t *r = &c->rows[i];
        if (r->source == DS_CHATS_DISCORD) {
            add_discord_row(list, m, r->index);
        } else {
            add_chat_row(list, m, r->index);
        }
    }
    if (shown == 0) {
        ds_scr_empty(list, DS_ICON_DONE, "Brak nieprzeczytanych");
    }
    ds_scr_list_end(list, y);
}

/* --- Window with the full list -------------------------------------------------------- */

static void on_modal_close(void *user)
{
    (void)user;
    /* The window content is already invalid: row action results will not reach it. */
    cancel_children(s_comm.modal_list);
    s_comm.modal_list = NULL;
    s_comm.modal_note = NULL;
    s_comm.modal = MODAL_NONE;
}

static void fill_modal(const ds_model_t *m)
{
    /* Message topic for stale data and the view (Czaty: from both sources). */
    ds_topic_t t = DS_T_MAIL;
    ds_topic_view_t view = DS_VIEW_EMPTY;
    if (s_comm.modal == MODAL_MAIL) {
        view = ds_ui_topic_view(m, t);
    } else {
        ds_chats_build(m, false, &s_comm.chats);
        t = s_comm.chats.card_topic;
        view = s_comm.chats.view;
    }
    /* The window content scrolls (the list's parent): the position stays after a rebuild. */
    lv_obj_t *content = lv_obj_get_parent(s_comm.modal_list);
    int32_t y = lv_obj_get_scroll_y(content);
    /* Stale data: the source's error message above the list (disappears on return to ok). */
    lv_obj_clean(s_comm.modal_note);
    bool stale = view == DS_VIEW_STALE;
    lv_obj_set_hidden(s_comm.modal_note, !stale);
    if (stale) {
        const ds_topic_meta_t *meta = ds_model_meta(m, ds_topic_name(t));
        const char *msg = meta->error[0] != '\0' ? meta->error : "Brak szczegółów";
        ds_scr_note(s_comm.modal_note, DS_ICON_HISTORY, "Dane nieaktualne", msg);
    }
    if (s_comm.modal == MODAL_MAIL) {
        fill_mail(s_comm.modal_list, m, DS_MAX_ITEMS, true);
    } else {
        fill_chats(s_comm.modal_list, m, s_comm.chats.n_rows);
    }
    ds_scr_list_end(content, y);
}

static void open_modal(modal_kind_t kind)
{
    const ds_model_t *m = ds_ui_model();
    ds_topic_view_t view = DS_VIEW_EMPTY;
    if (kind == MODAL_MAIL) {
        view = ds_ui_topic_view(m, DS_T_MAIL);
    } else {
        ds_chats_build(m, false, &s_comm.chats);
        view = s_comm.chats.view;
    }
    if (view != DS_VIEW_DATA && view != DS_VIEW_STALE) {
        return;
    }
    lv_obj_t *content = ds_modal_open(kind == MODAL_MAIL ? "Poczta" : "Czaty");
    if (content == NULL) {
        return;
    }
    ds_modal_set_on_close(on_modal_close, NULL);
    s_comm.modal = kind;
    lv_obj_t *note = ds_scr_box(content);
    lv_obj_set_size(note, LV_PCT(100), LV_SIZE_CONTENT);
    s_comm.modal_note = note;
    lv_obj_t *list = ds_scr_box(content);
    lv_obj_set_size(list, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(list, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(list, 2, 0);
    s_comm.modal_list = list;
    fill_modal(m);
}

static void on_card_clicked(lv_event_t *e)
{
    /* Only a tap on the tile itself (rows handle themselves). */
    if (lv_event_get_target(e) != lv_event_get_current_target(e)) {
        return;
    }
    open_modal((modal_kind_t)(uintptr_t)lv_event_get_user_data(e));
}

/* --- Messengers ----------------------------------------------------------------------- */

static void on_msgr_clicked(lv_event_t *e)
{
    msgr_t *x = lv_event_get_user_data(e);
    char *params = ds_scr_params1("app", x->app);
    ds_scr_action(x->panel.card, DS_SCR_BUSY_DISABLE, "messengers.open", params, NULL);
    cJSON_free(params);
}

static void create_msgr(msgr_t *x, lv_obj_t *parent, const char *name, const char *app,
                        const char *icon_glyph, uint32_t color)
{
    ds_scr_panel_create(&x->panel, parent, DS_T_MESSENGERS, name);
    x->app = app;
    lv_obj_t *card = x->panel.card;
    lv_obj_set_flex_flow(card, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(card, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(card, 14, 0);
    lv_obj_set_style_pad_hor(card, 16, 0);
    lv_obj_set_style_opa(card, LV_OPA_60, LV_STATE_DISABLED);
    lv_obj_set_style_bg_color(card, lv_color_hex(DS_C_PRESSED), LV_STATE_PRESSED);
    lv_obj_add_event_cb(card, on_msgr_clicked, LV_EVENT_SHORT_CLICKED, x);

    lv_obj_t *icon = ds_source_icon_create(card, icon_glyph, color, 48);
    x->badge = ds_badge_create(icon);
    lv_obj_align(x->badge, LV_ALIGN_TOP_RIGHT, 12, -10);

    lv_obj_t *col = ds_scr_box(card);
    lv_obj_set_flex_grow(col, 1);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(col, 2, 0);
    lv_obj_t *title = ds_scr_box(col);
    lv_obj_set_flex_flow(title, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(title, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(title, 8, 0);
    ds_scr_label(title, &ds_font_20, DS_C_TEXT, name);
    x->stale = ds_stale_mark_create(title);
    lv_obj_set_hidden(x->stale, true);
    lv_obj_t *st = ds_scr_box(col);
    lv_obj_set_flex_flow(st, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(st, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(st, 6, 0);
    x->dot = ds_scr_box(st);
    lv_obj_set_size(x->dot, 8, 8);
    lv_obj_set_style_radius(x->dot, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_opa(x->dot, LV_OPA_COVER, 0);
    x->status = ds_scr_label(st, &ds_font_16, DS_C_MUTED, "");

    ds_scr_label(card, &ds_icons_24, DS_C_MUTED, DS_ICON_OPEN);
}

static void update_msgr(msgr_t *x, const ds_model_t *m, const ds_messenger_app_t *a)
{
    ds_topic_view_t view = ds_scr_panel_update(&x->panel, m);
    bool data = a != NULL && (view == DS_VIEW_DATA || view == DS_VIEW_STALE);
    lv_obj_set_hidden(x->stale, view != DS_VIEW_STALE);
    ds_badge_set(x->badge, data ? a->unread : 0);
    if (!data) {
        lv_label_set_text(x->status, "");
        lv_obj_set_hidden(x->dot, true);
        return;
    }
    lv_obj_set_hidden(x->dot, false);
    lv_obj_set_style_bg_color(x->dot, lv_color_hex(a->open ? DS_C_OK : DS_C_PAST), 0);
    lv_label_set_text(x->status, a->open ? "otwarty" : "zamknięty");
}

/* --- Build and update ------------------------------------------------------------------ */

static lv_obj_t *create_list_tile(ds_scr_panel_t *p, ds_scr_header_t *h, lv_obj_t *parent,
                                  ds_topic_t t, const char *title, const char *icon,
                                  uint32_t color, modal_kind_t kind)
{
    ds_scr_panel_create(p, parent, t, title);
    lv_obj_add_event_cb(p->card, on_card_clicked, LV_EVENT_SHORT_CLICKED, (void *)(uintptr_t)kind);
    lv_obj_set_style_pad_row(p->card, 6, 0);
    ds_scr_header_create(h, p->card, icon, color, title);
    /* Arrow: a tap on the tile opens the full list. */
    ds_scr_label(h->box, &ds_icons_24, DS_C_MUTED, DS_ICON_CHEVRON);
    lv_obj_t *list = ds_scr_list(p->card);
    lv_obj_set_event_bubble(list, true);
    return list;
}

static void on_grid_delete(lv_event_t *e)
{
    (void)e;
    s_comm.tile = NULL;
}

static void create(lv_obj_t *tile)
{
    memset(&s_comm, 0, sizeof(s_comm));
    s_comm.tile = tile;
    lv_obj_set_scrollable(tile, false);

    static const int32_t cols[] = {LV_GRID_FR(1), LV_GRID_FR(1), LV_GRID_TEMPLATE_LAST};
    static const int32_t rows[] = {LV_GRID_FR(1), MSGR_H, LV_GRID_TEMPLATE_LAST};
    lv_obj_t *grid = ds_scr_box(tile);
    lv_obj_set_size(grid, LV_PCT(100), LV_PCT(100));
    lv_obj_set_overflow_visible(grid, true);
    lv_obj_set_style_pad_all(grid, DS_SCR_PAD, 0);
    lv_obj_set_style_pad_column(grid, DS_SCR_GAP, 0);
    lv_obj_set_style_pad_row(grid, DS_SCR_GAP, 0);
    lv_obj_set_grid_dsc_array(grid, cols, rows);
    lv_obj_set_layout(grid, LV_LAYOUT_GRID);
    lv_obj_add_event_cb(grid, on_grid_delete, LV_EVENT_DELETE, NULL);

    s_comm.mail_list = create_list_tile(&s_comm.mail, &s_comm.mail_head, grid, DS_T_MAIL, "Poczta",
                                        DS_ICON_MAIL, DS_C_MAIL, MODAL_MAIL);
    /* Czaty: neutral icon, because the tile has two sources (decision 10). */
    s_comm.chat_list = create_list_tile(&s_comm.chat, &s_comm.chat_head, grid, DS_T_CHAT, "Czaty",
                                        DS_ICON_CHAT, DS_C_MUTED, MODAL_CHAT);
    create_msgr(&s_comm.msgr[0], grid, "Messenger", "messenger", DS_ICON_MESSENGER,
                DS_C_MESSENGER);
    create_msgr(&s_comm.msgr[1], grid, "WhatsApp", "whatsapp", DS_ICON_WHATSAPP, DS_C_WHATSAPP);

    lv_obj_t *slots[] = {s_comm.mail.slot, s_comm.chat.slot, s_comm.msgr[0].panel.slot,
                         s_comm.msgr[1].panel.slot};
    for (int i = 0; i < 4; i++) {
        lv_obj_set_grid_cell(slots[i], LV_GRID_ALIGN_STRETCH, i % 2, 1, LV_GRID_ALIGN_STRETCH,
                             i / 2, 1);
    }
}

static void update_mail(const ds_model_t *m)
{
    ds_topic_view_t view = ds_scr_panel_update(&s_comm.mail, m);
    const ds_mail_t *mail = ds_model_mail(m, "mail");
    ds_scr_header_set(&s_comm.mail_head, view, mail != NULL ? mail->unread_total : 0);
    bool data = view == DS_VIEW_DATA || view == DS_VIEW_STALE;
    if (data) {
        fill_mail(s_comm.mail_list, m, TILE_ROWS, false);
    } else {
        lv_obj_clean(s_comm.mail_list);
    }
    if (s_comm.modal == MODAL_MAIL) {
        if (data) {
            fill_modal(m);
        } else {
            ds_modal_close();
        }
    }
}

static void update_chats(const ds_model_t *m)
{
    ds_chats_t *c = &s_comm.chats;
    ds_chats_build(m, true, c);
    ds_scr_panel_show(&s_comm.chat, m, c->view, c->card_topic);
    ds_scr_header_set(&s_comm.chat_head, c->view, c->unread);
    bool data = c->view == DS_VIEW_DATA || c->view == DS_VIEW_STALE;
    if (data) {
        fill_chats(s_comm.chat_list, m, TILE_ROWS);
    } else {
        lv_obj_clean(s_comm.chat_list);
    }
    if (s_comm.modal == MODAL_CHAT) {
        if (data) {
            fill_modal(m);
        } else {
            ds_modal_close();
        }
    }
}

static void update(const ds_model_t *m, ds_slot_mask_t changed)
{
    if (s_comm.tile == NULL || m == NULL) {
        return;
    }
    if (ds_model_changed(m, changed, "mail")) {
        update_mail(m);
    }
    if (ds_model_changed(m, changed, "chat") || ds_model_changed(m, changed, "discord")) {
        update_chats(m);
    }
    if (ds_model_changed(m, changed, "messengers")) {
        const ds_messengers_t *ms = ds_model_messengers(m, "messengers");
        update_msgr(&s_comm.msgr[0], m, ms != NULL ? &ms->messenger : NULL);
        update_msgr(&s_comm.msgr[1], m, ms != NULL ? &ms->whatsapp : NULL);
    }
}

static const char *const k_topics[] = {"mail", "chat", "discord", "messengers", NULL};

static const ds_screen_ops_t k_ops = {
    create,
    update,
    k_topics,
};

const ds_screen_ops_t *ds_scr_comm_ops(void)
{
    return &k_ops;
}
