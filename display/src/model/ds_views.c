/* Parsers of the view topics (description in ds_views.h). */
#include "model/ds_views.h"

#include <string.h>

#include "cJSON.h"
#include "model/ds_text.h"

static const cJSON *get(const cJSON *obj, const char *key)
{
    return cJSON_IsObject(obj) ? cJSON_GetObjectItemCaseSensitive(obj, key) : NULL;
}

static const char *get_cstr(const cJSON *obj, const char *key)
{
    const cJSON *it = get(obj, key);
    return cJSON_IsString(it) ? it->valuestring : NULL;
}

#define COPY_STR(obj, key, dst) ds_text_copy((dst), sizeof(dst), get_cstr((obj), (key)))

/* A text that must pass unchanged: too long or invalid UTF-8 gives an empty string. */
static bool copy_exact(char *dst, size_t cap, const char *src)
{
    dst[0] = '\0';
    if (src == NULL || strlen(src) >= cap) {
        return false;
    }
    ds_text_copy(dst, cap, src);
    if (strcmp(dst, src) != 0) {
        dst[0] = '\0';
        return false;
    }
    return true;
}

/* A count: an integer from 0 to INT32_MAX; *has false otherwise (null, missing). */
static int32_t get_count(const cJSON *obj, const char *key, bool *has)
{
    const cJSON *it = get(obj, key);
    *has = false;
    if (!cJSON_IsNumber(it)) {
        return 0;
    }
    double d = it->valuedouble;
    if (!(d >= 0.0 && d <= (double)INT32_MAX) || (double)(int32_t)d != d) {
        return 0;
    }
    *has = true;
    return (int32_t)d;
}

/* --- list: texts in an arena ----------------------------------------------------- */

/* A text to place in the arena: trimmed to cap (with "…") only when the whole list does not fit. */
typedef struct {
    const char *src;
    uint16_t *off;
    size_t cap;
} text_ref_t;

#define MAX_REFS (1 + DS_VIEW_MAX_ITEMS * 3)

/* Appends an exact text (already checked to fit its limit); offset 0 for an empty one. */
static uint16_t arena_put(ds_view_list_t *d, const char *text)
{
    size_t n = strlen(text);
    if (n == 0 || d->used + n + 1 > DS_VIEW_LIST_ARENA) {
        return 0;
    }
    uint16_t off = d->used;
    memcpy(d->arena + off, text, n + 1);
    d->used = (uint16_t)(d->used + n + 1);
    return off;
}

/* Bytes (with NUL) a text takes with capacity cap; 0 for an empty one. */
static size_t text_need(const char *src, size_t cap)
{
    char scratch[DS_VIEW_TEXT];
    size_t n = ds_text_copy(scratch, cap < sizeof(scratch) ? cap : sizeof(scratch), src);
    return n == 0 ? 0 : n + 1;
}

static size_t refs_need(const text_ref_t *refs, int n, size_t limit)
{
    size_t total = 0;
    for (int i = 0; i < n; i++) {
        total += text_need(refs[i].src, refs[i].cap < limit ? refs[i].cap : limit);
    }
    return total;
}

/*
 * Places the texts: all in full when they fit the rest of the arena, otherwise each
 * capped at the largest common limit that fits (the longest texts are trimmed first).
 */
static void place_texts(ds_view_list_t *d, const text_ref_t *refs, int n)
{
    size_t room = DS_VIEW_LIST_ARENA - d->used;
    size_t limit = DS_VIEW_TEXT;
    if (refs_need(refs, n, limit) > room) {
        size_t lo = 1; /* fits: every text empty */
        size_t hi = DS_VIEW_TEXT;
        while (hi - lo > 1) {
            size_t mid = lo + (hi - lo) / 2;
            if (refs_need(refs, n, mid) <= room) {
                lo = mid;
            } else {
                hi = mid;
            }
        }
        limit = lo;
    }
    for (int i = 0; i < n; i++) {
        size_t cap = refs[i].cap < limit ? refs[i].cap : limit;
        size_t left = DS_VIEW_LIST_ARENA - d->used;
        size_t w = ds_text_copy(d->arena + d->used, cap < left ? cap : left, refs[i].src);
        if (w == 0) {
            d->arena[d->used] = '\0';
            *refs[i].off = 0;
            continue;
        }
        *refs[i].off = d->used;
        d->used = (uint16_t)(d->used + w + 1);
    }
}

/* The item's action: a name and a parameters object that fit unchanged, or none. */
static void parse_action(ds_view_list_t *d, ds_view_item_t *x, const cJSON *action)
{
    char name[DS_VIEW_ACTION_NAME];
    char params[DS_VIEW_PARAMS];
    if (!cJSON_IsObject(action) || !copy_exact(name, sizeof(name), get_cstr(action, "name")) ||
        name[0] == '\0') {
        return;
    }
    const cJSON *p = get(action, "params");
    if (p == NULL || cJSON_IsNull(p)) {
        memcpy(params, "{}", 3);
    } else if (cJSON_IsObject(p)) {
        char *text = cJSON_PrintUnformatted(p);
        bool fits = text != NULL && copy_exact(params, sizeof(params), text);
        cJSON_free(text);
        if (!fits) {
            return;
        }
    } else {
        return;
    }
    x->action = arena_put(d, name);
    x->params = arena_put(d, params);
    x->has_action = x->action != 0 && x->params != 0;
}

int32_t ds_view_parse_list(ds_view_list_t *d, const cJSON *data)
{
    text_ref_t refs[MAX_REFS];
    int n_refs = 0;
    d->used = 1; /* arena[0]: the empty string */
    d->arena[0] = '\0';
    refs[n_refs++] = (text_ref_t){get_cstr(data, "header"), &d->header, DS_VIEW_HEADER};

    const cJSON *items = get(data, "items");
    if (!cJSON_IsArray(items)) {
        items = NULL;
    }
    const cJSON *it;
    cJSON_ArrayForEach(it, items)
    {
        if (d->n_items >= DS_VIEW_MAX_ITEMS) {
            break;
        }
        if (!cJSON_IsObject(it)) {
            continue;
        }
        ds_view_item_t *x = &d->items[d->n_items++];
        /* Exact texts first (at most 210 B per item, always fit). */
        char icon[DS_VIEW_ICON];
        if (copy_exact(icon, sizeof(icon), get_cstr(it, "icon"))) {
            x->icon = arena_put(d, icon);
        }
        parse_action(d, x, get(it, "action"));
        refs[n_refs++] = (text_ref_t){get_cstr(it, "title"), &x->title, DS_VIEW_TEXT};
        refs[n_refs++] = (text_ref_t){get_cstr(it, "subtitle"), &x->subtitle, DS_VIEW_TEXT};
        refs[n_refs++] = (text_ref_t){get_cstr(it, "badge"), &x->badge, DS_VIEW_BADGE};
    }
    place_texts(d, refs, n_refs);
    d->count = get_count(data, "count", &d->has_count);
    return d->has_count ? d->count : -1;
}

static const char *arena_text(const ds_view_list_t *l, uint16_t off)
{
    return off < DS_VIEW_LIST_ARENA ? l->arena + off : "";
}

static const ds_view_item_t *item_at(const ds_view_list_t *l, int i)
{
    return (l != NULL && i >= 0 && i < l->n_items) ? &l->items[i] : NULL;
}

const char *ds_view_list_header(const ds_view_list_t *l)
{
    return l != NULL ? arena_text(l, l->header) : "";
}

#define ITEM_TEXT(fn, field)                                   \
    const char *fn(const ds_view_list_t *l, int i)             \
    {                                                          \
        const ds_view_item_t *x = item_at(l, i);               \
        return x != NULL ? arena_text(l, x->field) : "";       \
    }

ITEM_TEXT(ds_view_item_title, title)
ITEM_TEXT(ds_view_item_subtitle, subtitle)
ITEM_TEXT(ds_view_item_icon, icon)
ITEM_TEXT(ds_view_item_badge, badge)

const char *ds_view_item_action(const ds_view_list_t *l, int i)
{
    const ds_view_item_t *x = item_at(l, i);
    return x != NULL && x->has_action ? arena_text(l, x->action) : "";
}

const char *ds_view_item_params(const ds_view_list_t *l, int i)
{
    const ds_view_item_t *x = item_at(l, i);
    return x != NULL && x->has_action ? arena_text(l, x->params) : "";
}

bool ds_view_item_has_action(const ds_view_list_t *l, int i)
{
    const ds_view_item_t *x = item_at(l, i);
    return x != NULL && x->has_action;
}

int32_t ds_view_parse_value(ds_view_value_t *d, const cJSON *data)
{
    COPY_STR(data, "label", d->label);
    COPY_STR(data, "value", d->value);
    COPY_STR(data, "detail", d->detail);
    d->count = get_count(data, "count", &d->has_count);
    return d->has_count ? d->count : -1;
}

int32_t ds_view_parse_counter(ds_view_counter_t *d, const cJSON *data)
{
    bool has;
    d->count = get_count(data, "count", &has);
    COPY_STR(data, "label", d->label);
    return has ? d->count : -1;
}
