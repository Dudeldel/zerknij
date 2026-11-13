/* ds_model slots: the table, adding and removing topics, the allocator hook and the parser. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "ds_samples.h"
#include "ds_test_model.h"
#include "model/ds_model.h"
#include "model/ds_proto.h"
#include "unity.h"

static ds_model_t s_m;

/* --- counting allocator: size in a header, freed blocks must be zeroed ------------------- */

#define HDR 16u

static struct {
    size_t live_bytes;
    size_t peak_bytes;
    int live_blocks;
    int allocs;
    int fail_after; /* -1: never; n: allocations after the n-th fail */
    int freed_dirty;
} s_alloc;

static void *test_alloc(size_t n)
{
    if (s_alloc.fail_after >= 0 && s_alloc.allocs >= s_alloc.fail_after) {
        return NULL;
    }
    unsigned char *p = malloc(HDR + n);
    if (p == NULL) {
        return NULL;
    }
    memcpy(p, &n, sizeof(n));
    /* Garbage, so a slot must zero its block itself. */
    memset(p + HDR, 0xa5, n);
    s_alloc.allocs++;
    s_alloc.live_blocks++;
    s_alloc.live_bytes += n;
    if (s_alloc.live_bytes > s_alloc.peak_bytes) {
        s_alloc.peak_bytes = s_alloc.live_bytes;
    }
    return p + HDR;
}

static void test_free(void *ptr)
{
    if (ptr == NULL) {
        return;
    }
    unsigned char *p = (unsigned char *)ptr - HDR;
    size_t n;
    memcpy(&n, p, sizeof(n));
    for (size_t i = 0; i < n; i++) {
        if (p[HDR + i] != 0) {
            s_alloc.freed_dirty++;
            break;
        }
    }
    s_alloc.live_blocks--;
    s_alloc.live_bytes -= n;
    free(p);
}

void setUp(void)
{
    memset(&s_alloc, 0, sizeof(s_alloc));
    s_alloc.fail_after = -1;
    ds_model_set_alloc(test_alloc, test_free);
    memset(&s_m, 0x5a, sizeof(s_m));
    ds_tm_model_init_all(&s_m);
}

void tearDown(void)
{
    ds_model_deinit(&s_m);
    TEST_ASSERT_EQUAL_INT(0, s_alloc.live_blocks);
    TEST_ASSERT_EQUAL_size_t(0, s_alloc.live_bytes);
    TEST_ASSERT_EQUAL_INT(0, s_alloc.freed_dirty);
    ds_model_set_alloc(NULL, NULL);
}

static void apply_sample(const char *name, ds_msg_kind_t want, ds_slot_mask_t *changed)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    TEST_ASSERT_EQUAL_INT_MESSAGE(want, ds_proto_apply(&s_m, json, strlen(json), changed, NULL, NULL),
                                  name);
    free(json);
}

/* Number of existing slots. */
static int slot_count(void)
{
    int n = 0;
    for (int i = 0; i < DS_MAX_SLOTS; i++) {
        if (s_m.slots[i].meta != NULL) {
            n++;
        }
    }
    return n;
}

/* Slots of the test model (ds_tm_model_init_all): every known topic and layout. */
#define N_ALL (DS_T__COUNT + 1)

/* A snapshot sample without its layout (which would bring back removed slots). */
static void apply_snapshot_without_layout(const char *name, ds_slot_mask_t *changed)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    cJSON *root = cJSON_Parse(json);
    free(json);
    TEST_ASSERT_NOT_NULL(root);
    cJSON_DeleteItemFromObjectCaseSensitive(cJSON_GetObjectItemCaseSensitive(root, "topics"), "layout");
    char *text = cJSON_PrintUnformatted(root);
    cJSON_Delete(root);
    TEST_ASSERT_NOT_NULL(text);
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, ds_proto_apply(&s_m, text, strlen(text), changed, NULL, NULL));
    cJSON_free(text);
}

/* --- acceptance tests --------------------------------------------------------------------- */

/* ds_model_init (layouts E2): only the fixed topics; the others come with the layout. */
static void test_init_has_fixed_slots(void)
{
    ds_model_deinit(&s_m);
    ds_model_init(&s_m);
    static const char *const k_fixed[] = {"session", "clock", "weather", "mic", "health", "layout"};
    TEST_ASSERT_EQUAL_INT(6, slot_count());
    for (size_t i = 0; i < sizeof(k_fixed) / sizeof(k_fixed[0]); i++) {
        TEST_ASSERT_EQUAL_INT_MESSAGE((int)i, ds_model_slot(&s_m, k_fixed[i]), k_fixed[i]);
        TEST_ASSERT_EQUAL_INT_MESSAGE(DS_ST_NONE, ds_model_status(&s_m, k_fixed[i]), k_fixed[i]);
    }
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(&s_m, "mail"));
    TEST_ASSERT_NULL(ds_model_layout(&s_m));
}

static void test_slots_for_known_topics_by_default(void)
{
    TEST_ASSERT_EQUAL_INT(N_ALL, slot_count());
    ds_slot_mask_t seen = 0;
    for (int t = 0; t < DS_T__COUNT; t++) {
        const char *name = ds_topic_name((ds_topic_t)t);
        int i = ds_model_slot(&s_m, name);
        TEST_ASSERT_TRUE_MESSAGE(i >= 0 && i < DS_MAX_SLOTS, name);
        TEST_ASSERT_TRUE_MESSAGE((seen & DS_SLOT_BIT(i)) == 0, name);
        seen |= DS_SLOT_BIT(i);
        TEST_ASSERT_EQUAL_HEX64(DS_SLOT_BIT(i), ds_model_mask(&s_m, name));
        TEST_ASSERT_EQUAL_STRING(name, s_m.slots[i].name);
        const ds_topic_meta_t *meta = ds_model_meta(&s_m, name);
        TEST_ASSERT_NOT_NULL(meta);
        TEST_ASSERT_EQUAL_INT(DS_ST_NONE, meta->status);
        TEST_ASSERT_EQUAL_STRING("", meta->error);
        TEST_ASSERT_EQUAL_INT32(-1, meta->redacted_count);
        TEST_ASSERT_EQUAL_INT32(-1, s_m.slots[i].data_count);
        TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, name));
        TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, name), name);
    }
    /* Every typed accessor finds its topic. */
    TEST_ASSERT_NOT_NULL(ds_model_session(&s_m, "session"));
    TEST_ASSERT_NOT_NULL(ds_model_clock(&s_m, "clock"));
    TEST_ASSERT_NOT_NULL(ds_model_weather(&s_m, "weather"));
    TEST_ASSERT_NOT_NULL(ds_model_jira(&s_m, "jira"));
    TEST_ASSERT_NOT_NULL(ds_model_bitbucket(&s_m, "bitbucket"));
    TEST_ASSERT_NOT_NULL(ds_model_calendar(&s_m, "calendar"));
    TEST_ASSERT_NOT_NULL(ds_model_chat(&s_m, "chat"));
    TEST_ASSERT_NOT_NULL(ds_model_tasks(&s_m, "tasks"));
    TEST_ASSERT_NOT_NULL(ds_model_agent_sessions(&s_m, "claude_sessions"));
    TEST_ASSERT_NOT_NULL(ds_model_agent_sessions(&s_m, "codex_sessions"));
    TEST_ASSERT_NOT_NULL(ds_model_agent_usage(&s_m, "claude_usage"));
    TEST_ASSERT_NOT_NULL(ds_model_agent_usage(&s_m, "codex_usage"));
    TEST_ASSERT_NOT_NULL(ds_model_messengers(&s_m, "messengers"));
    TEST_ASSERT_NOT_NULL(ds_model_mail(&s_m, "mail"));
    TEST_ASSERT_NOT_NULL(ds_model_media(&s_m, "media"));
    TEST_ASSERT_NOT_NULL(ds_model_mic(&s_m, "mic"));
    TEST_ASSERT_NOT_NULL(ds_model_macros(&s_m, "macros"));
    TEST_ASSERT_NOT_NULL(ds_model_health(&s_m, "health"));
    TEST_ASSERT_NOT_NULL(ds_model_system(&s_m, "system"));
    TEST_ASSERT_NOT_NULL(ds_model_discord(&s_m, "discord"));
    TEST_ASSERT_FALSE(s_m.connected);
    TEST_ASSERT_FALSE(ds_model_active(&s_m));
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(&s_m, "nope"));
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(&s_m, NULL));
    TEST_ASSERT_EQUAL_HEX64(0, ds_model_mask(&s_m, "nope"));
}

static void test_add_remove_slot(void)
{
    int chat = ds_model_slot(&s_m, "chat");
    int mail = ds_model_slot(&s_m, "mail");
    apply_sample("snapshot_active.json", DS_MSG_SNAPSHOT, NULL);
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_model_status(&s_m, "mail"));
    size_t before = s_alloc.live_bytes;

    ds_model_remove_slot(&s_m, "mail");
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(&s_m, "mail"));
    TEST_ASSERT_NULL(ds_model_mail(&s_m, "mail"));
    TEST_ASSERT_NULL(ds_model_meta(&s_m, "mail"));
    TEST_ASSERT_EQUAL_INT(DS_ST_NONE, ds_model_status(&s_m, "mail"));
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "mail"));
    TEST_ASSERT_EQUAL_HEX64(0, ds_model_mask(&s_m, "mail"));
    TEST_ASSERT_NULL(s_m.slots[mail].meta);
    TEST_ASSERT_NULL(s_m.slots[mail].data);
    TEST_ASSERT_EQUAL_STRING("", s_m.slots[mail].name);
    TEST_ASSERT_TRUE(s_alloc.live_bytes < before);
    /* Freed zeroed: no mail text anywhere in the model (tearDown checks the freed block). */
    TEST_ASSERT_FALSE(ds_tm_contains(&s_m, "Faktura do akceptacji"));
    /* Neighbours keep their index and data. */
    TEST_ASSERT_EQUAL_INT(chat, ds_model_slot(&s_m, "chat"));
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_model_status(&s_m, "chat"));
    TEST_ASSERT_EQUAL_INT(N_ALL - 1, slot_count());

    /* Removing again or an unknown name changes nothing. */
    ds_model_remove_slot(&s_m, "mail");
    ds_model_remove_slot(&s_m, "nope");
    ds_model_remove_slot(&s_m, NULL);
    TEST_ASSERT_EQUAL_INT(N_ALL - 1, slot_count());

    /* Re-added: empty, in the freed index. */
    TEST_ASSERT_TRUE(ds_model_add_slot(&s_m, "mail"));
    TEST_ASSERT_EQUAL_INT(mail, ds_model_slot(&s_m, "mail"));
    TEST_ASSERT_EQUAL_INT(DS_ST_NONE, ds_model_status(&s_m, "mail"));
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_meta(&s_m, "mail")->redacted_count);
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "mail"));
    TEST_ASSERT_TRUE(ds_tm_is_zero(&s_m, "mail"));
    TEST_ASSERT_EQUAL_size_t(before, s_alloc.live_bytes);

    /* Adding an existing slot keeps its data; unknown names get no slot. */
    TEST_ASSERT_TRUE(ds_model_add_slot(&s_m, "chat"));
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_model_status(&s_m, "chat"));
    TEST_ASSERT_FALSE(ds_model_add_slot(&s_m, "nope"));
    TEST_ASSERT_FALSE(ds_model_add_slot(&s_m, ""));
    TEST_ASSERT_FALSE(ds_model_add_slot(&s_m, NULL));
    TEST_ASSERT_FALSE(ds_model_add_slot(&s_m, "view..list"));
    TEST_ASSERT_EQUAL_INT(N_ALL, slot_count());

    /* The core topics stay. */
    ds_model_remove_slot(&s_m, "session");
    ds_model_remove_slot(&s_m, "clock");
    ds_model_remove_slot(&s_m, "health");
    ds_model_remove_slot(&s_m, "layout");
    ds_model_remove_slot(&s_m, "weather");
    ds_model_remove_slot(&s_m, "mic");
    TEST_ASSERT_TRUE(ds_model_slot(&s_m, "weather") >= 0);
    TEST_ASSERT_TRUE(ds_model_slot(&s_m, "mic") >= 0);
    TEST_ASSERT_TRUE(ds_model_slot(&s_m, "session") >= 0);
    TEST_ASSERT_TRUE(ds_model_slot(&s_m, "clock") >= 0);
    TEST_ASSERT_TRUE(ds_model_slot(&s_m, "health") >= 0);
    TEST_ASSERT_TRUE(ds_model_slot(&s_m, "layout") >= 0);
    TEST_ASSERT_TRUE(ds_model_active(&s_m));

    /* Remove and re-add many times (ASan: no use after free, no leak). */
    for (int round = 0; round < 3; round++) {
        for (int t = 0; t < DS_T__COUNT; t++) {
            ds_model_remove_slot(&s_m, ds_topic_name((ds_topic_t)t));
        }
        TEST_ASSERT_EQUAL_INT(6, slot_count()); /* the fixed six */
        for (int t = 0; t < DS_T__COUNT; t++) {
            TEST_ASSERT_TRUE(ds_model_add_slot(&s_m, ds_topic_name((ds_topic_t)t)));
        }
        TEST_ASSERT_EQUAL_INT(N_ALL, slot_count());
    }
}

static void test_slot_limit(void)
{
    char name[DS_STR_TOPIC];
    int added = N_ALL;
    for (int i = 0; added < DS_MAX_SLOTS; i++, added++) {
        snprintf(name, sizeof(name), "view.t%d.list", i);
        TEST_ASSERT_TRUE_MESSAGE(ds_model_add_slot(&s_m, name), name);
    }
    TEST_ASSERT_EQUAL_INT(DS_MAX_SLOTS, slot_count());
    TEST_ASSERT_FALSE(ds_model_add_slot(&s_m, "view.extra.value"));
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(&s_m, "view.extra.value"));
    TEST_ASSERT_EQUAL_INT(DS_MAX_SLOTS, slot_count());
    /* The last slot's bit is the highest index. */
    TEST_ASSERT_EQUAL_HEX64(DS_SLOT_BIT(DS_MAX_SLOTS - 1), ds_model_mask(&s_m, name));
    TEST_ASSERT_TRUE(DS_MAX_SLOTS <= 64);

    /* A freed index is taken again. */
    ds_model_remove_slot(&s_m, "view.t3.list");
    TEST_ASSERT_TRUE(ds_model_add_slot(&s_m, "view.extra.value"));
    TEST_ASSERT_EQUAL_INT(DS_MAX_SLOTS, slot_count());

    /* A name too long for a slot has no kind. */
    char longname[DS_STR_TOPIC + 8];
    memset(longname, 'a', sizeof(longname));
    memcpy(longname, "view.", 5);
    memcpy(longname + sizeof(longname) - 6, ".list", 6);
    ds_model_remove_slot(&s_m, "view.extra.value");
    TEST_ASSERT_FALSE(ds_model_add_slot(&s_m, longname));
}

static void test_unknown_topic_skipped(void)
{
    apply_sample("snapshot_active.json", DS_MSG_SNAPSHOT, NULL);
    ds_model_remove_slot(&s_m, "mail");
    ds_model_remove_slot(&s_m, "chat");

    /* A topic message for a removed slot: ignored, nothing allocated, nothing changed. */
    int allocs = s_alloc.allocs;
    ds_slot_mask_t changed = 1;
    apply_sample("topic_mail_ok.json", DS_MSG_IGNORED, &changed);
    TEST_ASSERT_EQUAL_HEX64(0, changed);
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(&s_m, "mail"));
    TEST_ASSERT_EQUAL_INT(allocs, s_alloc.allocs);

    /* A snapshot loads the slots it has and skips the others. */
    apply_snapshot_without_layout("snapshot_active.json", &changed);
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(&s_m, "mail"));
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(&s_m, "chat"));
    TEST_ASSERT_EQUAL_HEX64(ds_tm_known_mask(&s_m), changed);
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_model_status(&s_m, "jira"));
    TEST_ASSERT_FALSE(ds_tm_contains(&s_m, "Faktura do akceptacji"));

    /* A view without a slot and an unknown name are skipped. */
    const char *view = "{\"v\":1,\"type\":\"topic\",\"name\":\"view.mail.list\","
                       "\"state\":{\"status\":\"ok\",\"data\":{}}}";
    TEST_ASSERT_EQUAL_INT(DS_MSG_IGNORED, ds_proto_apply(&s_m, view, strlen(view), &changed, NULL, NULL));
    TEST_ASSERT_EQUAL_HEX64(0, changed);
    const char *other = "{\"v\":1,\"type\":\"topic\",\"name\":\"weather2\","
                        "\"state\":{\"status\":\"ok\",\"data\":{}}}";
    TEST_ASSERT_EQUAL_INT(DS_MSG_IGNORED, ds_proto_apply(&s_m, other, strlen(other), &changed, NULL, NULL));
    TEST_ASSERT_EQUAL_HEX64(0, changed);

    /* A view slot gets the state (its data empty here). */
    TEST_ASSERT_TRUE(ds_model_add_slot(&s_m, "view.mail.list"));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, ds_proto_apply(&s_m, view, strlen(view), &changed, NULL, NULL));
    TEST_ASSERT_EQUAL_HEX64(ds_model_mask(&s_m, "view.mail.list"), changed);
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_model_status(&s_m, "view.mail.list"));
}

static void test_wrong_kind_accessor_is_null(void)
{
    TEST_ASSERT_NULL(ds_model_mail(&s_m, "chat"));
    TEST_ASSERT_NULL(ds_model_chat(&s_m, "mail"));
    TEST_ASSERT_NULL(ds_model_mail(&s_m, "nope"));
    TEST_ASSERT_NULL(ds_model_mail(&s_m, NULL));
    TEST_ASSERT_NULL(ds_model_agent_sessions(&s_m, "claude_usage"));
    TEST_ASSERT_NULL(ds_model_agent_usage(&s_m, "codex_sessions"));
    TEST_ASSERT_NULL(ds_model_session(&s_m, "clock"));
    TEST_ASSERT_NULL(ds_model_health(&s_m, "system"));
    TEST_ASSERT_NULL(ds_model_system(&s_m, "health"));
    TEST_ASSERT_NULL(ds_model_meta(&s_m, "nope"));
    TEST_ASSERT_EQUAL_INT(DS_ST_NONE, ds_model_status(&s_m, "nope"));
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "nope"));

    /* A view slot has no typed data. */
    TEST_ASSERT_TRUE(ds_model_add_slot(&s_m, "view.mail.counter"));
    TEST_ASSERT_NULL(ds_model_mail(&s_m, "view.mail.counter"));
    TEST_ASSERT_NOT_NULL(ds_model_meta(&s_m, "view.mail.counter"));
}

/* Lock with slots of every kind: only clock, session, weather and layout keep their content. */
static void test_clear_content_keeps_kept_topics(void)
{
    TEST_ASSERT_TRUE(ds_model_add_slot(&s_m, "view.mail.list"));
    TEST_ASSERT_TRUE(ds_model_add_slot(&s_m, "view.weather.value"));
    TEST_ASSERT_TRUE(ds_model_add_slot(&s_m, "view.chat.counter"));
    /* Without the snapshots' layout, which does not list these views. */
    apply_snapshot_without_layout("snapshot_active.json", NULL);
    TEST_ASSERT_TRUE(ds_tm_contains(&s_m, "Faktura do akceptacji"));

    ds_slot_mask_t content = ds_model_content_mask(&s_m);
    ds_slot_mask_t kept = ds_model_mask(&s_m, "clock") | ds_model_mask(&s_m, "session") |
                          ds_model_mask(&s_m, "weather") | ds_model_mask(&s_m, "layout");
    TEST_ASSERT_EQUAL_HEX64(0, content & kept);
    for (int i = 0; i < DS_MAX_SLOTS; i++) {
        bool used = s_m.slots[i].meta != NULL;
        TEST_ASSERT_EQUAL(used && (kept & DS_SLOT_BIT(i)) == 0, (content & DS_SLOT_BIT(i)) != 0);
    }

    ds_slot_mask_t changed = 0;
    apply_snapshot_without_layout("snapshot_locked.json", &changed);
    TEST_ASSERT_BITS_HIGH(content, changed);
    TEST_ASSERT_FALSE(ds_model_active(&s_m));
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_model_status(&s_m, "clock"));
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_model_status(&s_m, "weather"));
    TEST_ASSERT_FALSE(ds_tm_contains(&s_m, "Faktura do akceptacji"));
    TEST_ASSERT_FALSE(ds_tm_contains(&s_m, "DEMO-412"));

    ds_model_clear_content(&s_m);
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_model_status(&s_m, "clock"));
    TEST_ASSERT_EQUAL_STRING("09:41", ds_model_clock(&s_m, "clock")->time);
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_model_status(&s_m, "weather"));
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_model_status(&s_m, "session"));
    for (int i = 0; i < DS_MAX_SLOTS; i++) {
        const ds_slot_t *s = &s_m.slots[i];
        if (s->meta == NULL || (kept & DS_SLOT_BIT(i)) != 0) {
            continue;
        }
        TEST_ASSERT_EQUAL_INT_MESSAGE(DS_ST_NONE, s->meta->status, s->name);
        TEST_ASSERT_EQUAL_STRING_MESSAGE("", s->meta->error, s->name);
        TEST_ASSERT_EQUAL_INT32_MESSAGE(-1, s->meta->redacted_count, s->name);
        TEST_ASSERT_EQUAL_INT32_MESSAGE(-1, s->data_count, s->name);
        if (s->data != NULL) {
            TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, s->name), s->name);
        }
    }
}

static void test_alloc_failure_leaves_model_consistent(void)
{
    apply_sample("snapshot_active.json", DS_MSG_SNAPSHOT, NULL);
    int chat = ds_model_slot(&s_m, "chat");
    ds_model_remove_slot(&s_m, "mail");
    int live = s_alloc.live_blocks;

    s_alloc.fail_after = 0;
    TEST_ASSERT_FALSE(ds_model_add_slot(&s_m, "mail"));
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(&s_m, "mail"));
    TEST_ASSERT_EQUAL_INT(live, s_alloc.live_blocks);
    TEST_ASSERT_EQUAL_INT(N_ALL - 1, slot_count());
    for (int i = 0; i < DS_MAX_SLOTS; i++) {
        const ds_slot_t *s = &s_m.slots[i];
        TEST_ASSERT_EQUAL(s->meta == NULL, s->name[0] == '\0');
        if (s->meta == NULL) {
            TEST_ASSERT_NULL(s->data);
        }
    }
    TEST_ASSERT_EQUAL_INT(chat, ds_model_slot(&s_m, "chat"));
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_model_status(&s_m, "chat"));
    TEST_ASSERT_TRUE(ds_model_active(&s_m));
    apply_sample("topic_mail_ok.json", DS_MSG_IGNORED, NULL);

    /* After the failure the slot can still be added. */
    s_alloc.fail_after = -1;
    TEST_ASSERT_TRUE(ds_model_add_slot(&s_m, "mail"));
    apply_sample("topic_mail_ok.json", DS_MSG_TOPIC, NULL);
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_model_status(&s_m, "mail"));

    /* Init without memory: an empty table, the parser skips everything, nothing active. */
    ds_model_deinit(&s_m);
    s_alloc.fail_after = s_alloc.allocs;
    ds_model_init(&s_m);
    TEST_ASSERT_EQUAL_INT(0, slot_count());
    ds_slot_mask_t changed = 1;
    apply_sample("snapshot_active.json", DS_MSG_SNAPSHOT, &changed);
    TEST_ASSERT_EQUAL_HEX64(0, changed);
    TEST_ASSERT_FALSE(ds_model_active(&s_m));
    ds_model_clear_content(&s_m);

    /* Partial init: the first three slots only. */
    ds_model_deinit(&s_m);
    s_alloc.fail_after = s_alloc.allocs + 3;
    ds_model_init(&s_m);
    TEST_ASSERT_EQUAL_INT(3, slot_count());
    apply_sample("snapshot_active.json", DS_MSG_SNAPSHOT, NULL);
    TEST_ASSERT_TRUE(ds_model_active(&s_m));
    s_alloc.fail_after = -1;
}

/* session.changed to an inactive state clears the content even without a session slot. */
static void test_session_changed_clears_without_session_slot(void)
{
    ds_model_deinit(&s_m);
    s_alloc.fail_after = s_alloc.allocs;
    ds_model_init(&s_m);
    s_alloc.fail_after = -1;
    for (int t = 0; t < DS_T__COUNT; t++) {
        if (t != DS_T_SESSION) {
            TEST_ASSERT_TRUE(ds_model_add_slot(&s_m, ds_topic_name((ds_topic_t)t)));
        }
    }
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(&s_m, "session"));
    ds_tm_meta(&s_m, "mail")->status = DS_ST_OK;
    strcpy(DS_TM_MAIL(&s_m)->messages[0].subject, "Tajne");
    DS_TM_MAIL(&s_m)->n_messages = 1;

    const char *ev = "{\"v\":1,\"type\":\"event\",\"kind\":\"session.changed\","
                     "\"data\":{\"state\":\"locked\"}}";
    ds_slot_mask_t changed = 0;
    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, ds_proto_apply(&s_m, ev, strlen(ev), &changed, NULL, NULL));
    TEST_ASSERT_EQUAL_HEX64(ds_model_content_mask(&s_m), changed);
    TEST_ASSERT_EQUAL_INT(DS_ST_NONE, ds_model_status(&s_m, "mail"));
    TEST_ASSERT_TRUE(ds_tm_is_zero(&s_m, "mail"));
    TEST_ASSERT_FALSE(ds_tm_contains(&s_m, "Tajne"));
}

static void test_model_struct_small(void)
{
    TEST_ASSERT_TRUE(sizeof(ds_model_t) < 8192u);
    /* All topic data lives in the hook's blocks: one per slot. */
    TEST_ASSERT_EQUAL_INT(N_ALL, s_alloc.live_blocks);
    size_t data = 0;
    for (int k = 0; k < DS_TK__COUNT; k++) {
        TEST_ASSERT_TRUE(ds_model_data_size((ds_topic_kind_t)k) > 0);
    }
    for (int t = 0; t < DS_T__COUNT; t++) {
        const ds_slot_t *s = &s_m.slots[ds_model_slot(&s_m, ds_topic_name((ds_topic_t)t))];
        data += ds_model_data_size(s->kind) + sizeof(ds_topic_meta_t);
    }
    TEST_ASSERT_TRUE(s_alloc.live_bytes >= data);
    TEST_ASSERT_EQUAL_size_t(sizeof(ds_mail_t), ds_model_data_size(DS_TK_MAIL));
    TEST_ASSERT_EQUAL_size_t(sizeof(ds_agent_usage_t), ds_model_data_size(DS_TK_CODEX_USAGE));
}

/* A layout topic message with the given topics (no screens), for slot and memory tests. */
static char *layout_json(const char *const *topics, int n)
{
    cJSON *root = cJSON_CreateObject();
    cJSON_AddNumberToObject(root, "v", 1);
    cJSON_AddStringToObject(root, "type", "topic");
    cJSON_AddStringToObject(root, "name", "layout");
    cJSON *state = cJSON_AddObjectToObject(root, "state");
    cJSON_AddStringToObject(state, "status", "ok");
    cJSON *data = cJSON_AddObjectToObject(state, "data");
    cJSON_AddNumberToObject(data, "version", 1);
    cJSON *grid = cJSON_AddObjectToObject(data, "grid");
    cJSON_AddNumberToObject(grid, "cols", 6);
    cJSON_AddNumberToObject(grid, "rows", 4);
    cJSON_AddArrayToObject(data, "bar");
    cJSON_AddArrayToObject(data, "screens");
    cJSON_AddNullToObject(data, "macros_screen");
    cJSON *arr = cJSON_AddArrayToObject(data, "topics");
    for (int i = 0; i < n; i++) {
        cJSON_AddItemToArray(arr, cJSON_CreateString(topics[i]));
    }
    char *json = cJSON_PrintUnformatted(root);
    cJSON_Delete(root);
    return json;
}

static void apply_json(char *json, ds_msg_kind_t want)
{
    TEST_ASSERT_NOT_NULL(json);
    TEST_ASSERT_EQUAL_INT(want, ds_proto_apply(&s_m, json, strlen(json), NULL, NULL, NULL));
    cJSON_free(json);
}

/* 40 layout topics (weather and mic among them) plus the core four: every one gets a slot (M1). */
static void test_forty_layout_topics_get_slots(void)
{
    ds_model_deinit(&s_m);
    ds_model_init(&s_m);
    static char names[DS_LAYOUT_MAX_TOPICS][DS_STR_TOPIC];
    const char *topics[DS_LAYOUT_MAX_TOPICS];
    int n = 0;
    for (int t = 0; t < DS_T__COUNT; t++) {
        const char *name = ds_topic_name((ds_topic_t)t);
        if (strcmp(name, "session") != 0 && strcmp(name, "clock") != 0 && strcmp(name, "health") != 0) {
            topics[n++] = name;
        }
    }
    for (int i = 0; n < DS_LAYOUT_MAX_TOPICS; i++) {
        snprintf(names[n], sizeof(names[n]), "view.t%d.counter", i);
        topics[n] = names[n];
        n++;
    }
    apply_json(layout_json(topics, n), DS_MSG_TOPIC);
    for (int i = 0; i < n; i++) {
        TEST_ASSERT_TRUE_MESSAGE(ds_model_slot(&s_m, topics[i]) >= 0, topics[i]);
    }
    TEST_ASSERT_EQUAL_INT(DS_MAX_SLOTS, slot_count());
    TEST_ASSERT_TRUE(DS_MAX_SLOTS <= 64);
}

/*
 * Memory budget (layouts spec §9): every typed topic plus 16 list views, each list full,
 * resident and peak (a layout swap holds two layout blocks) within 512 KiB.
 */
static void test_worst_case_memory(void)
{
    ds_model_deinit(&s_m);
    s_alloc.peak_bytes = s_alloc.live_bytes;
    ds_model_init(&s_m);
    static char names[16][DS_STR_TOPIC];
    const char *topics[DS_LAYOUT_MAX_TOPICS];
    int n = 0;
    for (int t = 0; t < DS_T__COUNT; t++) {
        const char *name = ds_topic_name((ds_topic_t)t);
        if (strcmp(name, "session") != 0 && strcmp(name, "clock") != 0 && strcmp(name, "health") != 0) {
            topics[n++] = name;
        }
    }
    for (int i = 0; i < 16; i++) {
        snprintf(names[i], sizeof(names[i]), "view.l%d.list", i);
        topics[n++] = names[i];
    }
    apply_json(layout_json(topics, n), DS_MSG_TOPIC);
    apply_sample("snapshot_active.json", DS_MSG_SNAPSHOT, NULL);
    /* The snapshot's layout dropped the lists: back to the worst case, then fill them. */
    apply_json(layout_json(topics, n), DS_MSG_TOPIC);
    char text[400] = "";
    for (int i = 0; i < 96; i++) {
        strcat(text, "\xf0\x9f\x98\x80");
    }
    for (int v = 0; v < 16; v++) {
        cJSON *root = cJSON_CreateObject();
        cJSON_AddNumberToObject(root, "v", 1);
        cJSON_AddStringToObject(root, "type", "topic");
        cJSON_AddStringToObject(root, "name", names[v]);
        cJSON *state = cJSON_AddObjectToObject(root, "state");
        cJSON_AddStringToObject(state, "status", "ok");
        cJSON *data = cJSON_AddObjectToObject(state, "data");
        cJSON_AddStringToObject(data, "header", text);
        cJSON *items = cJSON_AddArrayToObject(data, "items");
        for (int i = 0; i < DS_VIEW_MAX_ITEMS; i++) {
            cJSON *it = cJSON_CreateObject();
            cJSON_AddStringToObject(it, "title", text);
            cJSON_AddStringToObject(it, "subtitle", text);
            cJSON_AddItemToArray(items, it);
        }
        apply_json(cJSON_PrintUnformatted(root), DS_MSG_TOPIC);
        cJSON_Delete(root);
        TEST_ASSERT_TRUE(ds_model_view_list(&s_m, names[v])->used <= DS_VIEW_LIST_ARENA);
    }
    /* A layout swap at full size. */
    apply_json(layout_json(topics, n), DS_MSG_TOPIC);
    ds_model_release_retired(&s_m); /* as ds_app after its listener */
    char msg[160];
    snprintf(msg, sizeof(msg), "slots %d, resident %zu B, peak %zu B (layout %zu B, list %zu B)",
             slot_count(), s_alloc.live_bytes, s_alloc.peak_bytes, sizeof(ds_layout_t),
             sizeof(ds_view_list_t));
    TEST_MESSAGE(msg);
    TEST_ASSERT_EQUAL_INT(4 + n, slot_count());
    TEST_ASSERT_TRUE_MESSAGE(s_alloc.peak_bytes <= 512u * 1024u, msg);
}

/* Copy and comparison (used by the parser tests in place of struct copies). */
static void test_copy_and_equal(void)
{
    static ds_model_t copy;
    apply_sample("snapshot_active.json", DS_MSG_SNAPSHOT, NULL);
    ds_model_remove_slot(&s_m, "jira");
    TEST_ASSERT_TRUE(ds_model_copy(&copy, &s_m));
    TEST_ASSERT_TRUE(ds_model_equal(&copy, &s_m));
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(&copy, "jira"));
    TEST_ASSERT_EQUAL_INT(ds_model_slot(&s_m, "tasks"), ds_model_slot(&copy, "tasks"));
    TEST_ASSERT_TRUE(ds_model_mail(&copy, "mail") != ds_model_mail(&s_m, "mail"));
    DS_TM_MAIL(&copy)->unread_total++;
    TEST_ASSERT_FALSE(ds_model_equal(&copy, &s_m));
    ds_model_deinit(&copy);

    /* A failed copy leaves an empty model. */
    s_alloc.fail_after = s_alloc.allocs + 2;
    TEST_ASSERT_FALSE(ds_model_copy(&copy, &s_m));
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(&copy, "session"));
    ds_model_deinit(&copy);
    s_alloc.fail_after = -1;
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_init_has_fixed_slots);
    RUN_TEST(test_slots_for_known_topics_by_default);
    RUN_TEST(test_add_remove_slot);
    RUN_TEST(test_slot_limit);
    RUN_TEST(test_forty_layout_topics_get_slots);
    RUN_TEST(test_worst_case_memory);
    RUN_TEST(test_unknown_topic_skipped);
    RUN_TEST(test_wrong_kind_accessor_is_null);
    RUN_TEST(test_clear_content_keeps_kept_topics);
    RUN_TEST(test_alloc_failure_leaves_model_consistent);
    RUN_TEST(test_session_changed_clears_without_session_slot);
    RUN_TEST(test_model_struct_small);
    RUN_TEST(test_copy_and_equal);
    return UNITY_END();
}
