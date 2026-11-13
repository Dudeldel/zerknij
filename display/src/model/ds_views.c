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

/* The item's action: a name and a parameters object that fit unchanged, or none. */
static void parse_action(ds_view_item_t *x, const cJSON *action)
{
    if (!cJSON_IsObject(action)) {
        return;
    }
    if (!copy_exact(x->action, sizeof(x->action), get_cstr(action, "name")) || x->action[0] == '\0') {
        x->action[0] = '\0';
        return;
    }
    const cJSON *params = get(action, "params");
    if (params == NULL || cJSON_IsNull(params)) {
        memcpy(x->params, "{}", 3);
    } else if (cJSON_IsObject(params)) {
        char *text = cJSON_PrintUnformatted(params);
        bool fits = text != NULL && copy_exact(x->params, sizeof(x->params), text);
        cJSON_free(text);
        if (!fits) {
            x->action[0] = '\0';
            x->params[0] = '\0';
            return;
        }
    } else {
        x->action[0] = '\0';
        return;
    }
    x->has_action = true;
}

int32_t ds_view_parse_list(ds_view_list_t *d, const cJSON *data)
{
    COPY_STR(data, "header", d->header);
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
        COPY_STR(it, "title", x->title);
        COPY_STR(it, "subtitle", x->subtitle);
        copy_exact(x->icon, sizeof(x->icon), get_cstr(it, "icon"));
        COPY_STR(it, "badge", x->badge);
        parse_action(x, get(it, "action"));
    }
    d->count = get_count(data, "count", &d->has_count);
    return d->has_count ? d->count : -1;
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
