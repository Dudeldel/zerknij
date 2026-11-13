/* Topic state in memory: a table of slots (description in ds_model.h). */
#include "model/ds_model.h"

#include <stdalign.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>

#include "model/ds_layout.h"
#include "model/ds_views.h"

/* Data struct of each kind. */
static const size_t k_kind_size[DS_TK__COUNT] = {
    [DS_TK_SESSION] = sizeof(ds_session_t),
    [DS_TK_CLOCK] = sizeof(ds_clock_t),
    [DS_TK_WEATHER] = sizeof(ds_weather_t),
    [DS_TK_JIRA] = sizeof(ds_jira_t),
    [DS_TK_BITBUCKET] = sizeof(ds_bitbucket_t),
    [DS_TK_CALENDAR] = sizeof(ds_calendar_t),
    [DS_TK_CHAT] = sizeof(ds_chat_t),
    [DS_TK_TASKS] = sizeof(ds_tasks_t),
    [DS_TK_AGENT_SESSIONS] = sizeof(ds_agent_sessions_t),
    [DS_TK_CLAUDE_USAGE] = sizeof(ds_agent_usage_t),
    [DS_TK_CODEX_USAGE] = sizeof(ds_agent_usage_t),
    [DS_TK_MESSENGERS] = sizeof(ds_messengers_t),
    [DS_TK_MAIL] = sizeof(ds_mail_t),
    [DS_TK_MEDIA] = sizeof(ds_media_t),
    [DS_TK_MIC] = sizeof(ds_mic_t),
    [DS_TK_MACROS] = sizeof(ds_macros_t),
    [DS_TK_HEALTH] = sizeof(ds_health_t),
    [DS_TK_SYSTEM] = sizeof(ds_system_t),
    [DS_TK_DISCORD] = sizeof(ds_discord_t),
    [DS_TK_VIEW_LIST] = sizeof(ds_view_list_t),
    [DS_TK_VIEW_VALUE] = sizeof(ds_view_value_t),
    [DS_TK_VIEW_COUNTER] = sizeof(ds_view_counter_t),
    [DS_TK_LAYOUT] = sizeof(ds_layout_t),
};

/* Block of a slot: the meta, then the data at an offset aligned for any type. */
#define DATA_ALIGN alignof(max_align_t)
#define DATA_OFFSET ((sizeof(ds_topic_meta_t) + DATA_ALIGN - 1u) / DATA_ALIGN * DATA_ALIGN)

static void *(*s_alloc)(size_t) = malloc;
static void (*s_free)(void *) = free;

/* memset through a volatile pointer: zeroing before free is not optimized away. */
static void *(*const volatile s_wipe)(void *, int, size_t) = memset;

void ds_model_set_alloc(void *(*alloc)(size_t), void (*free_fn)(void *))
{
    if (alloc == NULL || free_fn == NULL) {
        s_alloc = malloc;
        s_free = free;
    } else {
        s_alloc = alloc;
        s_free = free_fn;
    }
}

size_t ds_model_data_size(ds_topic_kind_t kind)
{
    return (unsigned)kind < (unsigned)DS_TK__COUNT ? k_kind_size[kind] : 0u;
}

static size_t block_size(ds_topic_kind_t kind)
{
    size_t data = ds_model_data_size(kind);
    return data > 0u ? DATA_OFFSET + data : sizeof(ds_topic_meta_t);
}

/* State and data of an empty topic. */
static void reset_slot(ds_slot_t *s)
{
    memset(s->meta, 0, sizeof(*s->meta));
    s->meta->status = DS_ST_NONE;
    s->meta->redacted_count = -1;
    s->data_count = -1;
    if (s->data != NULL) {
        memset(s->data, 0, ds_model_data_size(s->kind));
    }
}

static void free_slot(ds_slot_t *s)
{
    if (s->meta != NULL) {
        s_wipe(s->meta, 0, block_size(s->kind));
        s_free(s->meta);
    }
    memset(s, 0, sizeof(*s));
}

/* The slot's block; false (slot untouched) when it cannot be allocated. */
static bool alloc_slot(ds_slot_t *s, const char *name, ds_topic_kind_t kind)
{
    unsigned char *block = s_alloc(block_size(kind));
    if (block == NULL) {
        return false;
    }
    memset(block, 0, block_size(kind));
    memset(s, 0, sizeof(*s));
    /* The name fits: ds_topic_kind_of rejects names of DS_STR_TOPIC bytes or more. */
    strcpy(s->name, name);
    s->kind = kind;
    s->meta = (ds_topic_meta_t *)block;
    s->data = ds_model_data_size(kind) > 0u ? block + DATA_OFFSET : NULL;
    reset_slot(s);
    return true;
}

static const ds_slot_t *find(const ds_model_t *m, const char *name)
{
    int i = ds_model_slot(m, name);
    return i < 0 ? NULL : &m->slots[i];
}

/* Kinds that keep their content outside active (topics clock, session, weather, layout). */
static bool kind_kept(ds_topic_kind_t kind)
{
    return kind == DS_TK_CLOCK || kind == DS_TK_SESSION || kind == DS_TK_WEATHER ||
           kind == DS_TK_LAYOUT;
}

/* Core topics: never removed. */
static bool kind_core(ds_topic_kind_t kind)
{
    return kind == DS_TK_SESSION || kind == DS_TK_CLOCK || kind == DS_TK_HEALTH ||
           kind == DS_TK_LAYOUT;
}

/* Slots the model always has: the core four, and weather and mic for the fixed bar. */
static const char *const k_fixed_topics[] = {"session", "clock", "weather", "mic", "health",
                                             DS_TOPIC_LAYOUT};

static bool topic_fixed(const char *name)
{
    for (size_t i = 0; i < sizeof(k_fixed_topics) / sizeof(k_fixed_topics[0]); i++) {
        if (strcmp(name, k_fixed_topics[i]) == 0) {
            return true;
        }
    }
    return false;
}

void ds_model_init(ds_model_t *m)
{
    memset(m, 0, sizeof(*m));
    for (size_t i = 0; i < sizeof(k_fixed_topics) / sizeof(k_fixed_topics[0]); i++) {
        ds_model_add_slot(m, k_fixed_topics[i]);
    }
}

void ds_model_deinit(ds_model_t *m)
{
    for (int i = 0; i < DS_MAX_SLOTS; i++) {
        free_slot(&m->slots[i]);
    }
    ds_model_release_retired(m);
    m->connected = false;
}

int ds_model_slot(const ds_model_t *m, const char *name)
{
    if (m == NULL || name == NULL || name[0] == '\0') {
        return -1;
    }
    for (int i = 0; i < DS_MAX_SLOTS; i++) {
        if (m->slots[i].meta != NULL && strcmp(m->slots[i].name, name) == 0) {
            return i;
        }
    }
    return -1;
}

bool ds_model_add_slot(ds_model_t *m, const char *name)
{
    if (ds_model_slot(m, name) >= 0) {
        return true;
    }
    ds_topic_kind_t kind;
    if (!ds_topic_kind_of(name, &kind)) {
        return false;
    }
    for (int i = 0; i < DS_MAX_SLOTS; i++) {
        if (m->slots[i].meta == NULL) {
            return alloc_slot(&m->slots[i], name, kind);
        }
    }
    return false;
}

void ds_model_remove_slot(ds_model_t *m, const char *name)
{
    int i = ds_model_slot(m, name);
    if (i >= 0 && !kind_core(m->slots[i].kind) && !topic_fixed(m->slots[i].name)) {
        free_slot(&m->slots[i]);
    }
}

ds_layout_result_t ds_model_set_layout(ds_model_t *m, ds_status_t status, const struct cJSON *data)
{
    int i = ds_model_slot(m, DS_TOPIC_LAYOUT);
    if (i < 0) {
        return DS_LAYOUT_NO_SLOT;
    }
    if ((status != DS_ST_OK && status != DS_ST_STALE) || data == NULL) {
        return DS_LAYOUT_UNAVAILABLE;
    }
    ds_slot_t *s = &m->slots[i];
    size_t size = block_size(DS_TK_LAYOUT);
    /* At most two layout blocks at a time: one retired earlier and not released goes now. */
    ds_model_release_retired(m);
    unsigned char *block = s_alloc(size);
    if (block == NULL) {
        return DS_LAYOUT_NO_MEMORY;
    }
    memset(block, 0, size);
    if (!ds_layout_parse((ds_layout_t *)(void *)(block + DATA_OFFSET), data)) {
        s_wipe(block, 0, size);
        s_free(block);
        return DS_LAYOUT_REJECTED;
    }
    /* The same layout again (snapshots after subscribe, unlock): keep the old block, so
     * pointers into it stay valid. Both blocks were zeroed before parsing (padding too). */
    ds_status_t old_status = s->meta->status;
    if ((old_status == DS_ST_OK || old_status == DS_ST_STALE) &&
        memcmp(s->data, block + DATA_OFFSET, sizeof(ds_layout_t)) == 0) {
        s_wipe(block, 0, size);
        s_free(block);
        s->meta->status = status;
        return old_status == status ? DS_LAYOUT_UNCHANGED : DS_LAYOUT_OK;
    }
    /* Swap the blocks (the slot keeps its name, kind and index); the old one is retired. */
    m->retired = s->meta;
    s->meta = (ds_topic_meta_t *)(void *)block;
    s->data = block + DATA_OFFSET;
    s->meta->status = status;
    s->meta->redacted_count = -1;
    s->data_count = -1;
    return DS_LAYOUT_OK;
}

bool ds_model_forget_layout(ds_model_t *m)
{
    bool changed = ds_model_status(m, DS_TOPIC_LAYOUT) != DS_ST_NONE;
    int li = ds_model_slot(m, DS_TOPIC_LAYOUT);
    if (changed && li >= 0) {
        /* Retire the block (widgets still point into it), the slot gets an empty one. */
        ds_model_release_retired(m);
        size_t size = block_size(DS_TK_LAYOUT);
        unsigned char *block = s_alloc(size);
        if (block != NULL) {
            memset(block, 0, size);
            ds_slot_t *s = &m->slots[li];
            m->retired = s->meta;
            s->meta = (ds_topic_meta_t *)(void *)block;
            s->data = block + DATA_OFFSET;
        }
    }
    ds_model_reset_topic(m, DS_TOPIC_LAYOUT);
    for (int i = 0; i < DS_MAX_SLOTS; i++) {
        ds_slot_t *s = &m->slots[i];
        if (s->meta != NULL && !topic_fixed(s->name)) {
            free_slot(s);
            changed = true;
        }
    }
    return changed;
}

void ds_model_release_retired(ds_model_t *m)
{
    if (m != NULL && m->retired != NULL) {
        s_wipe(m->retired, 0, block_size(DS_TK_LAYOUT));
        s_free(m->retired);
        m->retired = NULL;
    }
}

ds_slot_mask_t ds_model_mask(const ds_model_t *m, const char *name)
{
    int i = ds_model_slot(m, name);
    return i < 0 ? 0u : DS_SLOT_BIT(i);
}

bool ds_model_changed(const ds_model_t *m, ds_slot_mask_t changed, const char *name)
{
    return changed == DS_SLOT_MASK_ALL || (changed & ds_model_mask(m, name)) != 0;
}

bool ds_model_follow_layout(ds_model_t *m)
{
    const ds_layout_t *l = ds_model_layout(m);
    if (l == NULL) {
        return false;
    }
    bool changed = false;
    for (int i = 0; i < DS_MAX_SLOTS; i++) {
        ds_slot_t *s = &m->slots[i];
        if (s->meta != NULL && !topic_fixed(s->name) && !ds_layout_lists(l, s->name)) {
            free_slot(s);
            changed = true;
        }
    }
    for (int32_t t = 0; t < l->n_topics; t++) {
        if (ds_model_slot(m, l->topics[t]) >= 0) {
            continue;
        }
        /* A topic this display does not know, a full table or no memory: no slot. */
        if (ds_model_add_slot(m, l->topics[t])) {
            changed = true;
        }
    }
    return changed;
}

ds_slot_mask_t ds_model_content_mask(const ds_model_t *m)
{
    ds_slot_mask_t mask = 0;
    for (int i = 0; i < DS_MAX_SLOTS; i++) {
        if (m->slots[i].meta != NULL && !kind_kept(m->slots[i].kind)) {
            mask |= DS_SLOT_BIT(i);
        }
    }
    return mask;
}

const ds_topic_meta_t *ds_model_meta(const ds_model_t *m, const char *name)
{
    const ds_slot_t *s = find(m, name);
    return s == NULL ? NULL : s->meta;
}

ds_status_t ds_model_status(const ds_model_t *m, const char *name)
{
    const ds_topic_meta_t *meta = ds_model_meta(m, name);
    return meta == NULL ? DS_ST_NONE : meta->status;
}

/* Data of a slot of one of two kinds (the same kind twice for one). */
static const void *data_of(const ds_model_t *m, const char *name, ds_topic_kind_t a, ds_topic_kind_t b)
{
    const ds_slot_t *s = find(m, name);
    if (s == NULL || (s->kind != a && s->kind != b)) {
        return NULL;
    }
    return s->data;
}

#define DS_ACCESSOR(fn, type, kind)                                \
    const type *fn(const ds_model_t *m, const char *name)          \
    {                                                              \
        return data_of(m, name, kind, kind);                       \
    }

DS_ACCESSOR(ds_model_session, ds_session_t, DS_TK_SESSION)
DS_ACCESSOR(ds_model_clock, ds_clock_t, DS_TK_CLOCK)
DS_ACCESSOR(ds_model_weather, ds_weather_t, DS_TK_WEATHER)
DS_ACCESSOR(ds_model_jira, ds_jira_t, DS_TK_JIRA)
DS_ACCESSOR(ds_model_bitbucket, ds_bitbucket_t, DS_TK_BITBUCKET)
DS_ACCESSOR(ds_model_calendar, ds_calendar_t, DS_TK_CALENDAR)
DS_ACCESSOR(ds_model_chat, ds_chat_t, DS_TK_CHAT)
DS_ACCESSOR(ds_model_tasks, ds_tasks_t, DS_TK_TASKS)
DS_ACCESSOR(ds_model_agent_sessions, ds_agent_sessions_t, DS_TK_AGENT_SESSIONS)
DS_ACCESSOR(ds_model_messengers, ds_messengers_t, DS_TK_MESSENGERS)
DS_ACCESSOR(ds_model_mail, ds_mail_t, DS_TK_MAIL)
DS_ACCESSOR(ds_model_media, ds_media_t, DS_TK_MEDIA)
DS_ACCESSOR(ds_model_mic, ds_mic_t, DS_TK_MIC)
DS_ACCESSOR(ds_model_macros, ds_macros_t, DS_TK_MACROS)
DS_ACCESSOR(ds_model_health, ds_health_t, DS_TK_HEALTH)
DS_ACCESSOR(ds_model_system, ds_system_t, DS_TK_SYSTEM)
DS_ACCESSOR(ds_model_discord, ds_discord_t, DS_TK_DISCORD)
DS_ACCESSOR(ds_model_view_list, ds_view_list_t, DS_TK_VIEW_LIST)
DS_ACCESSOR(ds_model_view_value, ds_view_value_t, DS_TK_VIEW_VALUE)
DS_ACCESSOR(ds_model_view_counter, ds_view_counter_t, DS_TK_VIEW_COUNTER)

const ds_layout_t *ds_model_layout(const ds_model_t *m)
{
    ds_status_t st = ds_model_status(m, DS_TOPIC_LAYOUT);
    if (st != DS_ST_OK && st != DS_ST_STALE) {
        return NULL;
    }
    return data_of(m, DS_TOPIC_LAYOUT, DS_TK_LAYOUT, DS_TK_LAYOUT);
}

const ds_agent_usage_t *ds_model_agent_usage(const ds_model_t *m, const char *name)
{
    return data_of(m, name, DS_TK_CLAUDE_USAGE, DS_TK_CODEX_USAGE);
}

void ds_model_reset_topic(ds_model_t *m, const char *name)
{
    int i = ds_model_slot(m, name);
    if (i >= 0) {
        reset_slot(&m->slots[i]);
    }
}

void ds_model_clear_content(ds_model_t *m)
{
    for (int i = 0; i < DS_MAX_SLOTS; i++) {
        if (m->slots[i].meta != NULL && !kind_kept(m->slots[i].kind)) {
            reset_slot(&m->slots[i]);
        }
    }
}

bool ds_model_active(const ds_model_t *m)
{
    const ds_session_t *session = ds_model_session(m, "session");
    return session != NULL && ds_model_status(m, "session") == DS_ST_OK &&
           strcmp(session->state, "active") == 0;
}

int32_t ds_model_count(const ds_model_t *m, const char *name)
{
    const ds_slot_t *s = find(m, name);
    if (s == NULL) {
        return -1;
    }
    switch (s->meta->status) {
    case DS_ST_REDACTED:
        return s->meta->redacted_count;
    case DS_ST_OK:
    case DS_ST_STALE:
        return s->data_count;
    default:
        return -1;
    }
}

bool ds_model_copy(ds_model_t *dst, const ds_model_t *src)
{
    memset(dst, 0, sizeof(*dst));
    for (int i = 0; i < DS_MAX_SLOTS; i++) {
        const ds_slot_t *s = &src->slots[i];
        if (s->meta == NULL) {
            continue;
        }
        if (!alloc_slot(&dst->slots[i], s->name, s->kind)) {
            ds_model_deinit(dst);
            return false;
        }
        memcpy(dst->slots[i].meta, s->meta, sizeof(*s->meta));
        if (s->data != NULL) {
            memcpy(dst->slots[i].data, s->data, ds_model_data_size(s->kind));
        }
        dst->slots[i].data_count = s->data_count;
    }
    dst->connected = src->connected;
    return true;
}

bool ds_model_equal(const ds_model_t *a, const ds_model_t *b)
{
    if (a->connected != b->connected) {
        return false;
    }
    for (int i = 0; i < DS_MAX_SLOTS; i++) {
        const ds_slot_t *x = &a->slots[i];
        const ds_slot_t *y = &b->slots[i];
        if ((x->meta == NULL) != (y->meta == NULL)) {
            return false;
        }
        if (x->meta == NULL) {
            continue;
        }
        if (strcmp(x->name, y->name) != 0 || x->kind != y->kind || x->data_count != y->data_count ||
            memcmp(x->meta, y->meta, sizeof(*x->meta)) != 0) {
            return false;
        }
        if (x->data != NULL && memcmp(x->data, y->data, ds_model_data_size(x->kind)) != 0) {
            return false;
        }
    }
    return true;
}
