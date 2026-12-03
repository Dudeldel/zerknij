/*
 * The resolved layout (topic `layout`, daemon layout/model.py, layouts spec §7):
 * screens with their widgets, the top bar's counters, the macros screen and the topics
 * the display subscribes to besides the four it always has.
 *
 * Only structure and count bounds reject a layout as a whole (too many screens, widgets,
 * bar entries or topics, a version or grid this display does not know, a widget outside
 * the grid, a screen index out of range, a screen name over 24 characters). A single
 * widget whose type or options exceed the display's bounds (a type too long, an unknown
 * agent or app, more than four topics, a topic name too long) is kept with its place as
 * unavailable (reason OTHER). Texts that must match (types, topic names) are never trimmed.
 * A missing or invalid `carousel` (an older daemon) is the default one, never a rejection.
 */
#ifndef DS_LAYOUT_H
#define DS_LAYOUT_H

#include <stdbool.h>
#include <stdint.h>

#include "model/ds_topics.h"

/* cJSON tree (cJSON.h): the parsers take the data object of a topic message. */
struct cJSON;

#define DS_LAYOUT_MAX_SCREENS 8
#define DS_LAYOUT_MAX_WIDGETS 24 /* per screen */
#define DS_LAYOUT_MAX_BAR 6
#define DS_LAYOUT_MAX_TOPICS 40
#define DS_LAYOUT_WIDGET_TOPICS 4
/* Grid side (the daemon sends 6×4; larger is rejected). */
#define DS_LAYOUT_MAX_GRID 12

/* Screen name: at most 24 characters (MAX_NAME in the daemon), four bytes each with NUL. */
#define DS_LAYOUT_NAME_CHARS 24
#define DS_LAYOUT_NAME (DS_LAYOUT_NAME_CHARS * 4 + 1)
#define DS_LAYOUT_ICON 24 /* a macro icon name; one that does not fit is empty */
#define DS_LAYOUT_COLOR 12
#define DS_LAYOUT_TYPE 24

/*
 * Carousel (the daemon's core key `carousel`): auto-advance every 15 s unless the layout
 * says otherwise; interval_s from 1 s to an hour is taken, anything else gives this default.
 */
#define DS_LAYOUT_ADVANCE_MS 15000u
#define DS_LAYOUT_ADVANCE_MAX_S 3600

/* A widget topic index that names no topic of layout.topics (a topic that is off). */
#define DS_LAYOUT_NO_TOPIC 0xFFu

/* Topic `layout`: a core topic, visible while locked, never removed from the model. */
#define DS_TOPIC_LAYOUT "layout"

typedef enum {
    DS_LAYOUT_REASON_NONE, /* available, or no reason given */
    DS_LAYOUT_REASON_UNKNOWN_TYPE,
    DS_LAYOUT_REASON_MODULE_OFF,
    /* A reason this display does not know (newer daemon), or a widget over its bounds. */
    DS_LAYOUT_REASON_OTHER
} ds_layout_reason_t;

/* Option agent of agent_usage and agent_sessions. */
typedef enum { DS_LAYOUT_AGENT_NONE, DS_LAYOUT_AGENT_CLAUDE, DS_LAYOUT_AGENT_CODEX } ds_layout_agent_t;

/* Option app of messenger. */
typedef enum { DS_LAYOUT_APP_NONE, DS_LAYOUT_APP_MESSENGER, DS_LAYOUT_APP_WHATSAPP } ds_layout_app_t;

/*
 * Kind of a top bar entry. CHATS counts chat and discord together (its topic is always
 * chat); COUNTER is a module's counter view (view.<topic>.counter in topic); OTHER is a
 * kind this display does not know (newer daemon) or an entry whose topic does not fit.
 */
typedef enum {
    DS_LAYOUT_BAR_MAIL,
    DS_LAYOUT_BAR_CHATS,
    DS_LAYOUT_BAR_MESSENGERS,
    DS_LAYOUT_BAR_JIRA,
    DS_LAYOUT_BAR_BITBUCKET,
    DS_LAYOUT_BAR_COUNTER,
    DS_LAYOUT_BAR_OTHER
} ds_layout_bar_kind_t;

typedef struct {
    char type[DS_LAYOUT_TYPE]; /* empty when it does not fit (then reason OTHER) */
    uint8_t at[2];             /* column, row of the top-left cell */
    uint8_t size[2];           /* columns, rows */
    uint8_t agent;             /* ds_layout_agent_t */
    uint8_t app;               /* ds_layout_app_t */
    /*
     * Topics the widget reads, as indices into layout.topics (ds_layout_widget_topic);
     * DS_LAYOUT_NO_TOPIC for a topic the layout does not list (off). A generic widget
     * (list, value, counter) reads its view topic view.<topic>.<shape> this way.
     */
    uint8_t topics[DS_LAYOUT_WIDGET_TOPICS];
    uint8_t n_topics;
    bool available;
    uint8_t reason; /* ds_layout_reason_t */
} ds_layout_widget_t;

typedef struct {
    char name[DS_LAYOUT_NAME];
    char icon[DS_LAYOUT_ICON];
    char color[DS_LAYOUT_COLOR]; /* empty: the icon's default */
    ds_layout_widget_t widgets[DS_LAYOUT_MAX_WIDGETS];
    int32_t n_widgets;
} ds_layout_screen_t;

typedef struct {
    ds_layout_bar_kind_t kind;
    char topic[DS_STR_TOPIC];
    int32_t screen; /* screen a tap shows; -1: none */
} ds_layout_bar_t;

typedef struct {
    int32_t cols;
    int32_t rows;
    ds_layout_bar_t bar[DS_LAYOUT_MAX_BAR];
    int32_t n_bar;
    ds_layout_screen_t screens[DS_LAYOUT_MAX_SCREENS];
    int32_t n_screens;     /* may be 0: nothing enabled */
    int32_t macros_screen; /* -1: no macros widget */
    /* Topics to subscribe to; a name that does not fit a slot's name is left out. */
    char topics[DS_LAYOUT_MAX_TOPICS][DS_STR_TOPIC];
    int32_t n_topics;
    bool auto_advance;   /* the carousel advances to the next screen by itself */
    uint32_t advance_ms; /* every this many ms (1 s to an hour) */
} ds_layout_t;

/*
 * Lifetime: a `const ds_layout_t *` from ds_model_layout and pointers into it stay valid
 * until the next change mask with the layout's bit (a different layout; DS_SLOT_MASK_ALL
 * counts) or a disconnect or forget (ds_model_forget_layout, a hello without layout). The
 * same layout re-sent (snapshots after subscribe, on unlock) keeps the block and sets no bit.
 */

/*
 * Parses the topic's data into *out. False when the data breaks a structure or count
 * bound (see above): *out is then zeroed and the caller keeps its previous layout.
 */
bool ds_layout_parse(ds_layout_t *out, const struct cJSON *data);

/* The topic is in layout.topics. */
bool ds_layout_lists(const ds_layout_t *l, const char *topic);

/* Name of the i-th topic of a widget; NULL for DS_LAYOUT_NO_TOPIC or i out of range. */
const char *ds_layout_widget_topic(const ds_layout_t *l, const ds_layout_widget_t *w, int i);

#endif /* DS_LAYOUT_H */
