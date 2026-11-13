/*
 * Daemon topics (daemon spec §5.3, §5.4) as C structs.
 *
 * Field names as in JSON. Texts are char[DS_STR_*] (always with NUL, an empty string
 * instead of null), times are epoch in seconds (0: none), lists are an array
 * and a counter n_<list>. url fields are omitted (actions use id), except
 * media.art_url (and from calendar.events[].meet_url only has_meet remains).
 * Objects that the protocol allows as null have a present field (false:
 * null or missing), and numbers for which 0 is meaningful, a has_<field> field.
 * id fields used in actions are empty when the id does not fit in the buffer
 * (never trimmed).
 */
#ifndef DS_TOPICS_H
#define DS_TOPICS_H

#include <stdbool.h>
#include <stdint.h>

/* Text sizes in bytes, including NUL. */
#define DS_STR_ID 320
#define DS_STR_NAME 96
#define DS_STR_TEXT 576
#define DS_STR_SHORT 48
#define DS_STR_ART_URL 2048

/*
 * Ids for actions whose limit in the daemon exceeds DS_STR_ID (limit + NUL;
 * these ids are ASCII, so the daemon's characters are bytes):
 * - mail.open: MAIL_ID_MAX_CHARS 1063 in src/zerknij/modules/mail/source.py
 *   (account_id up to 64 + "/" + Message-ID up to 998);
 * - meet.join: event_id max_length 1024 in src/zerknij/actions/meet.py
 *   (calendar event ids, also next_id and the meeting.soon event);
 * - tasks.*: id max_length 401 in src/zerknij/actions/tasks.py
 *   ("<list>/<task>", each part up to 200).
 */
#define DS_STR_MAIL_ID 1064
#define DS_STR_MEET_ID 1025
#define DS_STR_TASK_ID 402

/* List lengths: longer lists from the protocol are trimmed. */
#define DS_MAX_ITEMS 20
#define DS_MAX_HOURS 12
#define DS_MAX_ACCOUNTS 8
#define DS_MAX_MACROS 24
/* Favorite macros on the Macros screen (at most as many as the daemon sends). */
#define DS_MAX_FAVORITES 3

/* Macro id (also in ds_event_t.macro_id). */
#define DS_STR_MACRO_ID 72
/* Macro icon and color name (macro_icons.json), trimmed to the field. */
#define DS_STR_MACRO_LOOK 32

typedef enum {
    DS_T_SESSION,
    DS_T_CLOCK,
    DS_T_WEATHER,
    DS_T_JIRA,
    DS_T_BITBUCKET,
    DS_T_CALENDAR,
    DS_T_CHAT,
    DS_T_TASKS,
    DS_T_CLAUDE_SESSIONS,
    DS_T_CLAUDE_USAGE,
    DS_T_MESSENGERS,
    DS_T_MAIL,
    DS_T_MEDIA,
    DS_T_MIC,
    DS_T_MACROS,
    DS_T_HEALTH,
    DS_T_SYSTEM, /* volatile: no database on the daemon side, hidden on lock */
    DS_T_DISCORD, /* volatile like system; on lock redacted with a counter */
    DS_T_CODEX_SESSIONS,
    DS_T_CODEX_USAGE,
    DS_T__COUNT
} ds_topic_t;

/* Topic name in the protocol; NULL when out of range. */
const char *ds_topic_name(ds_topic_t t);

/* Topic by protocol name; false for an unknown name and NULL. */
bool ds_topic_from_name(const char *name, ds_topic_t *out);

/*
 * Kind of a topic's data: which struct a model slot holds and which parser fills it.
 * Topics with the same struct and parser share a kind (claude_sessions and
 * codex_sessions); the two usage topics differ in the parser. The view kinds
 * (view.<topic>.<shape>) hold the structs of ds_views.h, the layout kind (topic
 * `layout`) ds_layout_t.
 */
typedef enum {
    DS_TK_SESSION,
    DS_TK_CLOCK,
    DS_TK_WEATHER,
    DS_TK_JIRA,
    DS_TK_BITBUCKET,
    DS_TK_CALENDAR,
    DS_TK_CHAT,
    DS_TK_TASKS,
    DS_TK_AGENT_SESSIONS, /* claude_sessions, codex_sessions */
    DS_TK_CLAUDE_USAGE,   /* ds_agent_usage_t, 5-hour window from session_5h, stats */
    DS_TK_CODEX_USAGE,    /* ds_agent_usage_t, 5-hour window from five_hour */
    DS_TK_MESSENGERS,
    DS_TK_MAIL,
    DS_TK_MEDIA,
    DS_TK_MIC,
    DS_TK_MACROS,
    DS_TK_HEALTH,
    DS_TK_SYSTEM,
    DS_TK_DISCORD,
    DS_TK_VIEW_LIST,
    DS_TK_VIEW_VALUE,
    DS_TK_VIEW_COUNTER,
    DS_TK_LAYOUT,
    DS_TK__COUNT
} ds_topic_kind_t;

/* Longest topic name in bytes, including NUL. */
#define DS_STR_TOPIC 64

/*
 * Kind by protocol name: the known topics, `layout`, and view.<topic>.<shape> with the
 * shape list, value or counter. False for any other name, NULL and names of
 * DS_STR_TOPIC bytes or more.
 */
bool ds_topic_kind_of(const char *name, ds_topic_kind_t *out);

typedef enum {
    DS_ST_NONE, /* no state yet or cleared */
    DS_ST_OK,
    DS_ST_STALE,
    DS_ST_ERROR,
    DS_ST_DISABLED,
    DS_ST_REDACTED
} ds_status_t;

/* Status by protocol name; false for an unknown name and NULL. */
bool ds_status_from_name(const char *name, ds_status_t *out);

typedef struct {
    ds_status_t status;
    char error[DS_STR_TEXT];  /* error.message; empty without an error */
    int32_t redacted_count;   /* -1: none */
} ds_topic_meta_t;

/* --- session, clock, weather ------------------------------------------- */

typedef struct {
    char state[DS_STR_SHORT]; /* active, locked, suspending, logging_out, unknown */
    int64_t since;
} ds_session_t;

typedef struct {
    char iso[DS_STR_SHORT];
    char date[DS_STR_SHORT];
    char time[DS_STR_SHORT];
    char weekday[DS_STR_SHORT];
    int64_t epoch;
    char tz[DS_STR_NAME];
} ds_clock_t;

typedef struct {
    double min_c;
    double max_c;
    bool has_precip_prob_pct;
    int32_t precip_prob_pct;
    int64_t sunrise;
    int64_t sunset;
} ds_weather_today_t;

typedef struct {
    int64_t time;
    double temp_c;
    int32_t weather_code;
    bool has_precip_prob_pct;
    int32_t precip_prob_pct;
} ds_weather_hour_t;

typedef struct {
    double temp_c;
    double apparent_c;
    int32_t weather_code;
    char description[DS_STR_NAME];
    bool is_day;
    double wind_kmh;
    ds_weather_today_t today;
    ds_weather_hour_t hours[DS_MAX_HOURS];
    uint8_t n_hours;
} ds_weather_t;

/* --- jira, bitbucket ----------------------------------------------------- */

typedef struct {
    char key[DS_STR_ID];
    char summary[DS_STR_TEXT];
    char status[DS_STR_NAME];
    char type[DS_STR_NAME];
    char priority[DS_STR_NAME];
    char project[DS_STR_NAME];
    int64_t updated_at;
} ds_jira_issue_t;

/* One counts entry: {<status>: n}. */
typedef struct {
    char status[DS_STR_NAME];
    int32_t n;
} ds_jira_count_t;

typedef struct {
    ds_jira_issue_t issues[DS_MAX_ITEMS];
    uint8_t n_issues;
    ds_jira_count_t counts[DS_MAX_ITEMS];
    uint8_t n_counts;
} ds_jira_t;

typedef struct {
    char id[DS_STR_ID]; /* "<repo>#<number>" */
    char repo[DS_STR_NAME];
    int32_t number;
    char title[DS_STR_TEXT];
    char author[DS_STR_NAME];
    char source_branch[DS_STR_NAME];
    char destination_branch[DS_STR_NAME];
    int64_t created_at;
    int64_t updated_at;
    bool draft;
    char my_state[DS_STR_SHORT]; /* none, approved, changes_requested */
    int32_t approvals;
    int32_t reviewers_count;
    int32_t comment_count;
} ds_bitbucket_review_t;

typedef struct {
    ds_bitbucket_review_t reviews[DS_MAX_ITEMS];
    uint8_t n_reviews;
} ds_bitbucket_t;

/* --- calendar, chat, tasks ----------------------------------------------- */

typedef struct {
    char id[DS_STR_MEET_ID];
    char title[DS_STR_TEXT];
    int64_t start;
    int64_t end;
    bool has_meet; /* non-empty meet_url (the address is skipped, meet.join uses id) */
    char organizer[DS_STR_NAME];
    char my_response[DS_STR_SHORT]; /* accepted, tentative, needs_action or empty */
    bool ongoing;
} ds_calendar_event_t;

typedef struct {
    ds_calendar_event_t events[DS_MAX_ITEMS];
    uint8_t n_events;
    char next_id[DS_STR_MEET_ID];
} ds_calendar_t;

typedef struct {
    bool present;
    char sender[DS_STR_NAME];
    char text[DS_STR_TEXT];
    int64_t at;
} ds_chat_last_t;

typedef struct {
    char id[DS_STR_ID];
    char name[DS_STR_NAME];
    char kind[DS_STR_SHORT]; /* dm, group, space */
    int32_t unread;
    ds_chat_last_t last;
} ds_chat_space_t;

typedef struct {
    int32_t unread_total;
    ds_chat_space_t spaces[DS_MAX_ITEMS];
    uint8_t n_spaces;
} ds_chat_t;

typedef struct {
    char id[DS_STR_TASK_ID]; /* "<list>/<task>" */
    char list_id[DS_STR_ID];
    char list_title[DS_STR_NAME];
    char title[DS_STR_TEXT];
    char due[DS_STR_SHORT]; /* date "YYYY-MM-DD" (without time and zone) or empty */
    char notes_preview[DS_STR_TEXT];
} ds_task_t;

typedef struct {
    ds_task_t tasks[DS_MAX_ITEMS];
    uint8_t n_tasks;
} ds_tasks_t;

/* --- agents: claude_sessions, claude_usage, codex_sessions, codex_usage ----- */

typedef struct {
    char id[DS_STR_ID];
    char project[DS_STR_NAME];
    char cwd[DS_STR_TEXT]; /* Claude only; empty for Codex (its items have no cwd) */
    char state[DS_STR_SHORT]; /* idle, working, waiting_input, done */
    int64_t since;
} ds_agent_session_t;

typedef struct {
    ds_agent_session_t sessions[DS_MAX_ITEMS];
    uint8_t n_sessions;
} ds_agent_sessions_t;

typedef struct {
    bool present;
    bool has_used_pct;
    double used_pct;
    int64_t resets_at;
} ds_usage_window_t;

typedef struct {
    bool present;
    int64_t tokens;
    double cost_usd;
} ds_usage_stat_t;

typedef struct {
    bool present;
    ds_usage_stat_t today;
    ds_usage_stat_t month;
} ds_usage_stats_t;

typedef struct {
    ds_usage_window_t five_hour; /* JSON key session_5h for Claude, five_hour for Codex */
    ds_usage_window_t weekly;
    ds_usage_stats_t stats; /* Claude only; Codex has none (present false) */
} ds_agent_usage_t;

/* --- messengers, mail ---------------------------------------------------- */

typedef struct {
    int32_t unread;
    bool open;
} ds_messenger_app_t;

typedef struct {
    ds_messenger_app_t messenger;
    ds_messenger_app_t whatsapp;
} ds_messengers_t;

typedef struct {
    char id[DS_STR_ID];
    char label[DS_STR_NAME];
    char email[DS_STR_NAME];
    int32_t unread;
} ds_mail_account_t;

typedef struct {
    char id[DS_STR_MAIL_ID];
    char account_id[DS_STR_ID];
    char from[DS_STR_TEXT];
    char subject[DS_STR_TEXT];
    int64_t received_at;
} ds_mail_message_t;

typedef struct {
    int32_t unread_total;
    ds_mail_account_t accounts[DS_MAX_ACCOUNTS];
    uint8_t n_accounts;
    ds_mail_message_t messages[DS_MAX_ITEMS];
    uint8_t n_messages;
} ds_mail_t;

/* --- media, mic, macros -------------------------------------------------- */

typedef struct {
    bool available;
    char player[DS_STR_NAME];
    char status[DS_STR_SHORT]; /* playing, paused, stopped */
    char title[DS_STR_TEXT];
    char artist[DS_STR_TEXT];
    char album[DS_STR_TEXT];
    char art_url[DS_STR_ART_URL]; /* empty when longer than the buffer (the address is not trimmed) */
} ds_media_t;

typedef struct {
    bool muted;
    char source[DS_STR_TEXT];
} ds_mic_t;

typedef struct {
    bool present;
    char code[DS_STR_SHORT];
    char message[DS_STR_TEXT];
} ds_error_body_t;

typedef struct {
    bool present;
    int64_t at;
    bool ok;
    ds_error_body_t error;
} ds_macro_last_run_t;

typedef struct {
    char id[DS_STR_MACRO_ID];
    char label[DS_STR_NAME];
    char icon[DS_STR_MACRO_LOOK];  /* empty: missing or null */
    char color[DS_STR_MACRO_LOOK]; /* empty: missing or null */
    bool running;
    ds_macro_last_run_t last_run;
} ds_macro_t;

typedef struct {
    ds_macro_t macros[DS_MAX_MACROS];
    uint8_t n_macros;
    /* Favorites: macro ids in the daemon's order. favorites_present is false when the field is
     * missing (older daemon): the screen then takes the first three macros. */
    char favorites[DS_MAX_FAVORITES][DS_STR_MACRO_ID];
    uint8_t n_favorites;
    bool favorites_present;
} ds_macros_t;

/* --- system (computer statistics, refreshed every 2 s) --------------------- */

/* History: the last 2 minutes every 2 s. */
#define DS_SYSTEM_POINTS 60
/* Number of processes in each of the two lists. */
#define DS_SYSTEM_TOP 3
/* No value (first sample, read error, field outside the contract). */
#define DS_SYSTEM_NONE INT32_MIN

/* Series from the oldest sample; v[i] for i >= n is meaningless (zeroed). */
typedef struct {
    int32_t v[DS_SYSTEM_POINTS];
    uint8_t n;
} ds_series_t;

typedef struct {
    char name[DS_STR_SHORT];
    int32_t cpu_pct; /* share of the whole machine, 0–100 */
} ds_top_cpu_t;

typedef struct {
    char name[DS_STR_SHORT];
    uint64_t memory_bytes; /* private memory */
} ds_top_mem_t;

/*
 * DS_SYSTEM_NONE values mean "none": percentages 0–100, temperature −50..150 °C,
 * network speeds in bytes per second (≥ 0). Bytes without a value are 0.
 */
typedef struct {
    int32_t cpu_pct;
    ds_series_t cpu_history;

    int32_t mem_pct;
    uint64_t mem_used;
    uint64_t mem_total;
    uint64_t swap_used;
    uint64_t swap_total;
    ds_series_t mem_history;

    bool temp_present; /* false: no sensor (temperature: null) */
    int32_t temp_c;
    ds_series_t temp_history;

    int32_t net_down;
    int32_t net_up;
    ds_series_t net_down_history;
    ds_series_t net_up_history;

    bool disk_present;
    char disk_path[DS_STR_SHORT];
    int32_t disk_pct;
    uint64_t disk_used;
    uint64_t disk_total;

    ds_top_cpu_t top_cpu[DS_SYSTEM_TOP];
    uint8_t n_top_cpu;
    ds_top_mem_t top_mem[DS_SYSTEM_TOP];
    uint8_t n_top_mem;
} ds_system_t;

/* --- discord (Discord app notifications) ------------------------------------ */

typedef struct {
    char id[DS_STR_SHORT]; /* shortened conversation name (16 hex characters) */
    char name[DS_STR_NAME];
    char kind[DS_STR_SHORT]; /* dm, group, channel */
    int32_t unread;
    ds_chat_last_t last;
} ds_discord_conversation_t;

typedef struct {
    bool running; /* Discord connected to the session bus (JSON true only) */
    int32_t unread;
    ds_discord_conversation_t conversations[DS_MAX_ITEMS];
    uint8_t n_conversations;
} ds_discord_t;

/* --- health -------------------------------------------------------------- */

typedef struct {
    bool present;
    bool connected;
    char version[DS_STR_SHORT];
    int64_t since;
} ds_health_extension_t;

typedef struct {
    bool present;
    ds_status_t status;
    int64_t last_ok_at;
    char error[DS_STR_TEXT]; /* error.message */
} ds_health_source_t;

typedef struct {
    struct {
        char version[DS_STR_SHORT];
        int64_t started_at;
    } daemon;
    struct {
        char logind[DS_STR_SHORT];
        char gnome[DS_STR_SHORT];
    } session_detection;
    struct {
        ds_health_extension_t chrome;
        ds_health_extension_t thunderbird;
    } extensions;
    ds_health_source_t sources[DS_T__COUNT]; /* index: ds_topic_t */
} ds_health_t;

#endif /* DS_TOPICS_H */
