/*
 * Tematy daemona (spec daemona §5.3, §5.4) jako struktury C.
 *
 * Nazwy pól jak w JSON. Teksty to char[DS_STR_*] (zawsze z NUL, pusty napis
 * zamiast null), czasy to epoch w sekundach (0: brak), listy to tablica
 * i licznik n_<lista>. Pola url są pominięte (akcje używają id), poza
 * media.art_url (a z calendar.events[].meet_url zostaje tylko has_meet).
 * Obiekty, które protokół dopuszcza jako null, mają pole present (false:
 * null albo brak), a liczby, których 0 ma znaczenie, pole has_<pole>.
 * Pola id używane w akcjach są puste, gdy id nie mieści się w buforze
 * (nigdy przycięte).
 */
#ifndef DS_TOPICS_H
#define DS_TOPICS_H

#include <stdbool.h>
#include <stdint.h>

/* Rozmiary tekstów w bajtach, razem z NUL. */
#define DS_STR_ID 320
#define DS_STR_NAME 96
#define DS_STR_TEXT 576
#define DS_STR_SHORT 48
#define DS_STR_ART_URL 2048

/*
 * Id do akcji, których limit w daemonie przekracza DS_STR_ID (limit + NUL;
 * te id są ASCII, więc znaki daemona to bajty):
 * - mail.open: MAIL_ID_MAX_CHARS 1063 w src/deskstation/sources/mail.py
 *   (account_id do 64 + "/" + Message-ID do 998);
 * - meet.join: event_id max_length 1024 w src/deskstation/actions/meet.py
 *   (id wydarzeń kalendarza, także next_id i zdarzenia meeting.soon);
 * - tasks.*: id max_length 401 w src/deskstation/actions/tasks.py
 *   ("<lista>/<zadanie>", każda część do 200).
 */
#define DS_STR_MAIL_ID 1064
#define DS_STR_MEET_ID 1025
#define DS_STR_TASK_ID 402

/* Długości list: dłuższe listy z protokołu są przycinane. */
#define DS_MAX_ITEMS 20
#define DS_MAX_HOURS 12
#define DS_MAX_ACCOUNTS 8
#define DS_MAX_MACROS 24
/* Ulubione makra na ekranie Makra (najwyżej tyle, ile daemon wysyła). */
#define DS_MAX_FAVORITES 3

/* Id makra (także w ds_event_t.macro_id). */
#define DS_STR_MACRO_ID 72
/* Nazwa ikony i koloru makra (macro_icons.json), przycinana do pola. */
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
    DS_T_SYSTEM, /* ulotny: bez bazy po stronie daemona, ukryty przy blokadzie */
    DS_T_DISCORD, /* ulotny jak system; przy blokadzie redacted z licznikiem */
    DS_T__COUNT
} ds_topic_t;

/* Nazwa tematu w protokole; NULL poza zakresem. */
const char *ds_topic_name(ds_topic_t t);

/* Temat po nazwie z protokołu; false dla nieznanej nazwy i NULL. */
bool ds_topic_from_name(const char *name, ds_topic_t *out);

typedef enum {
    DS_ST_NONE, /* jeszcze bez stanu albo wyczyszczony */
    DS_ST_OK,
    DS_ST_STALE,
    DS_ST_ERROR,
    DS_ST_DISABLED,
    DS_ST_REDACTED
} ds_status_t;

/* Status po nazwie z protokołu; false dla nieznanej nazwy i NULL. */
bool ds_status_from_name(const char *name, ds_status_t *out);

typedef struct {
    ds_status_t status;
    char error[DS_STR_TEXT];  /* error.message; pusty bez błędu */
    int32_t redacted_count;   /* -1: brak */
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

/* Jedna pozycja counts: {<status>: n}. */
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
    char id[DS_STR_ID]; /* "<repo>#<nr>" */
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
    bool has_meet; /* niepusty meet_url (adres pomijany, meet.join używa id) */
    char organizer[DS_STR_NAME];
    char my_response[DS_STR_SHORT]; /* accepted, tentative, needs_action albo pusty */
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
    char id[DS_STR_TASK_ID]; /* "<lista>/<zadanie>" */
    char list_id[DS_STR_ID];
    char list_title[DS_STR_NAME];
    char title[DS_STR_TEXT];
    char due[DS_STR_SHORT]; /* data "YYYY-MM-DD" (bez godziny i strefy) albo pusty */
    char notes_preview[DS_STR_TEXT];
} ds_task_t;

typedef struct {
    ds_task_t tasks[DS_MAX_ITEMS];
    uint8_t n_tasks;
} ds_tasks_t;

/* --- claude -------------------------------------------------------------- */

typedef struct {
    char id[DS_STR_ID];
    char project[DS_STR_NAME];
    char cwd[DS_STR_TEXT];
    char state[DS_STR_SHORT]; /* idle, working, waiting_input, done */
    int64_t since;
} ds_claude_session_t;

typedef struct {
    ds_claude_session_t sessions[DS_MAX_ITEMS];
    uint8_t n_sessions;
} ds_claude_sessions_t;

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
    ds_usage_window_t session_5h;
    ds_usage_window_t weekly;
    ds_usage_stats_t stats;
} ds_claude_usage_t;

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
    char art_url[DS_STR_ART_URL]; /* pusty, gdy dłuższy niż bufor (adres się nie przycina) */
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
    char icon[DS_STR_MACRO_LOOK];  /* pusty: brak albo null */
    char color[DS_STR_MACRO_LOOK]; /* pusty: brak albo null */
    bool running;
    ds_macro_last_run_t last_run;
} ds_macro_t;

typedef struct {
    ds_macro_t macros[DS_MAX_MACROS];
    uint8_t n_macros;
    /* Ulubione: id makr w kolejności z daemona. favorites_present false, gdy pola
     * brak (starszy daemon): ekran bierze wtedy pierwsze trzy makra. */
    char favorites[DS_MAX_FAVORITES][DS_STR_MACRO_ID];
    uint8_t n_favorites;
    bool favorites_present;
} ds_macros_t;

/* --- system (statystyki komputera, odświeżane co 2 s) ---------------------- */

/* Historia: ostatnie 2 minuty co 2 s. */
#define DS_SYSTEM_POINTS 60
/* Liczba procesów na każdej z dwóch list. */
#define DS_SYSTEM_TOP 3
/* Brak wartości (pierwsza próbka, błąd odczytu, pole spoza kontraktu). */
#define DS_SYSTEM_NONE INT32_MIN

/* Seria od najstarszej próbki; v[i] dla i >= n bez znaczenia (wyzerowane). */
typedef struct {
    int32_t v[DS_SYSTEM_POINTS];
    uint8_t n;
} ds_series_t;

typedef struct {
    char name[DS_STR_SHORT];
    int32_t cpu_pct; /* udział w całej maszynie, 0–100 */
} ds_top_cpu_t;

typedef struct {
    char name[DS_STR_SHORT];
    uint64_t memory_bytes; /* pamięć prywatna */
} ds_top_mem_t;

/*
 * Wartości DS_SYSTEM_NONE to „brak”: procenty 0–100, temperatura −50..150 °C,
 * szybkości sieci w bajtach na sekundę (≥ 0). Bajty bez wartości to 0.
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

    bool temp_present; /* false: brak czujnika (temperature: null) */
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

/* --- discord (powiadomienia aplikacji Discord) ------------------------------ */

typedef struct {
    char id[DS_STR_SHORT]; /* skrót nazwy rozmowy (16 znaków szesnastkowych) */
    char name[DS_STR_NAME];
    char kind[DS_STR_SHORT]; /* dm, group, channel */
    int32_t unread;
    ds_chat_last_t last;
} ds_discord_conversation_t;

typedef struct {
    bool running; /* Discord połączony z szyną sesji (tylko JSON true) */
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
    ds_health_source_t sources[DS_T__COUNT]; /* indeks: ds_topic_t */
} ds_health_t;

#endif /* DS_TOPICS_H */
