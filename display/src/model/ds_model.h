/*
 * State of the daemon's topics in the program's memory (no LVGL).
 *
 * The model is a table of slots: one slot per topic the display keeps, with the
 * topic's name, kind, state (meta) and data. Meta and data live in one block
 * from the allocator hook (ds_model_set_alloc); the table itself is small. A
 * slot's index does not change while the slot exists, so a change mask is a
 * bit per slot index (DS_SLOT_BIT). A topic without a slot is skipped by the
 * parser.
 *
 * The model is changed only by ds_proto_apply and the functions below. Outside the
 * active session state the model holds no topic content (Review Focus 2).
 */
#ifndef DS_MODEL_H
#define DS_MODEL_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "model/ds_layout.h"
#include "model/ds_topics.h"
#include "model/ds_views.h"

/* Slots in the table (at most 64: bits of ds_slot_mask_t). */
/* 44: the four core topics plus the layout's 40 (weather and mic among them when on). */
#define DS_MAX_SLOTS 44

/* Changed slots: bit i is the slot with index i. */
typedef uint64_t ds_slot_mask_t;
#define DS_SLOT_BIT(i) ((ds_slot_mask_t)1u << (unsigned)(i))
/* Every slot (e.g. a full redraw). */
#define DS_SLOT_MASK_ALL (~(ds_slot_mask_t)0)

typedef struct {
    char name[DS_STR_TOPIC]; /* empty: free slot */
    ds_topic_kind_t kind;
    /* Daemon gate counter computed from the data when the topic was loaded (-1: none). */
    int32_t data_count;
    ds_topic_meta_t *meta; /* start of the slot's block; NULL: free slot */
    void *data;            /* struct of the kind inside the block; NULL for kinds without data */
} ds_slot_t;

typedef struct ds_model {
    ds_slot_t slots[DS_MAX_SLOTS];
    bool connected;
    /*
     * The layout block replaced or forgotten by the last change, kept (with its content)
     * until ds_model_release_retired: the UI destroys widgets that point into it only when
     * it is told about the change. NULL: none.
     */
    void *retired;
} ds_model_t;

/*
 * Allocator of slot blocks (default malloc and free; NULL for either restores
 * both defaults). alloc must return blocks aligned for max_align_t (like malloc):
 * a block holds the meta and the topic struct at an offset aligned for it. Set it while no model has slots, e.g. before the first
 * ds_model_init: a block is freed with the hook that is set at that time.
 */
void ds_model_set_alloc(void *(*alloc)(size_t), void (*free_fn)(void *));

/*
 * Model from scratch (the previous content of *m is not read, so a model with slots
 * goes through ds_model_deinit first): no connection, and a slot in state
 * DS_ST_NONE (redacted_count -1, counter -1, zeroed data) for each fixed topic: the
 * core four (session, clock, health, layout) plus weather and mic (the fixed bar).
 * Slots of the other topics come from the layout (ds_model_follow_layout). A slot
 * whose block cannot be allocated is left out.
 */
void ds_model_init(ds_model_t *m);

/* Frees every slot and a retired layout block (data zeroed first); the table stays empty. */
void ds_model_deinit(ds_model_t *m);

/* Size of a kind's data struct in bytes (0 for kinds without data). */
size_t ds_model_data_size(ds_topic_kind_t kind);

/* Index of the topic's slot or -1. */
int ds_model_slot(const ds_model_t *m, const char *name);

/*
 * Adds a slot for the topic in the first free index, in state DS_ST_NONE. True also
 * when the slot already exists (unchanged). False for a name without a kind
 * (ds_topic_kind_of), a full table and a failed allocation; the model is then unchanged.
 */
bool ds_model_add_slot(ds_model_t *m, const char *name);

/*
 * Removes the topic's slot: its data is zeroed and freed, the other slots keep
 * their indices. The fixed topics (session, clock, health, layout, weather, mic) are
 * never removed.
 */
void ds_model_remove_slot(ds_model_t *m, const char *name);

typedef enum {
    DS_LAYOUT_OK,
    DS_LAYOUT_UNCHANGED,   /* the same layout and status: the old block is kept */
    DS_LAYOUT_NO_SLOT,     /* no layout slot (failed allocation at init) */
    DS_LAYOUT_UNAVAILABLE, /* a status other than ok or stale, or no data */
    DS_LAYOUT_NO_MEMORY,
    DS_LAYOUT_REJECTED /* over a structure or count bound (ds_layout_parse) */
} ds_layout_result_t;

/*
 * Parses a layout into a new block from the allocator hook and swaps it in for the
 * layout slot's block (status, data); on any failure the slot stays as it was. A layout
 * equal to the current one keeps the current block (DS_LAYOUT_UNCHANGED, or DS_LAYOUT_OK
 * with the same block when only ok/stale changed). The replaced block is retired
 * (ds_model_release_retired); a block still retired from an earlier change is freed
 * first. The slots do not follow yet (ds_model_follow_layout).
 */
ds_layout_result_t ds_model_set_layout(ds_model_t *m, ds_status_t status, const struct cJSON *data);

/*
 * No layout (a daemon without layouts): the layout topic back to no state and every slot
 * but the fixed six freed. True when anything changed. The layout's block is retired and
 * the slot gets a new empty one (without memory for it, the block is zeroed in place).
 */
bool ds_model_forget_layout(ds_model_t *m);

/*
 * Frees (zeroed first) the layout block retired by ds_model_set_layout or
 * ds_model_forget_layout. ds_app calls it right after its model listener has run, so a
 * `const ds_layout_t *` from before a change stays valid while the UI handles that change
 * (widgets read it until destroy). Code that applies messages itself does the same.
 */
void ds_model_release_retired(ds_model_t *m);

/* Bit of the topic's slot; 0 without a slot. */
ds_slot_mask_t ds_model_mask(const ds_model_t *m, const char *name);

/*
 * Whether a change mask covers the topic: its slot's bit, or a full refresh
 * (DS_SLOT_MASK_ALL), which also covers a topic without a slot (changed to none, e.g.
 * after the layout removed it).
 */
bool ds_model_changed(const ds_model_t *m, ds_slot_mask_t changed, const char *name);

/*
 * Slots follow the received layout: a slot for every topic in layout.topics that
 * the display knows (kind by name), and the slots of topics it no longer lists are
 * freed, except the fixed ones (see ds_model_init). True when the slot set changed
 * (a caller then refreshes everything: indices may be reused). Nothing without a layout.
 */
bool ds_model_follow_layout(ds_model_t *m);

/* Slots cleared by ds_model_clear_content (all except clock, session, weather and layout). */
ds_slot_mask_t ds_model_content_mask(const ds_model_t *m);

/* State of the topic; NULL without a slot. */
const ds_topic_meta_t *ds_model_meta(const ds_model_t *m, const char *name);

/* Status of the topic; DS_ST_NONE without a slot. */
ds_status_t ds_model_status(const ds_model_t *m, const char *name);

/* Topic data by kind: NULL without a slot or for a slot of another kind. */
const ds_session_t *ds_model_session(const ds_model_t *m, const char *name);
const ds_clock_t *ds_model_clock(const ds_model_t *m, const char *name);
const ds_weather_t *ds_model_weather(const ds_model_t *m, const char *name);
const ds_jira_t *ds_model_jira(const ds_model_t *m, const char *name);
const ds_bitbucket_t *ds_model_bitbucket(const ds_model_t *m, const char *name);
const ds_calendar_t *ds_model_calendar(const ds_model_t *m, const char *name);
const ds_chat_t *ds_model_chat(const ds_model_t *m, const char *name);
const ds_tasks_t *ds_model_tasks(const ds_model_t *m, const char *name);
const ds_agent_sessions_t *ds_model_agent_sessions(const ds_model_t *m, const char *name);
/* Both usage kinds (DS_TK_CLAUDE_USAGE, DS_TK_CODEX_USAGE). */
const ds_agent_usage_t *ds_model_agent_usage(const ds_model_t *m, const char *name);
const ds_messengers_t *ds_model_messengers(const ds_model_t *m, const char *name);
const ds_mail_t *ds_model_mail(const ds_model_t *m, const char *name);
const ds_media_t *ds_model_media(const ds_model_t *m, const char *name);
const ds_mic_t *ds_model_mic(const ds_model_t *m, const char *name);
const ds_macros_t *ds_model_macros(const ds_model_t *m, const char *name);
const ds_health_t *ds_model_health(const ds_model_t *m, const char *name);
const ds_system_t *ds_model_system(const ds_model_t *m, const char *name);
const ds_discord_t *ds_model_discord(const ds_model_t *m, const char *name);
const ds_view_list_t *ds_model_view_list(const ds_model_t *m, const char *name);
const ds_view_value_t *ds_model_view_value(const ds_model_t *m, const char *name);
const ds_view_counter_t *ds_model_view_counter(const ds_model_t *m, const char *name);

/* The received layout (status ok or stale); NULL until one arrives. Kept on lock and disconnect. */
const ds_layout_t *ds_model_layout(const ds_model_t *m);

/* Zeroes the data and state (meta) of one topic; nothing without a slot. */
void ds_model_reset_topic(ds_model_t *m, const char *name);

/* Zeroes the data and states of all slots except clock, session, weather and layout. */
void ds_model_clear_content(ds_model_t *m);

/* The session has status ok and state "active" (like is_active in the daemon's gate). */
bool ds_model_active(const ds_model_t *m);

/*
 * Counter as in the daemon's gate (daemon spec §6): for redacted it is
 * redacted_count, for ok and stale the value computed from the data, otherwise,
 * without a slot and for topics without a counter -1.
 */
int32_t ds_model_count(const ds_model_t *m, const char *name);

/*
 * Copy of src into dst with the same slot indices (dst as for ds_model_init: its
 * previous content is not read). False when a block cannot be allocated: dst is then
 * empty (no slots). For tests.
 */
bool ds_model_copy(ds_model_t *dst, const ds_model_t *src);

/* Same slots (index, name, kind, counter), states and data. For tests. */
bool ds_model_equal(const ds_model_t *a, const ds_model_t *b);

#endif /* DS_MODEL_H */
