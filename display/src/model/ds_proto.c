/*
 * Parser of daemon messages (description in ds_proto.h).
 *
 * Robustness rules: every field read checks the cJSON type, numbers are range-checked
 * before casting (no UB), texts go through ds_text_copy,
 * lists are trimmed to the DS_MAX_* constants. A message is rejected before
 * the first change to the model.
 */
#include "model/ds_proto.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "model/ds_text.h"
#include "model/ds_time.h"

/*
 * Topics visible outside active (TopicSpec.lock="visible" in the daemon's catalog.py).
 * Views are not, whatever their source, deliberately: outside active a view is stored only
 * as redacted with its count, even when its source is visible (e.g. view.weather.value).
 * Fail-closed, since the display does not know a view's source policy; the daemon sends a
 * snapshot on unlock, which fills the views again.
 */
static bool kind_visible(ds_topic_kind_t kind)
{
    return kind == DS_TK_CLOCK || kind == DS_TK_SESSION || kind == DS_TK_WEATHER ||
           kind == DS_TK_HEALTH || kind == DS_TK_LAYOUT;
}

/* Integers exactly representable in a double. */
#define MAX_SAFE_INT 9007199254740992.0

/* --- field reading -------------------------------------------------------- */

static const cJSON *get(const cJSON *obj, const char *key)
{
    return cJSON_IsObject(obj) ? cJSON_GetObjectItemCaseSensitive(obj, key) : NULL;
}

static const cJSON *get_obj(const cJSON *obj, const char *key)
{
    const cJSON *it = get(obj, key);
    return cJSON_IsObject(it) ? it : NULL;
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

static void copy_str(const cJSON *obj, const char *key, char *dst, size_t cap)
{
    ds_text_copy(dst, cap, get_cstr(obj, key));
}

#define COPY_STR(obj, key, dst) copy_str((obj), (key), (dst), sizeof(dst))

/*
 * Text that must pass unchanged (action id, cover art URL): too long
 * or with invalid UTF-8 gives an empty string instead of a trimmed one.
 */
static void copy_exact(const char *src, char *dst, size_t cap)
{
    dst[0] = '\0';
    if (src == NULL || strlen(src) >= cap) {
        return;
    }
    ds_text_copy(dst, cap, src);
    if (strcmp(dst, src) != 0) {
        dst[0] = '\0';
    }
}

#define COPY_ID(obj, key, dst) copy_exact(get_cstr((obj), (key)), (dst), sizeof(dst))

/* Integer in the range [lo, hi]; a fraction, infinity and other types give false. */
static bool int_in_range(const cJSON *it, double lo, double hi, int64_t *out)
{
    if (!cJSON_IsNumber(it)) {
        return false;
    }
    double d = it->valuedouble;
    if (!(d >= lo && d <= hi)) { /* also NaN */
        return false;
    }
    int64_t v = (int64_t)d;
    if ((double)v != d) {
        return false;
    }
    *out = v;
    return true;
}

static int32_t get_i32(const cJSON *obj, const char *key)
{
    int64_t v = 0;
    return int_in_range(get(obj, key), (double)INT32_MIN, (double)INT32_MAX, &v) ? (int32_t)v : 0;
}

/* Like get_i32, and *has says whether the value was a valid number (null and missing: false). */
static int32_t get_i32_opt(const cJSON *obj, const char *key, bool *has)
{
    int64_t v = 0;
    *has = int_in_range(get(obj, key), (double)INT32_MIN, (double)INT32_MAX, &v);
    return *has ? (int32_t)v : 0;
}

static int64_t get_i64(const cJSON *obj, const char *key)
{
    int64_t v = 0;
    return int_in_range(get(obj, key), -MAX_SAFE_INT, MAX_SAFE_INT, &v) ? v : 0;
}

/* Counter: an integer from 0 to INT32_MAX or -1. */
static int32_t count_value(const cJSON *it)
{
    int64_t v = 0;
    return int_in_range(it, 0.0, (double)INT32_MAX, &v) ? (int32_t)v : -1;
}

static double get_f64_opt(const cJSON *obj, const char *key, bool *has)
{
    const cJSON *it = get(obj, key);
    *has = cJSON_IsNumber(it) && isfinite(it->valuedouble);
    return *has ? it->valuedouble : 0.0;
}

static double get_f64(const cJSON *obj, const char *key)
{
    bool has;
    return get_f64_opt(obj, key, &has);
}

static bool get_bool(const cJSON *obj, const char *key)
{
    return cJSON_IsTrue(get(obj, key));
}

static int64_t get_time(const cJSON *obj, const char *key)
{
    int64_t v = 0;
    return ds_iso8601_to_epoch(get_cstr(obj, key), &v) ? v : 0;
}

/* Length of a list from the protocol as the gate counter; -1 when the field is not a list. */
static int32_t list_count(const cJSON *arr)
{
    if (!cJSON_IsArray(arr)) {
        return -1;
    }
    int n = cJSON_GetArraySize(arr);
    return n < 0 ? -1 : (int32_t)n;
}

/* Sum of counters; -1 when any is invalid or the sum exceeds int32. */
static int32_t count_sum(int64_t a, int64_t b)
{
    if (a < 0 || b < 0 || a + b > INT32_MAX) {
        return -1;
    }
    return (int32_t)(a + b);
}

/* First object starting from it inclusive; list elements that are not objects are skipped. */
static const cJSON *skip_to_object(const cJSON *it)
{
    while (it != NULL && !cJSON_IsObject(it)) {
        it = it->next;
    }
    return it;
}

static const cJSON *first_object(const cJSON *arr)
{
    return cJSON_IsArray(arr) ? skip_to_object(arr->child) : NULL;
}

/*
 * Iteration over the objects of a list, at most max elements. In the loop body n is
 * the index of the current element; after each object n grows by 1.
 */
#define FOR_OBJECTS(it, arr, n, max) \
    for ((it) = first_object(arr); (it) != NULL && (n) < (max); (it) = skip_to_object((it)->next), (n)++)

/* --- topics ---------------------------------------------------------------- */

static void parse_session(ds_session_t *d, const cJSON *data)
{
    COPY_STR(data, "state", d->state);
    d->since = get_time(data, "since");
}

static void parse_clock(ds_clock_t *d, const cJSON *data)
{
    COPY_STR(data, "iso", d->iso);
    COPY_STR(data, "date", d->date);
    COPY_STR(data, "time", d->time);
    COPY_STR(data, "weekday", d->weekday);
    d->epoch = get_i64(data, "epoch");
    COPY_STR(data, "tz", d->tz);
}

static void parse_weather(ds_weather_t *d, const cJSON *data)
{
    d->temp_c = get_f64(data, "temp_c");
    d->apparent_c = get_f64(data, "apparent_c");
    d->weather_code = get_i32(data, "weather_code");
    COPY_STR(data, "description", d->description);
    d->is_day = get_bool(data, "is_day");
    d->wind_kmh = get_f64(data, "wind_kmh");

    const cJSON *today = get_obj(data, "today");
    d->today.min_c = get_f64(today, "min_c");
    d->today.max_c = get_f64(today, "max_c");
    d->today.precip_prob_pct = get_i32_opt(today, "precip_prob_pct", &d->today.has_precip_prob_pct);
    d->today.sunrise = get_time(today, "sunrise");
    d->today.sunset = get_time(today, "sunset");

    const cJSON *it;
    FOR_OBJECTS(it, get_arr(data, "hours"), d->n_hours, DS_MAX_HOURS)
    {
        ds_weather_hour_t *h = &d->hours[d->n_hours];
        h->time = get_time(it, "time");
        h->temp_c = get_f64(it, "temp_c");
        h->weather_code = get_i32(it, "weather_code");
        h->precip_prob_pct = get_i32_opt(it, "precip_prob_pct", &h->has_precip_prob_pct);
    }
}

static int32_t parse_jira(ds_jira_t *d, const cJSON *data)
{
    const cJSON *it;
    FOR_OBJECTS(it, get_arr(data, "issues"), d->n_issues, DS_MAX_ITEMS)
    {
        ds_jira_issue_t *x = &d->issues[d->n_issues];
        COPY_ID(it, "key", x->key);
        COPY_STR(it, "summary", x->summary);
        COPY_STR(it, "status", x->status);
        COPY_STR(it, "type", x->type);
        COPY_STR(it, "priority", x->priority);
        COPY_STR(it, "project", x->project);
        x->updated_at = get_time(it, "updated_at");
    }

    /* counts: {<status>: n}; the gate counter is the sum of all values. */
    const cJSON *counts = get_obj(data, "counts");
    if (counts == NULL) {
        return -1;
    }
    int64_t total = 0;
    cJSON_ArrayForEach(it, counts)
    {
        int32_t n = count_value(it);
        if (d->n_counts < DS_MAX_ITEMS) {
            ds_jira_count_t *c = &d->counts[d->n_counts++];
            ds_text_copy(c->status, sizeof(c->status), it->string);
            c->n = n < 0 ? 0 : n;
        }
        if (total >= 0) {
            total = n < 0 ? -1 : count_sum(total, n);
        }
    }
    return (int32_t)total;
}

static int32_t parse_bitbucket(ds_bitbucket_t *d, const cJSON *data)
{
    const cJSON *reviews = get_arr(data, "reviews");
    const cJSON *it;
    FOR_OBJECTS(it, reviews, d->n_reviews, DS_MAX_ITEMS)
    {
        ds_bitbucket_review_t *x = &d->reviews[d->n_reviews];
        COPY_ID(it, "id", x->id);
        COPY_STR(it, "repo", x->repo);
        x->number = get_i32(it, "number");
        COPY_STR(it, "title", x->title);
        COPY_STR(it, "author", x->author);
        COPY_STR(it, "source_branch", x->source_branch);
        COPY_STR(it, "destination_branch", x->destination_branch);
        x->created_at = get_time(it, "created_at");
        x->updated_at = get_time(it, "updated_at");
        x->draft = get_bool(it, "draft");
        COPY_STR(it, "my_state", x->my_state);
        x->approvals = get_i32(it, "approvals");
        x->reviewers_count = get_i32(it, "reviewers_count");
        x->comment_count = get_i32(it, "comment_count");
    }
    return list_count(reviews);
}

static int32_t parse_calendar(ds_calendar_t *d, const cJSON *data)
{
    const cJSON *events = get_arr(data, "events");
    const cJSON *it;
    FOR_OBJECTS(it, events, d->n_events, DS_MAX_ITEMS)
    {
        ds_calendar_event_t *x = &d->events[d->n_events];
        COPY_ID(it, "id", x->id);
        COPY_STR(it, "title", x->title);
        x->start = get_time(it, "start");
        x->end = get_time(it, "end");
        const char *meet = get_cstr(it, "meet_url");
        x->has_meet = meet != NULL && meet[0] != '\0';
        COPY_STR(it, "organizer", x->organizer);
        COPY_STR(it, "my_response", x->my_response);
        x->ongoing = get_bool(it, "ongoing");
    }
    COPY_ID(data, "next_id", d->next_id);
    return list_count(events);
}

/* last of a chat or space (object or null). */
static void parse_chat_last(ds_chat_last_t *x, const cJSON *it)
{
    const cJSON *last = get_obj(it, "last");
    x->present = last != NULL;
    COPY_STR(last, "sender", x->sender);
    COPY_STR(last, "text", x->text);
    x->at = get_time(last, "at");
}

static int32_t parse_chat(ds_chat_t *d, const cJSON *data)
{
    const cJSON *total = get(data, "unread_total");
    d->unread_total = get_i32(data, "unread_total");
    const cJSON *it;
    FOR_OBJECTS(it, get_arr(data, "spaces"), d->n_spaces, DS_MAX_ITEMS)
    {
        ds_chat_space_t *x = &d->spaces[d->n_spaces];
        COPY_ID(it, "id", x->id);
        COPY_STR(it, "name", x->name);
        COPY_STR(it, "kind", x->kind);
        x->unread = get_i32(it, "unread");
        parse_chat_last(&x->last, it);
    }
    return count_value(total);
}

static int32_t parse_tasks(ds_tasks_t *d, const cJSON *data)
{
    const cJSON *tasks = get_arr(data, "tasks");
    const cJSON *it;
    FOR_OBJECTS(it, tasks, d->n_tasks, DS_MAX_ITEMS)
    {
        ds_task_t *x = &d->tasks[d->n_tasks];
        COPY_ID(it, "id", x->id);
        COPY_ID(it, "list_id", x->list_id);
        COPY_STR(it, "list_title", x->list_title);
        COPY_STR(it, "title", x->title);
        COPY_STR(it, "due", x->due);
        COPY_STR(it, "notes_preview", x->notes_preview);
    }
    return list_count(tasks);
}

/* claude_sessions and codex_sessions (cwd is optional: Codex items have none). */
static int32_t parse_agent_sessions(ds_agent_sessions_t *d, const cJSON *data)
{
    const cJSON *sessions = get_arr(data, "sessions");
    const cJSON *it;
    FOR_OBJECTS(it, sessions, d->n_sessions, DS_MAX_ITEMS)
    {
        ds_agent_session_t *x = &d->sessions[d->n_sessions];
        COPY_ID(it, "id", x->id);
        COPY_STR(it, "project", x->project);
        COPY_STR(it, "cwd", x->cwd);
        COPY_STR(it, "state", x->state);
        x->since = get_time(it, "since");
    }
    return list_count(sessions);
}

static void parse_usage_window(ds_usage_window_t *w, const cJSON *obj)
{
    w->present = obj != NULL;
    w->used_pct = get_f64_opt(obj, "used_pct", &w->has_used_pct);
    w->resets_at = get_time(obj, "resets_at");
}

static void parse_usage_stat(ds_usage_stat_t *s, const cJSON *obj)
{
    s->present = obj != NULL;
    s->tokens = get_i64(obj, "tokens");
    s->cost_usd = get_f64(obj, "cost_usd");
}

/* claude_usage and codex_usage: the 5-hour window under five_hour_key ("session_5h" for Claude,
 * "five_hour" for Codex) and the weekly window. */
static void parse_agent_usage(ds_agent_usage_t *d, const cJSON *data, const char *five_hour_key)
{
    parse_usage_window(&d->five_hour, get_obj(data, five_hour_key));
    parse_usage_window(&d->weekly, get_obj(data, "weekly"));
}

/* Claude's usage statistics (Codex has none, so its stats stay missing). */
static void parse_usage_stats(ds_usage_stats_t *d, const cJSON *data)
{
    const cJSON *stats = get_obj(data, "stats");
    d->present = stats != NULL;
    parse_usage_stat(&d->today, get_obj(stats, "today"));
    parse_usage_stat(&d->month, get_obj(stats, "month"));
}

static int32_t parse_messengers(ds_messengers_t *d, const cJSON *data)
{
    const cJSON *messenger = get_obj(data, "messenger");
    const cJSON *whatsapp = get_obj(data, "whatsapp");
    d->messenger.unread = get_i32(messenger, "unread");
    d->messenger.open = get_bool(messenger, "open");
    d->whatsapp.unread = get_i32(whatsapp, "unread");
    d->whatsapp.open = get_bool(whatsapp, "open");
    /* Like _messengers_count in the daemon: both components must be numbers ≥ 0. */
    return count_sum(count_value(get(messenger, "unread")), count_value(get(whatsapp, "unread")));
}

static int32_t parse_mail(ds_mail_t *d, const cJSON *data)
{
    const cJSON *total = get(data, "unread_total");
    d->unread_total = get_i32(data, "unread_total");
    const cJSON *it;
    FOR_OBJECTS(it, get_arr(data, "accounts"), d->n_accounts, DS_MAX_ACCOUNTS)
    {
        ds_mail_account_t *x = &d->accounts[d->n_accounts];
        COPY_ID(it, "id", x->id);
        COPY_STR(it, "label", x->label);
        COPY_STR(it, "email", x->email);
        x->unread = get_i32(it, "unread");
    }
    FOR_OBJECTS(it, get_arr(data, "messages"), d->n_messages, DS_MAX_ITEMS)
    {
        ds_mail_message_t *x = &d->messages[d->n_messages];
        COPY_ID(it, "id", x->id);
        COPY_ID(it, "account_id", x->account_id);
        COPY_STR(it, "from", x->from);
        COPY_STR(it, "subject", x->subject);
        x->received_at = get_time(it, "received_at");
    }
    return count_value(total);
}

static void parse_media(ds_media_t *d, const cJSON *data)
{
    d->available = get_bool(data, "available");
    COPY_STR(data, "player", d->player);
    COPY_STR(data, "status", d->status);
    COPY_STR(data, "title", d->title);
    COPY_STR(data, "artist", d->artist);
    COPY_STR(data, "album", d->album);
    /* The address is not trimmed: one too long (or with invalid UTF-8) stays empty. */
    COPY_ID(data, "art_url", d->art_url);
}

static void parse_mic(ds_mic_t *d, const cJSON *data)
{
    d->muted = get_bool(data, "muted");
    COPY_STR(data, "source", d->source);
}

static void parse_macros(ds_macros_t *d, const cJSON *data)
{
    const cJSON *it;
    FOR_OBJECTS(it, get_arr(data, "macros"), d->n_macros, DS_MAX_MACROS)
    {
        ds_macro_t *x = &d->macros[d->n_macros];
        COPY_ID(it, "id", x->id);
        COPY_STR(it, "label", x->label);
        COPY_STR(it, "icon", x->icon);
        COPY_STR(it, "color", x->color);
        x->running = get_bool(it, "running");
        const cJSON *last = get_obj(it, "last_run");
        x->last_run.present = last != NULL;
        x->last_run.at = get_time(last, "at");
        x->last_run.ok = get_bool(last, "ok");
        const cJSON *err = get_obj(last, "error");
        x->last_run.error.present = err != NULL;
        COPY_STR(err, "code", x->last_run.error.code);
        COPY_STR(err, "message", x->last_run.error.message);
    }

    /* Favorites: an array that is present (even empty) is the daemon's choice, a missing field is an older daemon.
     * Id like the macro id (too long gives an empty string, not trimmed, so as not to point at a different macro). */
    const cJSON *fav = get_arr(data, "favorites");
    d->favorites_present = fav != NULL;
    const cJSON *f;
    cJSON_ArrayForEach(f, fav)
    {
        if (d->n_favorites >= DS_MAX_FAVORITES) {
            break;
        }
        if (cJSON_IsString(f)) {
            copy_exact(f->valuestring, d->favorites[d->n_favorites], sizeof(d->favorites[0]));
            d->n_favorites++;
        }
    }
}

static void parse_extension(ds_health_extension_t *e, const cJSON *obj)
{
    e->present = obj != NULL;
    e->connected = get_bool(obj, "connected");
    COPY_STR(obj, "version", e->version);
    e->since = get_time(obj, "since");
}

static void parse_health(ds_health_t *d, const cJSON *data)
{
    const cJSON *daemon = get_obj(data, "daemon");
    COPY_STR(daemon, "version", d->daemon.version);
    d->daemon.started_at = get_time(daemon, "started_at");

    const cJSON *detection = get_obj(data, "session_detection");
    COPY_STR(detection, "logind", d->session_detection.logind);
    COPY_STR(detection, "gnome", d->session_detection.gnome);

    const cJSON *ext = get_obj(data, "extensions");
    parse_extension(&d->extensions.chrome, get_obj(ext, "chrome"));
    parse_extension(&d->extensions.thunderbird, get_obj(ext, "thunderbird"));

    const cJSON *it;
    cJSON_ArrayForEach(it, get_obj(data, "sources"))
    {
        ds_topic_t t;
        if (!cJSON_IsObject(it) || !ds_topic_from_name(it->string, &t)) {
            continue;
        }
        ds_health_source_t *s = &d->sources[t];
        s->present = true;
        if (!ds_status_from_name(get_cstr(it, "status"), &s->status)) {
            s->status = DS_ST_NONE;
        }
        s->last_ok_at = get_time(it, "last_ok_at");
        COPY_STR(get_obj(it, "error"), "message", s->error);
    }
}

/* Like chat: running only for JSON true, gate counter from unread. */
static int32_t parse_discord(ds_discord_t *d, const cJSON *data)
{
    d->running = get_bool(data, "running");
    d->unread = get_i32(data, "unread");
    const cJSON *it;
    FOR_OBJECTS(it, get_arr(data, "conversations"), d->n_conversations, DS_MAX_ITEMS)
    {
        ds_discord_conversation_t *x = &d->conversations[d->n_conversations];
        COPY_ID(it, "id", x->id);
        COPY_STR(it, "name", x->name);
        COPY_STR(it, "kind", x->kind);
        x->unread = get_i32(it, "unread");
        parse_chat_last(&x->last, it);
    }
    return count_value(get(data, "unread"));
}

/* --- system ------------------------------------------------------------------ */

/* Percentage: an integer clamped to 0–100; a fraction, null and other types mean none. */
static int32_t pct_value(const cJSON *it)
{
    int64_t v = 0;
    if (!int_in_range(it, (double)INT32_MIN, (double)INT32_MAX, &v)) {
        return DS_SYSTEM_NONE;
    }
    return (int32_t)(v < 0 ? 0 : (v > 100 ? 100 : v));
}

/* Temperature in °C: an integer from −50..150, otherwise none. */
static int32_t celsius_value(const cJSON *it)
{
    int64_t v = 0;
    return int_in_range(it, -50.0, 150.0, &v) ? (int32_t)v : DS_SYSTEM_NONE;
}

/* Speed in B/s: an integer ≥ 0 clamped to INT32_MAX; negative, a fraction and other types mean none. */
static int32_t rate_value(const cJSON *it)
{
    if (!cJSON_IsNumber(it)) {
        return DS_SYSTEM_NONE;
    }
    double d = it->valuedouble;
    if (!isfinite(d) || d < 0.0 || d != floor(d)) {
        return DS_SYSTEM_NONE;
    }
    return d >= (double)INT32_MAX ? INT32_MAX : (int32_t)d;
}

/* Bytes: an integer from 0..2^53, otherwise 0. */
static uint64_t bytes_value(const cJSON *it)
{
    int64_t v = 0;
    return int_in_range(it, 0.0, MAX_SAFE_INT, &v) ? (uint64_t)v : 0u;
}

static uint64_t get_bytes(const cJSON *obj, const char *key)
{
    return bytes_value(get(obj, key));
}

/* Series from an array: the last DS_SYSTEM_POINTS elements are kept; a non-array gives n = 0. */
static void parse_series(ds_series_t *dst, const cJSON *arr, int32_t (*value)(const cJSON *))
{
    dst->n = 0;
    if (!cJSON_IsArray(arr)) {
        return;
    }
    int total = cJSON_GetArraySize(arr);
    const cJSON *it = arr->child;
    for (int skip = total - DS_SYSTEM_POINTS; skip > 0 && it != NULL; skip--) {
        it = it->next;
    }
    for (; it != NULL && dst->n < DS_SYSTEM_POINTS; it = it->next) {
        dst->v[dst->n++] = value(it);
    }
}

static void parse_system(ds_system_t *d, const cJSON *data)
{
    /* A missing field means no value, never zero or a leftover from the previous topic. */
    d->cpu_pct = DS_SYSTEM_NONE;
    d->mem_pct = DS_SYSTEM_NONE;
    d->temp_c = DS_SYSTEM_NONE;
    d->net_down = DS_SYSTEM_NONE;
    d->net_up = DS_SYSTEM_NONE;
    d->disk_pct = DS_SYSTEM_NONE;

    const cJSON *cpu = get_obj(data, "cpu");
    d->cpu_pct = pct_value(get(cpu, "pct"));
    parse_series(&d->cpu_history, get(cpu, "history"), pct_value);

    const cJSON *mem = get_obj(data, "memory");
    d->mem_pct = pct_value(get(mem, "pct"));
    d->mem_used = get_bytes(mem, "used_bytes");
    d->mem_total = get_bytes(mem, "total_bytes");
    d->swap_used = get_bytes(mem, "swap_used_bytes");
    d->swap_total = get_bytes(mem, "swap_total_bytes");
    parse_series(&d->mem_history, get(mem, "history"), pct_value);

    const cJSON *temp = get_obj(data, "temperature");
    d->temp_present = temp != NULL;
    d->temp_c = celsius_value(get(temp, "celsius"));
    parse_series(&d->temp_history, get(temp, "history"), celsius_value);

    const cJSON *net = get_obj(data, "network");
    d->net_down = rate_value(get(net, "down_bytes_per_s"));
    d->net_up = rate_value(get(net, "up_bytes_per_s"));
    parse_series(&d->net_down_history, get(net, "down_history"), rate_value);
    parse_series(&d->net_up_history, get(net, "up_history"), rate_value);

    const cJSON *disk = get_obj(data, "disk");
    d->disk_present = disk != NULL;
    COPY_STR(disk, "path", d->disk_path);
    d->disk_pct = pct_value(get(disk, "pct"));
    d->disk_used = get_bytes(disk, "used_bytes");
    d->disk_total = get_bytes(disk, "total_bytes");

    /* Process lists: only objects with a non-empty name, at most DS_SYSTEM_TOP. */
    const cJSON *procs = get_obj(data, "processes");
    const cJSON *it;
    cJSON_ArrayForEach(it, get_arr(procs, "top_cpu"))
    {
        if (d->n_top_cpu >= DS_SYSTEM_TOP) {
            break;
        }
        const char *name = get_cstr(it, "name");
        if (!cJSON_IsObject(it) || name == NULL || name[0] == '\0') {
            continue;
        }
        ds_top_cpu_t *x = &d->top_cpu[d->n_top_cpu++];
        COPY_STR(it, "name", x->name);
        int32_t pct = pct_value(get(it, "cpu_pct"));
        x->cpu_pct = pct == DS_SYSTEM_NONE ? 0 : pct;
    }
    cJSON_ArrayForEach(it, get_arr(procs, "top_memory"))
    {
        if (d->n_top_mem >= DS_SYSTEM_TOP) {
            break;
        }
        const char *name = get_cstr(it, "name");
        if (!cJSON_IsObject(it) || name == NULL || name[0] == '\0') {
            continue;
        }
        ds_top_mem_t *x = &d->top_mem[d->n_top_mem++];
        COPY_STR(it, "name", x->name);
        x->memory_bytes = get_bytes(it, "memory_bytes");
    }
}

/* Topic data into the slot (zeroed beforehand); returns the gate counter or -1. */
static int32_t parse_topic_data(ds_slot_t *s, const cJSON *data)
{
    switch (s->kind) {
    case DS_TK_SESSION:
        parse_session(s->data, data);
        return -1;
    case DS_TK_CLOCK:
        parse_clock(s->data, data);
        return -1;
    case DS_TK_WEATHER:
        parse_weather(s->data, data);
        return -1;
    case DS_TK_JIRA:
        return parse_jira(s->data, data);
    case DS_TK_BITBUCKET:
        return parse_bitbucket(s->data, data);
    case DS_TK_CALENDAR:
        return parse_calendar(s->data, data);
    case DS_TK_CHAT:
        return parse_chat(s->data, data);
    case DS_TK_TASKS:
        return parse_tasks(s->data, data);
    case DS_TK_AGENT_SESSIONS:
        return parse_agent_sessions(s->data, data);
    case DS_TK_CLAUDE_USAGE: {
        ds_agent_usage_t *u = s->data;
        parse_agent_usage(u, data, "session_5h");
        parse_usage_stats(&u->stats, data);
        return -1;
    }
    case DS_TK_CODEX_USAGE:
        parse_agent_usage(s->data, data, "five_hour");
        return -1;
    case DS_TK_MESSENGERS:
        return parse_messengers(s->data, data);
    case DS_TK_MAIL:
        return parse_mail(s->data, data);
    case DS_TK_MEDIA:
        parse_media(s->data, data);
        return -1;
    case DS_TK_MIC:
        parse_mic(s->data, data);
        return -1;
    case DS_TK_MACROS:
        parse_macros(s->data, data);
        return -1;
    case DS_TK_HEALTH:
        parse_health(s->data, data);
        return -1;
    case DS_TK_SYSTEM:
        parse_system(s->data, data);
        return -1;
    case DS_TK_DISCORD:
        return parse_discord(s->data, data);
    case DS_TK_VIEW_LIST:
        return ds_view_parse_list(s->data, data);
    case DS_TK_VIEW_VALUE:
        return ds_view_parse_value(s->data, data);
    case DS_TK_VIEW_COUNTER:
        return ds_view_parse_counter(s->data, data);
    case DS_TK_LAYOUT: /* apply_layout */
    case DS_TK__COUNT:
        break;
    }
    return -1;
}

/* --- topic state ------------------------------------------------------------ */

/*
 * The layout into its slot, all or nothing (ds_model_set_layout): the previous layout stays
 * on any failure, logged as layout_unavailable (status other than ok or stale, no data),
 * layout_rejected (over a bound) or layout_no_memory. The same layout again leaves the
 * layout bit out of *changed (the block is kept). Then the slots follow the layout; when
 * their set changed, *changed is every slot.
 */
static bool apply_layout(ds_model_t *m, int i, ds_status_t status, const cJSON *data,
                         ds_slot_mask_t *changed)
{
    switch (ds_model_set_layout(m, status, data)) {
    case DS_LAYOUT_OK:
        *changed |= DS_SLOT_BIT(i);
        break;
    case DS_LAYOUT_UNCHANGED:
        /* No layout bit: the UI rebuilds only on a real change. */
        break;
    case DS_LAYOUT_UNAVAILABLE:
        printf("ds: layout_unavailable\n");
        return false;
    case DS_LAYOUT_NO_MEMORY:
        printf("ds: layout_no_memory\n");
        return false;
    case DS_LAYOUT_REJECTED:
        printf("ds: layout_rejected\n");
        return false;
    case DS_LAYOUT_NO_SLOT:
    default:
        return false;
    }
    if (ds_model_follow_layout(m)) {
        *changed = DS_SLOT_MASK_ALL;
    }
    return true;
}

/*
 * TopicState into the topic's slot. Without a slot, without a state object or with
 * a status outside the protocol returns false and changes nothing. Outside active a
 * topic that is not visible is always stored as after the daemon's gate: redacted,
 * without data and without an error message, with the counter only from redacted
 * {count} (fail-closed).
 */
static bool apply_topic(ds_model_t *m, const char *name, const cJSON *state, ds_slot_mask_t *changed)
{
    int i = ds_model_slot(m, name);
    if (i < 0 || !cJSON_IsObject(state)) {
        return false;
    }
    ds_status_t status;
    if (!ds_status_from_name(get_cstr(state, "status"), &status)) {
        return false;
    }
    ds_slot_t *s = &m->slots[i];
    const cJSON *data = get_obj(state, "data");
    const cJSON *error = get_obj(state, "error");
    if (s->kind == DS_TK_LAYOUT) {
        return apply_layout(m, i, status, data, changed);
    }
    if (!ds_model_active(m) && !kind_visible(s->kind)) {
        if (status != DS_ST_REDACTED) {
            data = NULL;
        }
        status = DS_ST_REDACTED;
        error = NULL;
    }

    ds_model_reset_topic(m, name);
    s->meta->status = status;
    COPY_STR(error, "message", s->meta->error);
    if (status == DS_ST_REDACTED) {
        s->meta->redacted_count = count_value(get(data, "count"));
    } else if ((status == DS_ST_OK || status == DS_ST_STALE) && data != NULL) {
        s->data_count = parse_topic_data(s, data);
    }
    *changed |= DS_SLOT_BIT(i);
    return true;
}

/* Outside active: content outside the model (Review Focus 2). */
static void clear_if_inactive(ds_model_t *m, ds_slot_mask_t *changed)
{
    if (!ds_model_active(m)) {
        ds_model_clear_content(m);
        *changed |= ds_model_content_mask(m);
    }
}

static ds_msg_kind_t apply_snapshot(ds_model_t *m, const cJSON *root, ds_slot_mask_t *changed)
{
    const cJSON *topics = get_obj(root, "topics");
    if (topics == NULL) {
        return DS_MSG_IGNORED;
    }
    /*
     * Session first: it determines whether the rest may carry content. A session
     * that is rejected or given more than once resets the session state (fail-closed).
     */
    int n_session = 0;
    const cJSON *it;
    cJSON_ArrayForEach(it, topics)
    {
        if (it->string != NULL && strcmp(it->string, "session") == 0) {
            n_session++;
        }
    }
    if (n_session > 0) {
        if (n_session > 1 || !apply_topic(m, "session", get(topics, "session"), changed)) {
            ds_model_reset_topic(m, "session");
            *changed |= ds_model_mask(m, "session");
        }
    }
    clear_if_inactive(m, changed);

    /* Then the layout: the other topics need the slots it brings. */
    cJSON_ArrayForEach(it, topics)
    {
        if (it->string != NULL && strcmp(it->string, DS_TOPIC_LAYOUT) == 0) {
            apply_topic(m, DS_TOPIC_LAYOUT, it, changed);
        }
    }
    cJSON_ArrayForEach(it, topics)
    {
        if (it->string != NULL && strcmp(it->string, "session") != 0 &&
            strcmp(it->string, DS_TOPIC_LAYOUT) != 0) {
            apply_topic(m, it->string, it, changed);
        }
    }
    return DS_MSG_SNAPSHOT;
}

static ds_msg_kind_t apply_topic_msg(ds_model_t *m, const cJSON *root, ds_slot_mask_t *changed)
{
    const char *name = get_cstr(root, "name");
    if (!apply_topic(m, name, get(root, "state"), changed)) {
        return DS_MSG_IGNORED;
    }
    if (strcmp(name, "session") == 0) {
        clear_if_inactive(m, changed);
    }
    return DS_MSG_TOPIC;
}

/* --- events and action results -------------------------------------------- */

static const struct {
    const char *name;
    ds_event_kind_t kind;
} k_event_kinds[] = {
    {"new_item", DS_EV_NEW_ITEM},
    {"meeting.soon", DS_EV_MEETING_SOON},
    {"claude.finished", DS_EV_CLAUDE_FINISHED},
    {"claude.needs_input", DS_EV_CLAUDE_NEEDS_INPUT},
    {"macro.finished", DS_EV_MACRO_FINISHED},
    {"meet.autojoin_failed", DS_EV_MEET_AUTOJOIN_FAILED},
    {"session.changed", DS_EV_SESSION_CHANGED},
    {"codex.finished", DS_EV_CODEX_FINISHED},
    {"codex.needs_input", DS_EV_CODEX_NEEDS_INPUT},
};

static ds_msg_kind_t apply_event(ds_model_t *m, const cJSON *root, ds_slot_mask_t *changed,
                                 ds_event_t *ev)
{
    const char *kind_name = get_cstr(root, "kind");
    if (kind_name == NULL) {
        return DS_MSG_IGNORED;
    }
    ds_event_kind_t kind = DS_EV_OTHER;
    for (size_t i = 0; i < sizeof(k_event_kinds) / sizeof(k_event_kinds[0]); i++) {
        if (strcmp(kind_name, k_event_kinds[i].name) == 0) {
            kind = k_event_kinds[i].kind;
            break;
        }
    }
    const cJSON *data = get_obj(root, "data");

    /*
     * session.changed outside active: the session in the model is immediately inactive and the content
     * cleared, without waiting for the session topic and a snapshot.
     */
    if (kind == DS_EV_SESSION_CHANGED) {
        const char *state = get_cstr(data, "state");
        if (state == NULL || strcmp(state, "active") != 0) {
            /* Without a session slot (failed allocation) the content is cleared all the same. */
            int session = ds_model_slot(m, "session");
            if (session >= 0) {
                ds_session_t *d = m->slots[session].data;
                ds_text_copy(d->state, sizeof(d->state), state);
                *changed |= DS_SLOT_BIT(session);
            }
            ds_model_clear_content(m);
            *changed |= ds_model_content_mask(m);
        }
    }

    if (ev == NULL) {
        return DS_MSG_EVENT;
    }
    ev->kind = kind;
    switch (kind) {
    case DS_EV_NEW_ITEM: {
        COPY_STR(data, "topic", ev->topic);
        COPY_ID(data, "id", ev->id);
        COPY_STR(data, "title", ev->title);
        int32_t count = count_value(get(data, "count"));
        ev->count = count < 0 ? 1 : count;
        break;
    }
    case DS_EV_MEETING_SOON:
        COPY_ID(data, "event_id", ev->event_id);
        COPY_STR(data, "title", ev->title);
        ev->starts_in_s = get_i32(data, "starts_in_s");
        break;
    case DS_EV_CLAUDE_FINISHED:
    case DS_EV_CLAUDE_NEEDS_INPUT:
    case DS_EV_CODEX_FINISHED:
    case DS_EV_CODEX_NEEDS_INPUT:
        COPY_ID(data, "session_id", ev->id);
        COPY_STR(data, "project", ev->project);
        break;
    case DS_EV_MACRO_FINISHED:
        COPY_ID(data, "id", ev->macro_id);
        ev->ok = get_bool(data, "ok");
        break;
    case DS_EV_MEET_AUTOJOIN_FAILED:
        COPY_ID(data, "event_id", ev->event_id);
        COPY_STR(data, "reason", ev->reason);
        break;
    case DS_EV_SESSION_CHANGED:
        COPY_STR(data, "state", ev->state);
        break;
    case DS_EV_OTHER:
        break;
    }

    /* Outside active only the fields that the daemon's gate lets through (EventSpec.locked_fields). */
    if (!ds_model_active(m)) {
        ev->id[0] = '\0';
        ev->title[0] = '\0';
        ev->event_id[0] = '\0';
        ev->reason[0] = '\0';
        ev->project[0] = '\0';
    }
    return DS_MSG_EVENT;
}

/* Outside active the result carries only id, ok and the error code (no result and message). */
static ds_msg_kind_t apply_action_result(const ds_model_t *m, const cJSON *root,
                                         ds_action_result_t *res)
{
    const char *id = get_cstr(root, "id");
    if (id == NULL) {
        return DS_MSG_IGNORED;
    }
    if (res == NULL) {
        return DS_MSG_ACTION_RESULT;
    }
    copy_exact(id, res->id, sizeof(res->id));
    res->ok = get_bool(root, "ok");
    bool active = ds_model_active(m);
    if (res->ok) {
        if (!active) {
            return DS_MSG_ACTION_RESULT;
        }
        const cJSON *result = get(root, "result");
        if (result != NULL) {
            res->result_json = cJSON_PrintUnformatted(result);
        }
    } else {
        const cJSON *err = get_obj(root, "error");
        COPY_STR(err, "code", res->error_code);
        if (active) {
            COPY_STR(err, "message", res->error_message);
        }
    }
    return DS_MSG_ACTION_RESULT;
}

/* --- input ------------------------------------------------------------------ */

bool ds_proto_hello_lists(const char *json, size_t len, const char *topic)
{
    if (json == NULL || len == 0 || len > DS_PROTO_MAX_FRAME || topic == NULL) {
        return false;
    }
    cJSON *root = cJSON_ParseWithLength(json, len);
    bool found = false;
    const char *type = get_cstr(root, "type");
    if (type != NULL && strcmp(type, "hello") == 0) {
        const cJSON *it;
        cJSON_ArrayForEach(it, get_arr(root, "topics"))
        {
            if (cJSON_IsString(it) && strcmp(it->valuestring, topic) == 0) {
                found = true;
                break;
            }
        }
    }
    cJSON_Delete(root);
    return found;
}

ds_msg_kind_t ds_proto_apply(ds_model_t *m, const char *json, size_t len, ds_slot_mask_t *changed,
                             ds_event_t *ev, ds_action_result_t *res)
{
    ds_slot_mask_t local_changed = 0;
    if (changed == NULL) {
        changed = &local_changed;
    }
    *changed = 0;
    if (ev != NULL) {
        memset(ev, 0, sizeof(*ev));
    }
    if (res != NULL) {
        memset(res, 0, sizeof(*res));
    }
    if (m == NULL || json == NULL || len == 0 || len > DS_PROTO_MAX_FRAME) {
        return DS_MSG_IGNORED;
    }

    cJSON *root = cJSON_ParseWithLength(json, len);
    if (root == NULL) {
        return DS_MSG_IGNORED;
    }
    ds_msg_kind_t kind = DS_MSG_IGNORED;
    const cJSON *v = get(root, "v");
    const char *type = get_cstr(root, "type");
    if (cJSON_IsNumber(v) && v->valuedouble == 1.0 && type != NULL) {
        if (strcmp(type, "hello") == 0) {
            kind = DS_MSG_HELLO;
        } else if (strcmp(type, "snapshot") == 0) {
            kind = apply_snapshot(m, root, changed);
        } else if (strcmp(type, "topic") == 0) {
            kind = apply_topic_msg(m, root, changed);
        } else if (strcmp(type, "event") == 0) {
            kind = apply_event(m, root, changed, ev);
        } else if (strcmp(type, "action_result") == 0) {
            kind = apply_action_result(m, root, res);
        } else if (strcmp(type, "error") == 0) {
            kind = DS_MSG_ERROR;
        }
    }
    cJSON_Delete(root);
    return kind;
}
