#include "ui/w_mail.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "cJSON.h"
#include "model/ds_text.h"
#include "ui/ds_modal.h"
#include "ui/ds_theme.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"
#include "ui/w_comm_util.h"

/* State of one mail widget. */
typedef struct {
    ds_scr_panel_t panel;
    ds_scr_header_t head;
    lv_obj_t *list;
    uint32_t rows; /* rows built on the card */
    /* The window with the full list (valid until it closes, see on_modal_close). */
    lv_obj_t *modal_note;
    lv_obj_t *modal_list;
} mail_t;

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

/* A row opens the message; no widget state (the model is the UI's last one). */
static void on_mail_row(lv_event_t *e)
{
    lv_obj_t *row = lv_event_get_current_target(e);
    uintptr_t user = (uintptr_t)lv_event_get_user_data(e);
    uint32_t i = (uint32_t)(user & ~(uintptr_t)DS_WC_MODAL_ROW);
    bool in_modal = (user & DS_WC_MODAL_ROW) != 0;
    const ds_model_t *m = ds_ui_model();
    const ds_mail_t *mail = m != NULL ? ds_model_mail(m, "mail") : NULL;
    if (mail == NULL || i >= mail->n_messages || mail->messages[i].id[0] == '\0') {
        return;
    }
    char *params = ds_scr_params1("id", mail->messages[i].id);
    ds_scr_action(row, DS_SCR_BUSY_DISABLE, "mail.open", params,
                  in_modal ? ds_wc_modal_row_done : NULL);
    cJSON_free(params);
}

static void add_mail_row(lv_obj_t *list, const ds_model_t *m, uint32_t i, bool with_account)
{
    /* Called for an existing message only (fill_mail). */
    const ds_mail_message_t *msg = &ds_model_mail(m, "mail")->messages[i];
    uint32_t user = i | (with_account ? DS_WC_MODAL_ROW : 0u);
    lv_obj_t *row = ds_scr_action_row(list, msg->id[0] != '\0', on_mail_row, user);
    char name[DS_STR_TEXT];
    sender_name(name, sizeof(name), msg->from);
    lv_obj_t *top = ds_wc_row_top(row, NULL, 0, name);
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

/* with_account marks the window's list: account labels and rows that close the window. */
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

/* --- Window with the full list ------------------------------------------------------- */

static void on_modal_close(void *user)
{
    mail_t *w = user;
    /* The window content is already invalid: row action results will not reach it. */
    ds_wc_cancel_children(w->modal_list);
    w->modal_list = NULL;
    w->modal_note = NULL;
}

static void fill_modal(mail_t *w, const ds_model_t *m)
{
    /* The window content scrolls (the list's parent): the position stays after a rebuild. */
    lv_obj_t *content = lv_obj_get_parent(w->modal_list);
    int32_t y = lv_obj_get_scroll_y(content);
    ds_wc_modal_note(w->modal_note, m, DS_T_MAIL, ds_ui_topic_view(m, DS_T_MAIL) == DS_VIEW_STALE);
    fill_mail(w->modal_list, m, DS_MAX_ITEMS, true);
    ds_scr_list_end(content, y);
}

static void open_modal(mail_t *w)
{
    const ds_model_t *m = ds_ui_model();
    ds_topic_view_t view = ds_ui_topic_view(m, DS_T_MAIL);
    if (view != DS_VIEW_DATA && view != DS_VIEW_STALE) {
        return;
    }
    lv_obj_t *note = NULL;
    lv_obj_t *list = NULL;
    if (ds_wc_modal_open("Poczta", &note, &list) == NULL) {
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
    mail_t *w = lv_event_get_user_data(e);
    if (w->modal_list != NULL) {
        ds_modal_set_on_close(NULL, NULL);
        w->modal_list = NULL;
        w->modal_note = NULL;
    }
}

/* --- Widget ------------------------------------------------------------------------------ */

static void *create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    mail_t *w = calloc(1, sizeof(*w));
    if (w == NULL) {
        return NULL;
    }
    w->rows = ds_wc_tile_rows(ds_wc_box_height(l, cfg));
    ds_scr_panel_create(&w->panel, parent, DS_T_MAIL, "Poczta");
    ds_wc_panel_fill(&w->panel);
    lv_obj_t *card = w->panel.card;
    lv_obj_add_event_cb(card, on_card_clicked, LV_EVENT_SHORT_CLICKED, w);
    lv_obj_add_event_cb(card, on_card_delete, LV_EVENT_DELETE, w);
    lv_obj_set_style_pad_row(card, 6, 0);
    ds_scr_header_create(&w->head, card, DS_ICON_MAIL, DS_C_MAIL, "Poczta");
    /* Arrow: a tap on the card opens the full list. */
    ds_scr_label(w->head.box, &ds_icons_24, DS_C_MUTED, DS_ICON_CHEVRON);
    w->list = ds_scr_list(card);
    lv_obj_set_event_bubble(w->list, true);
    return w;
}

static void update(void *state, const ds_model_t *m, ds_slot_mask_t changed)
{
    mail_t *w = state;
    (void)changed;
    if (w == NULL || m == NULL) {
        return;
    }
    ds_topic_view_t view = ds_scr_panel_update(&w->panel, m);
    const ds_mail_t *mail = ds_model_mail(m, "mail");
    ds_scr_header_set(&w->head, view, mail != NULL ? mail->unread_total : 0);
    bool data = view == DS_VIEW_DATA || view == DS_VIEW_STALE;
    if (data) {
        fill_mail(w->list, m, w->rows, false);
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

static const ds_widget_type_t k_type = {"mail", 3, 2, create, update, destroy, NULL};

const ds_widget_type_t *ds_w_mail_type(void)
{
    return &k_type;
}
