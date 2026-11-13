/* Model access for tests (description in ds_test_model.h). */
#include "ds_test_model.h"

#include <string.h>

#include "unity.h"

static const ds_slot_t *slot_of(const ds_model_t *m, const char *name)
{
    int i = ds_model_slot(m, name);
    if (i < 0) {
        TEST_FAIL_MESSAGE(name);
    }
    return &m->slots[i];
}

void *ds_tm_data(const ds_model_t *m, const char *name)
{
    const ds_slot_t *s = slot_of(m, name);
    TEST_ASSERT_NOT_NULL_MESSAGE(s->data, name);
    return s->data;
}

ds_topic_meta_t *ds_tm_meta(const ds_model_t *m, const char *name)
{
    return slot_of(m, name)->meta;
}

int32_t *ds_tm_count(const ds_model_t *m, const char *name)
{
    /* The slot table is the caller's (non-const in every test). */
    return (int32_t *)&slot_of(m, name)->data_count;
}

bool ds_tm_is_zero(const ds_model_t *m, const char *name)
{
    const ds_slot_t *s = slot_of(m, name);
    const unsigned char *p = s->data;
    size_t n = ds_model_data_size(s->kind);
    for (size_t i = 0; i < n; i++) {
        if (p[i] != 0) {
            return false;
        }
    }
    return true;
}

static bool block_contains(const void *block, size_t size, const char *needle)
{
    const char *hay = block;
    size_t n = strlen(needle);
    for (size_t i = 0; hay != NULL && i + n <= size; i++) {
        if (memcmp(hay + i, needle, n) == 0) {
            return true;
        }
    }
    return false;
}

bool ds_tm_contains(const ds_model_t *m, const char *needle)
{
    for (int i = 0; i < DS_MAX_SLOTS; i++) {
        const ds_slot_t *s = &m->slots[i];
        if (s->meta == NULL) {
            continue;
        }
        if (block_contains(s->meta, sizeof(*s->meta), needle) ||
            block_contains(s->data, ds_model_data_size(s->kind), needle)) {
            return true;
        }
    }
    return false;
}

void ds_tm_model_init_all(ds_model_t *m)
{
    memset(m, 0, sizeof(*m));
    for (int t = 0; t < DS_T__COUNT; t++) {
        TEST_ASSERT_TRUE(ds_model_add_slot(m, ds_topic_name((ds_topic_t)t)));
    }
    TEST_ASSERT_TRUE(ds_model_add_slot(m, DS_TOPIC_LAYOUT));
}

ds_slot_mask_t ds_tm_known_mask(const ds_model_t *m)
{
    ds_slot_mask_t mask = 0;
    for (int t = 0; t < DS_T__COUNT; t++) {
        mask |= ds_model_mask(m, ds_topic_name((ds_topic_t)t));
    }
    return mask;
}
