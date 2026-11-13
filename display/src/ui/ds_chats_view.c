/* "Czaty" tile: shared list and bar counter (description in ds_chats_view.h). */
#include "ui/ds_chats_view.h"

#include <string.h>

/* A source has data: view DATA or STALE. */
static bool has_data(const ds_model_t *m, ds_topic_t t)
{
    ds_topic_view_t v = ds_ui_topic_view(m, t);
    return v == DS_VIEW_DATA || v == DS_VIEW_STALE;
}

/*
 * Discord has data only when running: a closed Discord replaces neither the Chat error
 * card nor brightens the bar icon (decision 2026-10-07).
 */
static bool discord_has_data(const ds_model_t *m)
{
    const ds_discord_t *d = ds_model_discord(m, "discord");
    return has_data(m, DS_T_DISCORD) && d != NULL && d->running;
}

/* Topic with a message alongside another source's data: stale or error. */
static bool is_flagged(const ds_model_t *m, ds_topic_t t)
{
    ds_status_t st = ds_model_status(m, ds_topic_name(t));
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
 * Stable sort from the largest at (insertion, at most 40 rows):
 * Chat rows added before Discord stay before it when at is equal.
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

    const ds_chat_t *chat_data = ds_model_chat(m, "chat");
    const ds_discord_t *discord_data = ds_model_discord(m, "discord");
    bool chat = has_data(m, DS_T_CHAT) && chat_data != NULL;
    bool discord = discord_has_data(m);

    if (!chat && !discord) {
        if (ds_model_status(m, "chat") == DS_ST_ERROR) {
            out->view = DS_VIEW_UNAVAILABLE;
        } else if (ds_model_status(m, "discord") == DS_ST_ERROR) {
            out->view = DS_VIEW_UNAVAILABLE;
            out->card_topic = DS_T_DISCORD;
        } else if (ds_model_status(m, "chat") == DS_ST_DISABLED) {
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
        unread = sum_clamped(unread, chat_data->unread_total);
        uint8_t n = chat_data->n_spaces > DS_MAX_ITEMS ? DS_MAX_ITEMS : chat_data->n_spaces;
        for (uint8_t i = 0; i < n; i++) {
            const ds_chat_space_t *s = &chat_data->spaces[i];
            if (!unread_only || s->unread > 0) {
                add_row(out, DS_CHATS_CHAT, i, s->last.present ? s->last.at : 0);
            }
        }
    }
    if (discord) {
        unread = sum_clamped(unread, discord_data->unread);
        uint8_t n = discord_data->n_conversations > DS_MAX_ITEMS ? DS_MAX_ITEMS
                                                                 : discord_data->n_conversations;
        for (uint8_t i = 0; i < n; i++) {
            const ds_discord_conversation_t *c = &discord_data->conversations[i];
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
    int32_t chat = ds_model_count(m, "chat");
    int32_t discord = ds_model_count(m, "discord");
    /* Discord with data but without running: like no data (-1). */
    ds_status_t st = ds_model_status(m, "discord");
    const ds_discord_t *d = ds_model_discord(m, "discord");
    if ((st == DS_ST_OK || st == DS_ST_STALE) && (d == NULL || !d->running)) {
        discord = -1;
    }
    if (chat < 0 && discord < 0) {
        return -1;
    }
    return (int32_t)sum_clamped(chat, discord);
}
