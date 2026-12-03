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

/* Index of a name in layout.topics, DS_LAYOUT_NO_TOPIC when it is not listed. */
static uint8_t topic_index(const ds_layout_t *l, const char *name)
{
    for (int32_t i = 0; i < l->n_topics; i++) {
        if (strcmp(l->topics[i], name) == 0) {
            return (uint8_t)i;
        }
    }
    return DS_LAYOUT_NO_TOPIC;
}

/* An option value from a fixed set: 0 when absent, -1 when unknown (or not a string). */
static int option_value(const cJSON *options, const char *key, const char *const *names, int n)
{
    const cJSON *it = get(options, key);
    if (it == NULL || cJSON_IsNull(it)) {
        return 0;
    }
    if (!cJSON_IsString(it)) {
        return -1;
    }
    for (int i = 0; i < n; i++) {
        if (strcmp(it->valuestring, names[i]) == 0) {
            return i + 1;
        }
    }
    return -1;
}

static const char *const k_agents[] = {"claude", "codex"};
static const char *const k_apps[] = {"messenger", "whatsapp"};

/*
 * A widget: false only for a structure bound (not an object, a position outside the grid).
 * A type or options over the display's bounds keep the widget as unavailable (OTHER).
 */
static bool parse_widget(ds_layout_widget_t *w, const cJSON *obj, const ds_layout_t *l)
{
    if (!cJSON_IsObject(obj) || !int_pair(get(obj, "at"), 0, DS_LAYOUT_MAX_GRID - 1, w->at) ||
        !int_pair(get(obj, "size"), 1, DS_LAYOUT_MAX_GRID, w->size)) {
        return false;
    }
    if (w->at[0] + w->size[0] > l->cols || w->at[1] + w->size[1] > l->rows) {
        return false;
    }
    w->available = cJSON_IsTrue(get(obj, "available"));
    w->reason = (uint8_t)parse_reason(get_cstr(obj, "reason"));

    bool fits = copy_exact(w->type, sizeof(w->type), get_cstr(obj, "type"), false);
    const cJSON *options = get(obj, "options");
    int agent = option_value(options, "agent", k_agents, 2);
    int app = option_value(options, "app", k_apps, 2);
    fits = fits && agent >= 0 && app >= 0;
    w->agent = (uint8_t)(agent > 0 ? agent : 0);
    w->app = (uint8_t)(app > 0 ? app : 0);

    const cJSON *topics = get_arr(obj, "topics");
    const cJSON *it;
    cJSON_ArrayForEach(it, topics)
    {
        if (w->n_topics >= DS_LAYOUT_WIDGET_TOPICS || !cJSON_IsString(it) ||
            strlen(it->valuestring) >= DS_STR_TOPIC) {
            fits = false;
            break;
        }
        w->topics[w->n_topics++] = topic_index(l, it->valuestring);
    }
    if (topics == NULL) {
        fits = false;
    }
    if (!fits) {
        w->type[0] = '\0';
        w->n_topics = 0;
        w->available = false;
        if (w->reason == DS_LAYOUT_REASON_NONE) {
            w->reason = DS_LAYOUT_REASON_OTHER;
        }
    }
    return true;
}

static bool parse_screen(ds_layout_screen_t *s, const cJSON *obj, const ds_layout_t *l)
{
    if (!cJSON_IsObject(obj) || !copy_exact(s->name, sizeof(s->name), get_cstr(obj, "name"), false) ||
        utf8_chars(s->name) > DS_LAYOUT_NAME_CHARS) {
        return false;
    }
    /* An icon or color that does not fit: empty (the default look). */
    if (!copy_exact(s->icon, sizeof(s->icon), get_cstr(obj, "icon"), true)) {
        s->icon[0] = '\0';
    }
    if (!copy_exact(s->color, sizeof(s->color), get_cstr(obj, "color"), true)) {
        s->color[0] = '\0';
    }
    const cJSON *widgets = get_arr(obj, "widgets");
    if (widgets == NULL) {
        return false;
    }
    const cJSON *it;
    cJSON_ArrayForEach(it, widgets)
    {
        if (s->n_widgets >= DS_LAYOUT_MAX_WIDGETS || !parse_widget(&s->widgets[s->n_widgets], it, l)) {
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

/* A bar entry: false only for a screen index out of range; a topic that does not fit gives OTHER. */
static bool parse_bar_entry(ds_layout_bar_t *b, const cJSON *obj, int32_t n_screens)
{
    if (!screen_index(get(obj, "screen"), n_screens, &b->screen)) {
        return false;
    }
    const char *kind = get_cstr(obj, "kind");
    b->kind = DS_LAYOUT_BAR_OTHER;
    for (size_t i = 0; kind != NULL && i < sizeof(k_bar_kinds) / sizeof(k_bar_kinds[0]); i++) {
        if (strcmp(kind, k_bar_kinds[i].name) == 0) {
            b->kind = k_bar_kinds[i].kind;
            break;
        }
    }
    if (!copy_exact(b->topic, sizeof(b->topic), get_cstr(obj, "topic"), false)) {
        b->topic[0] = '\0';
        b->kind = DS_LAYOUT_BAR_OTHER;
    }
    return true;
}

/* layout.topics: at most DS_LAYOUT_MAX_TOPICS entries; a name that does not fit is left out. */
static bool parse_layout_topics(ds_layout_t *l, const cJSON *arr)
{
    if (arr == NULL || cJSON_GetArraySize(arr) > DS_LAYOUT_MAX_TOPICS) {
        return false;
    }
    const cJSON *it;
    cJSON_ArrayForEach(it, arr)
    {
        if (cJSON_IsString(it) && copy_exact(l->topics[l->n_topics], DS_STR_TOPIC, it->valuestring, false)) {
            l->n_topics++;
        }
    }
    return true;
}

/* `carousel`: both fields valid, or the default (auto-advance every 15 s). */
static void parse_carousel(ds_layout_t *l, const cJSON *carousel)
{
    const cJSON *on = get(carousel, "auto_advance");
    int32_t seconds;
    if (cJSON_IsBool(on) && int_in(get(carousel, "interval_s"), 1, DS_LAYOUT_ADVANCE_MAX_S, &seconds)) {
        l->auto_advance = cJSON_IsTrue(on);
        l->advance_ms = (uint32_t)seconds * 1000u;
    } else {
        l->auto_advance = true;
        l->advance_ms = DS_LAYOUT_ADVANCE_MS;
    }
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

    /* Topics first: widgets refer to them by index. */
    if (!parse_layout_topics(l, get_arr(data, "topics"))) {
        return false;
    }
    const cJSON *screens = get_arr(data, "screens");
    if (screens == NULL) {
        return false;
    }
    const cJSON *it;
    cJSON_ArrayForEach(it, screens)
    {
        if (l->n_screens >= DS_LAYOUT_MAX_SCREENS || !parse_screen(&l->screens[l->n_screens], it, l)) {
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

    parse_carousel(l, get(data, "carousel"));
    return screen_index(get(data, "macros_screen"), l->n_screens, &l->macros_screen);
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

const char *ds_layout_widget_topic(const ds_layout_t *l, const ds_layout_widget_t *w, int i)
{
    if (l == NULL || w == NULL || i < 0 || i >= w->n_topics || w->topics[i] >= l->n_topics) {
        return NULL;
    }
    return l->topics[w->topics[i]];
}
