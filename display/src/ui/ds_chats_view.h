/*
 * "Czaty" tile: the shared list of chat and discord topics and the Chat counter on
 * the bar, independent of drawing (tests without a screen). Rules: decisions 10
 * and 11 of the Discord plan.
 */
#ifndef DS_CHATS_VIEW_H
#define DS_CHATS_VIEW_H

#include <stdbool.h>
#include <stdint.h>

#include "model/ds_model.h"
#include "ui/ds_ui.h"

typedef enum { DS_CHATS_CHAT, DS_CHATS_DISCORD } ds_chats_source_t;

/*
 * List row: index is the index of a space in the chat topic's spaces or of a
 * conversation in the discord topic's conversations, at is last.at (0 without last).
 */
typedef struct {
    ds_chats_source_t source;
    uint8_t index;
    int64_t at;
} ds_chats_row_t;

typedef struct {
    ds_topic_view_t view;  /* tile view */
    ds_topic_t card_topic; /* card for UNAVAILABLE, message for STALE */
    int32_t unread;
    ds_chats_row_t rows[2 * DS_MAX_ITEMS];
    uint8_t n_rows;
} ds_chats_t;

/*
 * Tile list from the model. A source has data when its view (ds_ui_topic_view) is
 * DATA or STALE, and Discord additionally only when running (a closed Discord
 * is like having no data, so a Chat error gives the Chat error card). With unread_only only
 * rows with unread > 0. Order from the largest at, with equal at Chat
 * before Discord, within a source the order from the topic.
 *
 * When some source has data: view STALE if any topic is stale or
 * has status error (card_topic: the first such, chat first), otherwise DATA.
 * When none does: chat with error → UNAVAILABLE chat; discord with error → UNAVAILABLE
 * discord; chat disabled → UNAVAILABLE chat; otherwise EMPTY. card_topic
 * defaults to DS_T_CHAT.
 *
 * unread: sum of chat.unread_total and discord.unread of the sources with data, negative
 * counted as 0, at most INT32_MAX.
 */
void ds_chats_build(const ds_model_t *m, bool unread_only, ds_chats_t *out);

/*
 * Chat counter on the bar: sum of non-negative ds_model_count for chat and discord
 * (Discord in ok or stale without running counts as -1, i.e. no data),
 * at most INT32_MAX; -1 (dimmed icon) when both values are negative.
 * With redacted the sum of the redacted counters.
 */
int32_t ds_chats_count(const ds_model_t *m);

#endif /* DS_CHATS_VIEW_H */
