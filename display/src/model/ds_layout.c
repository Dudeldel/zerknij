/* Parser of the layout topic (description in ds_layout.h). */
#include "model/ds_layout.h"

#include <string.h>

#include "cJSON.h"
#include "model/ds_text.h"

static const cJSON *get(const cJSON *obj, const char *key)
{
    return cJSON_IsObject(obj) ? cJSON_GetObjectItemCaseSensitive(obj, key) : NULL;
}

static const cJSON *get_arr(const cJSON *obj, const char *key)
{
    const cJSON *it = get(obj, key);
    return cJSON_IsArray(it) ? it : NULL;
}

static const char *get_cstr(const cJSON *obj, const char *key)
{
    const cJSON *it = get(obj, key);
    return cJSON_IsString(it) ? it->valuestring : NULL;
}

/*
 * A text that must fit unchanged (valid UTF-8, shorter than cap). NULL gives an empty
 * string when optional, otherwise false.
 */
static bool copy_exact(char *dst, size_t cap, const char *src, bool optional)
{
    dst[0] = '\0';
    if (src == NULL) {
        return optional;
    }
    if (strlen(src) >= cap) {
        return false;
    }
    ds_text_copy(dst, cap, src);
    return strcmp(dst, src) == 0;
}

/* Characters (code points) of valid UTF-8. */
static size_t utf8_chars(const char *s)
{
    size_t n = 0;
    for (const unsigned char *p = (const unsigned char *)s; *p != '\0'; p++) {
        n += (*p & 0xC0u) != 0x80u;
    }
    return n;
}

/* An integer in [lo, hi]. */
static bool int_in(const cJSON *it, int32_t lo, int32_t hi, int32_t *out)
{
    if (!cJSON_IsNumber(it)) {
        return false;
    }
    double d = it->valuedouble;
    if (!(d >= (double)lo && d <= (double)hi) || (double)(int32_t)d != d) {
        return false;
    }
    *out = (int32_t)d;
    return true;
}

/* A screen index or null (-1): an index must name one of n screens. */
static bool screen_index(const cJSON *it, int32_t n, int32_t *out)
{
    if (it == NULL || cJSON_IsNull(it)) {
        *out = -1;
        return true;
    }
    return int_in(it, 0, n - 1, out);
}

/* A pair [a, b] of integers in [lo, hi]. */
static bool int_pair(const cJSON *arr, int32_t lo, int32_t hi, uint8_t out[2])
{
    if (!cJSON_IsArray(arr) || cJSON_GetArraySize(arr) != 2) {
        return false;
    }
    for (int i = 0; i < 2; i++) {
        int32_t v;
        if (!int_in(cJSON_GetArrayItem(arr, i), lo, hi, &v)) {
            return false;
        }
        out[i] = (uint8_t)v;
    }
    return true;
}

/* A list of topic names (each unchanged) into names[max]; false over max. */
static bool parse_topics(char (*names)[DS_STR_TOPIC], int32_t max, int32_t *n, const cJSON *arr)
{
    if (arr == NULL) {
        return false;
    }
    const cJSON *it;
    cJSON_ArrayForEach(it, arr)
    {
        if (*n >= max || !cJSON_IsString(it) ||
            !copy_exact(names[*n], DS_STR_TOPIC, it->valuestring, false)) {
            return false;
        }
        (*n)++;
    }
    return true;
}

static ds_layout_reason_t parse_reason(const char *reason)
{
    if (reason == NULL) {
        return DS_LAYOUT_REASON_NONE;
    }
    if (strcmp(reason, "unknown_type") == 0) {
        return DS_LAYOUT_REASON_UNKNOWN_TYPE;
    }
    if (strcmp(reason, "module_off") == 0) {
        return DS_LAYOUT_REASON_MODULE_OFF;
    }
    return DS_LAYOUT_REASON_OTHER;
}

static bool parse_widget(ds_layout_widget_t *w, const cJSON *obj, int32_t cols, int32_t rows)
{
    if (!cJSON_IsObject(obj) || !copy_exact(w->type, sizeof(w->type), get_cstr(obj, "type"), false) ||
        !int_pair(get(obj, "at"), 0, DS_LAYOUT_MAX_GRID - 1, w->at) ||
        !int_pair(get(obj, "size"), 1, DS_LAYOUT_MAX_GRID, w->size)) {
        return false;
    }
    if (w->at[0] + w->size[0] > cols || w->at[1] + w->size[1] > rows) {
        return false;
    }
    const cJSON *options = get(obj, "options");
    if (!copy_exact(w->agent, sizeof(w->agent), get_cstr(options, "agent"), true) ||
        !copy_exact(w->app, sizeof(w->app), get_cstr(options, "app"), true) ||
        !copy_exact(w->topic, sizeof(w->topic), get_cstr(options, "topic"), true)) {
        return false;
    }
    if (!parse_topics(w->topics, DS_LAYOUT_WIDGET_TOPICS, &w->n_topics, get_arr(obj, "topics"))) {
        return false;
    }
    w->available = cJSON_IsTrue(get(obj, "available"));
    w->reason = parse_reason(get_cstr(obj, "reason"));
    return true;
}

static bool parse_screen(ds_layout_screen_t *s, const cJSON *obj, int32_t cols, int32_t rows)
{
    if (!cJSON_IsObject(obj) || !copy_exact(s->name, sizeof(s->name), get_cstr(obj, "name"), false) ||
        utf8_chars(s->name) > DS_LAYOUT_NAME_CHARS ||
        !copy_exact(s->icon, sizeof(s->icon), get_cstr(obj, "icon"), false) ||
        !copy_exact(s->color, sizeof(s->color), get_cstr(obj, "color"), true)) {
        return false;
    }
    const cJSON *widgets = get_arr(obj, "widgets");
    if (widgets == NULL) {
        return false;
    }
    const cJSON *it;
    cJSON_ArrayForEach(it, widgets)
    {
        if (s->n_widgets >= DS_LAYOUT_MAX_WIDGETS ||
            !parse_widget(&s->widgets[s->n_widgets], it, cols, rows)) {
            return false;
        }
        s->n_widgets++;
    }
    return true;
}

static const struct {
    const char *name;
    ds_layout_bar_kind_t kind;
} k_bar_kinds[] = {
    {"mail", DS_LAYOUT_BAR_MAIL},
    {"chats", DS_LAYOUT_BAR_CHATS},
    {"messengers", DS_LAYOUT_BAR_MESSENGERS},
    {"jira", DS_LAYOUT_BAR_JIRA},
    {"bitbucket", DS_LAYOUT_BAR_BITBUCKET},
    {"counter", DS_LAYOUT_BAR_COUNTER},
};

static bool parse_bar_entry(ds_layout_bar_t *b, const cJSON *obj, int32_t n_screens)
{
    const char *kind = get_cstr(obj, "kind");
    if (kind == NULL || !copy_exact(b->topic, sizeof(b->topic), get_cstr(obj, "topic"), false) ||
        !screen_index(get(obj, "screen"), n_screens, &b->screen)) {
        return false;
    }
    b->kind = DS_LAYOUT_BAR_OTHER;
    for (size_t i = 0; i < sizeof(k_bar_kinds) / sizeof(k_bar_kinds[0]); i++) {
        if (strcmp(kind, k_bar_kinds[i].name) == 0) {
            b->kind = k_bar_kinds[i].kind;
            break;
        }
    }
    return true;
}

static bool parse(ds_layout_t *l, const cJSON *data)
{
    int32_t version;
    if (!cJSON_IsObject(data) || !int_in(get(data, "version"), 1, 1, &version)) {
        return false;
    }
    const cJSON *grid = get(data, "grid");
    if (!int_in(get(grid, "cols"), 1, DS_LAYOUT_MAX_GRID, &l->cols) ||
        !int_in(get(grid, "rows"), 1, DS_LAYOUT_MAX_GRID, &l->rows)) {
        return false;
    }

    const cJSON *screens = get_arr(data, "screens");
    if (screens == NULL) {
        return false;
    }
    const cJSON *it;
    cJSON_ArrayForEach(it, screens)
    {
        if (l->n_screens >= DS_LAYOUT_MAX_SCREENS ||
            !parse_screen(&l->screens[l->n_screens], it, l->cols, l->rows)) {
            return false;
        }
        l->n_screens++;
    }

    const cJSON *bar = get_arr(data, "bar");
    if (bar == NULL) {
        return false;
    }
    cJSON_ArrayForEach(it, bar)
    {
        if (l->n_bar >= DS_LAYOUT_MAX_BAR || !parse_bar_entry(&l->bar[l->n_bar], it, l->n_screens)) {
            return false;
        }
        l->n_bar++;
    }

    return screen_index(get(data, "macros_screen"), l->n_screens, &l->macros_screen) &&
           parse_topics(l->topics, DS_LAYOUT_MAX_TOPICS, &l->n_topics, get_arr(data, "topics"));
}

bool ds_layout_parse(ds_layout_t *out, const cJSON *data)
{
    memset(out, 0, sizeof(*out));
    if (!parse(out, data)) {
        memset(out, 0, sizeof(*out));
        return false;
    }
    return true;
}

bool ds_layout_lists(const ds_layout_t *l, const char *topic)
{
    if (l == NULL || topic == NULL) {
        return false;
    }
    for (int32_t i = 0; i < l->n_topics; i++) {
        if (strcmp(l->topics[i], topic) == 0) {
            return true;
        }
    }
    return false;
}
