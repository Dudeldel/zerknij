/*
 * Parser of daemon messages (daemon spec §5.2–§5.5) on cJSON.
 *
 * Every input yields a valid model state or an ignored message
 * (DS_MSG_IGNORED, model unchanged). Wrong field types and missing fields give
 * zero values, and the rest of the topic is still loaded.
 */
#ifndef DS_PROTO_H
#define DS_PROTO_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "model/ds_model.h"

/* A frame larger than this size is ignored without parsing. */
#define DS_PROTO_MAX_FRAME (256u * 1024u)

typedef enum {
    DS_MSG_IGNORED,
    DS_MSG_HELLO,
    DS_MSG_SNAPSHOT,
    DS_MSG_TOPIC,
    DS_MSG_EVENT,
    DS_MSG_ACTION_RESULT,
    DS_MSG_ERROR
} ds_msg_kind_t;

typedef enum {
    DS_EV_NEW_ITEM,
    DS_EV_MEETING_SOON,
    DS_EV_CLAUDE_FINISHED,
    DS_EV_CLAUDE_NEEDS_INPUT,
    DS_EV_MACRO_FINISHED,
    DS_EV_MEET_AUTOJOIN_FAILED,
    DS_EV_SESSION_CHANGED,
    DS_EV_CODEX_FINISHED,
    DS_EV_CODEX_NEEDS_INPUT,
    DS_EV_OTHER
} ds_event_kind_t;

/*
 * Transient event. Fields not used by a given kind are empty or 0.
 * - new_item: topic, id, title, count (1 for a single item);
 * - meeting.soon: event_id, title, starts_in_s;
 * - claude.finished, claude.needs_input, codex.finished, codex.needs_input: id (session_id),
 *   project;
 * - macro.finished: macro_id, ok;
 * - meet.autojoin_failed: event_id, reason;
 * - session.changed: state.
 * Outside the active state only the fields that the daemon's gate lets through remain
 * (topic, count, starts_in_s, macro_id, ok, state).
 */
typedef struct {
    ds_event_kind_t kind;
    char topic[32];
    char id[DS_STR_MAIL_ID]; /* new_item: id from any topic, including mail */
    char title[DS_STR_TEXT];
    int32_t count;
    int32_t starts_in_s;
    char event_id[DS_STR_MEET_ID];
    char reason[32];
    char project[DS_STR_NAME];
    char macro_id[DS_STR_MACRO_ID];
    bool ok;
    char state[DS_STR_SHORT];
} ds_event_t;

typedef struct {
    char id[40];
    bool ok;
    char error_code[32];
    char error_message[DS_STR_TEXT];
    char *result_json; /* malloc; NULL on error */
} ds_action_result_t;

/*
 * Applies a message to the model.
 *
 * - hello, snapshot, topic change the model; *changed is a mask of the slots
 *   (DS_SLOT_BIT of the slot index) of the changed topics (0 for the others).
 *   A topic without a slot in the model is skipped (a topic message for it is
 *   DS_MSG_IGNORED).
 * - event fills *ev, action_result fills *res. After DS_MSG_ACTION_RESULT
 *   the caller frees res->result_json with free(). Outside active the action result
 *   carries only id, ok and error_code (without result_json and error_message).
 * - Outside active topics with content are stored as redacted without data
 *   and message; a snapshot with a rejected or repeated session resets the session.
 * - Ids too long for the buffer are empty, never trimmed.
 * - A session state other than active (from snapshot, topic or session.changed)
 *   clears the content from the model (ds_model_clear_content).
 * - The layout topic (kept outside active) is parsed all or nothing: one over its
 *   bounds is skipped (DS_MSG_IGNORED for a topic message), the previous layout stays.
 *   Slots then follow the layout (ds_model_follow_layout); when their set changed,
 *   *changed is DS_SLOT_MASK_ALL. In a snapshot the layout is applied right after the
 *   session, before the topics whose slots it brings. View topics outside active are
 *   kept as redacted with their count only.
 *
 * changed, ev and res may be NULL; if they are not, they are always zeroed at
 * the start of the call.
 */
ds_msg_kind_t ds_proto_apply(ds_model_t *m, const char *json, size_t len, ds_slot_mask_t *changed,
                             ds_event_t *ev, ds_action_result_t *res);

/* The message is a hello whose topics list the topic (e.g. "layout": a daemon with layouts). */
bool ds_proto_hello_lists(const char *json, size_t len, const char *topic);

#endif /* DS_PROTO_H */
