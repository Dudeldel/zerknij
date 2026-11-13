#include "ui/w_chats.h"

#include <stdio.h>
#include <stdlib.h>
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
#include "ui/w_comm_util.h"

/* State of one chats widget. */
typedef struct {
    ds_scr_panel_t panel;
    ds_scr_header_t head;
    lv_obj_t *list;
    uint32_t rows; /* rows built on the card */
    /* List of the last rebuild of the card or the window (large: on the heap). */
    ds_chats_t chats;
    /* The window with the full list (valid until it closes, see on_modal_close). */
    lv_obj_t *modal_note;
    lv_obj_t *modal_list;
} chats_t;

/* --- Row actions ------------------------------------------------------------------------ */

/* user: row index, with DS_WC_MODAL_ROW in the window's list. */
static void decode_user(lv_event_t *e, uint32_t *index, bool *in_modal)
{
    uintptr_t user = (uintptr_t)lv_event_get_user_data(e);
    *index = (uint32_t)(user & ~(uintptr_t)DS_WC_MODAL_ROW);
    *in_modal = (user & DS_WC_MODAL_ROW) != 0;
}

static void on_chat_row(lv_event_t *e)
{
    lv_obj_t *row = lv_event_get_current_target(e);
    uint32_t i;
    bool in_modal;
    decode_user(e, &i, &in_modal);
    const ds_model_t *m = ds_ui_model();
    const ds_chat_t *chat = m != NULL ? ds_model_chat(m, "chat") : NULL;
    if (chat == NULL || i >= chat->n_spaces || chat->spaces[i].id[0] == '\0') {
        return;
    }
    char *params = ds_scr_params1("id", chat->spaces[i].id);
    ds_scr_action(row, DS_SCR_BUSY_DISABLE, "chat.open", params,
                  in_modal ? ds_wc_modal_row_done : NULL);
    cJSON_free(params);
}

static void on_discord_row(lv_event_t *e)
{
    lv_obj_t *row = lv_event_get_current_target(e);
    uint32_t i;
    bool in_modal;
    decode_user(e, &i, &in_modal);
    const ds_model_t *m = ds_ui_model();
    const ds_discord_t *discord = m != NULL ? ds_model_discord(m, "discord") : NULL;
    /* The conversation is gone or Discord disappeared from the bus: nothing to bring up. */
    if (discord == NULL || !discord->running || i >= discord->n_conversations) {
        return;
    }
    ds_scr_action(row, DS_SCR_BUSY_DISABLE, "discord.open", "{}",
                  in_modal ? ds_wc_modal_row_done : NULL);
}

/* --- Rows ------------------------------------------------------------------------------- */

/*
 * Content of a conversation row (Chat or Discord): source icon, name, pill with the unread
 * count in the source color and "sender: text" (just the text without a sender or when the
 * sender equals the conversation name).
 */
static void fill_conversation_row(lv_obj_t *row, const char *icon, uint32_t color,
                                  const char *name, int32_t unread, const ds_chat_last_t *last)
{
    lv_obj_t *top = ds_wc_row_top(row, icon, color, name);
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

static void add_chat_row(lv_obj_t *list, const ds_model_t *m, uint32_t i, uint32_t flag)
{
    /* Rows from ds_chats_build: only for a topic with data. */
    const ds_chat_space_t *sp = &ds_model_chat(m, "chat")->spaces[i];
    lv_obj_t *row = ds_scr_action_row(list, sp->id[0] != '\0', on_chat_row, i | flag);
    fill_conversation_row(row, DS_ICON_CHAT, DS_C_CHAT, sp->name, sp->unread, &sp->last);
}

static void add_discord_row(lv_obj_t *list, const ds_model_t *m, uint32_t i, uint32_t flag)
{
    const ds_discord_conversation_t *c = &ds_model_discord(m, "discord")->conversations[i];
    lv_obj_t *row = ds_scr_action_row(list, true, on_discord_row, i | flag);
    fill_conversation_row(row, DS_ICON_DISCORD, DS_C_DISCORD, c->name, c->unread, &c->last);
}

/* First max rows of w->chats (the result of ds_chats_build for the same m). */
static void fill_chats(chats_t *w, lv_obj_t *list, const ds_model_t *m, uint32_t max,
                       bool in_modal)
{
    uint32_t flag = in_modal ? DS_WC_MODAL_ROW : 0u;
    int32_t y = ds_scr_list_begin(list);
    const ds_chats_t *c = &w->chats;
    uint32_t shown = c->n_rows < max ? c->n_rows : max;
    for (uint32_t i = 0; i < shown; i++) {
        const ds_chats_row_t *r = &c->rows[i];
        if (r->source == DS_CHATS_DISCORD) {
            add_discord_row(list, m, r->index, flag);
        } else {
            add_chat_row(list, m, r->index, flag);
        }
    }
    if (shown == 0) {
        ds_scr_empty(list, DS_ICON_DONE, "Brak nieprzeczytanych");
    }
    ds_scr_list_end(list, y);
}

/* --- Window with the full list ---------------------------------------------------------- */

static void on_modal_close(void *user)
{
    chats_t *w = user;
    /* The window content is already invalid: row action results will not reach it. */
    ds_wc_cancel_children(w->modal_list);
    w->modal_list = NULL;
    w->modal_note = NULL;
}

static void fill_modal(chats_t *w, const ds_model_t *m)
{
    ds_chats_build(m, false, &w->chats);
    /* The window content scrolls (the list's parent): the position stays after a rebuild. */
    lv_obj_t *content = lv_obj_get_parent(w->modal_list);
    int32_t y = lv_obj_get_scroll_y(content);
    ds_wc_modal_note(w->modal_note, m, w->chats.card_topic, w->chats.view == DS_VIEW_STALE);
    fill_chats(w, w->modal_list, m, w->chats.n_rows, true);
    ds_scr_list_end(content, y);
}

static void open_modal(chats_t *w)
{
    const ds_model_t *m = ds_ui_model();
    ds_chats_build(m, false, &w->chats);
    if (w->chats.view != DS_VIEW_DATA && w->chats.view != DS_VIEW_STALE) {
        return;
    }
    lv_obj_t *note = NULL;
    lv_obj_t *list = NULL;
    if (ds_wc_modal_open("Czaty", &note, &list) == NULL) {
        return;
    }
    ds_modal_set_on_close(on_modal_close, w);
    w->modal_note = note;
    w->modal_list = list;
    fill_modal(w, m);
}

static void on_card_clicked(lv_event_t *e)
{
    /* Only a tap on the card itself (rows handle themselves). */
    if (lv_event_get_target(e) != lv_event_get_current_target(e)) {
        return;
    }
    open_modal(lv_event_get_user_data(e));
}

/* The card goes before the state: an open window must not call into it afterwards. */
static void on_card_delete(lv_event_t *e)
{
    chats_t *w = lv_event_get_user_data(e);
    if (w->modal_list != NULL) {
        ds_modal_set_on_close(NULL, NULL);
        w->modal_list = NULL;
        w->modal_note = NULL;
    }
}

/* --- Widget ------------------------------------------------------------------------------- */

static void *create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    chats_t *w = calloc(1, sizeof(*w));
    if (w == NULL) {
        return NULL;
    }
    w->rows = ds_wc_tile_rows(ds_wc_box_height(l, cfg));
    ds_scr_panel_create(&w->panel, parent, DS_T_CHAT, "Czaty");
    ds_wc_panel_fill(&w->panel);
    lv_obj_t *card = w->panel.card;
    lv_obj_add_event_cb(card, on_card_clicked, LV_EVENT_SHORT_CLICKED, w);
    lv_obj_add_event_cb(card, on_card_delete, LV_EVENT_DELETE, w);
    lv_obj_set_style_pad_row(card, 6, 0);
    /* Neutral icon, because the card has two sources. */
    ds_scr_header_create(&w->head, card, DS_ICON_CHAT, DS_C_MUTED, "Czaty");
    /* Arrow: a tap on the card opens the full list. */
    ds_scr_label(w->head.box, &ds_icons_24, DS_C_MUTED, DS_ICON_CHEVRON);
    w->list = ds_scr_list(card);
    lv_obj_set_event_bubble(w->list, true);
    return w;
}

static void update(void *state, const ds_model_t *m, ds_slot_mask_t changed)
{
    chats_t *w = state;
    (void)changed;
    if (w == NULL || m == NULL) {
        return;
    }
    ds_chats_t *c = &w->chats;
    ds_chats_build(m, true, c);
    ds_scr_panel_show(&w->panel, m, c->view, c->card_topic);
    ds_scr_header_set(&w->head, c->view, c->unread);
    bool data = c->view == DS_VIEW_DATA || c->view == DS_VIEW_STALE;
    if (data) {
        fill_chats(w, w->list, m, w->rows, false);
    } else {
        lv_obj_clean(w->list);
    }
    if (w->modal_list != NULL) {
        if (data) {
            fill_modal(w, m);
        } else {
            ds_modal_close();
        }
    }
}

static void destroy(void *state)
{
    free(state);
}

static const ds_widget_type_t k_type = {"chats", 3, 2, create, update, destroy, NULL};

const ds_widget_type_t *ds_w_chats_type(void)
{
    return &k_type;
}
