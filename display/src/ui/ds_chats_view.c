/* Kafel „Czaty”: wspólna lista i licznik paska (opis w ds_chats_view.h). */
#include "ui/ds_chats_view.h"

#include <string.h>

/* Źródło ma dane: widok DATA albo STALE. */
static bool has_data(const ds_model_t *m, ds_topic_t t)
{
    ds_topic_view_t v = ds_ui_topic_view(m, t);
    return v == DS_VIEW_DATA || v == DS_VIEW_STALE;
}

/*
 * Discord ma dane tylko przy running: zamknięty Discord nie zastępuje karty
 * błędu Chatu ani nie rozjaśnia ikony paska (decyzja 2026-10-07).
 */
static bool discord_has_data(const ds_model_t *m)
{
    return has_data(m, DS_T_DISCORD) && m->discord.running;
}

/* Temat z komunikatem przy danych innego źródła: stale albo error. */
static bool is_flagged(const ds_model_t *m, ds_topic_t t)
{
    ds_status_t st = m->meta[t].status;
    return st == DS_ST_STALE || st == DS_ST_ERROR;
}

static int64_t sum_clamped(int64_t a, int64_t b)
{
    int64_t s = (a < 0 ? 0 : a) + (b < 0 ? 0 : b);
    return s > INT32_MAX ? INT32_MAX : s;
}

static void add_row(ds_chats_t *out, ds_chats_source_t source, uint8_t index, int64_t at)
{
    if (out->n_rows >= sizeof(out->rows) / sizeof(out->rows[0])) {
        return;
    }
    ds_chats_row_t *r = &out->rows[out->n_rows++];
    r->source = source;
    r->index = index;
    r->at = at;
}

/*
 * Sortowanie stabilne od największego at (wstawianie, najwyżej 40 wierszy):
 * wiersze Chatu dodane przed Discordem zostają przed nim przy równym at.
 */
static void sort_rows(ds_chats_t *out)
{
    for (uint8_t i = 1; i < out->n_rows; i++) {
        ds_chats_row_t r = out->rows[i];
        uint8_t j = i;
        while (j > 0 && out->rows[j - 1].at < r.at) {
            out->rows[j] = out->rows[j - 1];
            j--;
        }
        out->rows[j] = r;
    }
}

void ds_chats_build(const ds_model_t *m, bool unread_only, ds_chats_t *out)
{
    if (out == NULL) {
        return;
    }
    memset(out, 0, sizeof(*out));
    out->view = DS_VIEW_EMPTY;
    out->card_topic = DS_T_CHAT;
    if (m == NULL) {
        return;
    }

    bool chat = has_data(m, DS_T_CHAT);
    bool discord = discord_has_data(m);

    if (!chat && !discord) {
        if (m->meta[DS_T_CHAT].status == DS_ST_ERROR) {
            out->view = DS_VIEW_UNAVAILABLE;
        } else if (m->meta[DS_T_DISCORD].status == DS_ST_ERROR) {
            out->view = DS_VIEW_UNAVAILABLE;
            out->card_topic = DS_T_DISCORD;
        } else if (m->meta[DS_T_CHAT].status == DS_ST_DISABLED) {
            out->view = DS_VIEW_UNAVAILABLE;
        }
        return;
    }

    out->view = DS_VIEW_DATA;
    if (is_flagged(m, DS_T_CHAT)) {
        out->view = DS_VIEW_STALE;
    } else if (is_flagged(m, DS_T_DISCORD)) {
        out->view = DS_VIEW_STALE;
        out->card_topic = DS_T_DISCORD;
    }

    int64_t unread = 0;
    if (chat) {
        unread = sum_clamped(unread, m->chat.unread_total);
        uint8_t n = m->chat.n_spaces > DS_MAX_ITEMS ? DS_MAX_ITEMS : m->chat.n_spaces;
        for (uint8_t i = 0; i < n; i++) {
            const ds_chat_space_t *s = &m->chat.spaces[i];
            if (!unread_only || s->unread > 0) {
                add_row(out, DS_CHATS_CHAT, i, s->last.present ? s->last.at : 0);
            }
        }
    }
    if (discord) {
        unread = sum_clamped(unread, m->discord.unread);
        uint8_t n = m->discord.n_conversations > DS_MAX_ITEMS ? DS_MAX_ITEMS
                                                               : m->discord.n_conversations;
        for (uint8_t i = 0; i < n; i++) {
            const ds_discord_conversation_t *c = &m->discord.conversations[i];
            if (!unread_only || c->unread > 0) {
                add_row(out, DS_CHATS_DISCORD, i, c->last.present ? c->last.at : 0);
            }
        }
    }
    out->unread = (int32_t)unread;
    sort_rows(out);
}

int32_t ds_chats_count(const ds_model_t *m)
{
    if (m == NULL) {
        return -1;
    }
    int32_t chat = ds_model_count(m, DS_T_CHAT);
    int32_t discord = ds_model_count(m, DS_T_DISCORD);
    /* Discord z danymi, ale bez running: jak bez danych (-1). */
    ds_status_t st = m->meta[DS_T_DISCORD].status;
    if ((st == DS_ST_OK || st == DS_ST_STALE) && !m->discord.running) {
        discord = -1;
    }
    if (chat < 0 && discord < 0) {
        return -1;
    }
    return (int32_t)sum_clamped(chat, discord);
}
