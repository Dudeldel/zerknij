/*
 * The resolved layout (topic `layout`, daemon layout/model.py, layouts spec §7):
 * screens with their widgets, the top bar's counters, the macros screen and the topics
 * the display subscribes to besides the four it always has.
 *
 * Static bounds: a layout over any of them (too many screens, widgets, bar entries or
 * topics, a name longer than its limit, a position outside the grid) is rejected as a
 * whole, never trimmed. Topic names and option values must pass unchanged.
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
#define DS_LAYOUT_ICON 24
#define DS_LAYOUT_COLOR 12
#define DS_LAYOUT_TYPE 24
#define DS_LAYOUT_OPTION 16       /* options agent and app */
#define DS_LAYOUT_OPTION_TOPIC 48 /* option topic (source topic of a generic widget) */

/* Topic `layout`: a core topic, visible while locked, never removed from the model. */
#define DS_TOPIC_LAYOUT "layout"

typedef enum {
    DS_LAYOUT_REASON_NONE, /* available, or no reason given */
    DS_LAYOUT_REASON_UNKNOWN_TYPE,
    DS_LAYOUT_REASON_MODULE_OFF,
    DS_LAYOUT_REASON_OTHER /* a reason this display does not know (newer daemon) */
} ds_layout_reason_t;

/*
 * Kind of a top bar entry. CHATS counts chat and discord together (its topic is always
 * chat); COUNTER is a module's counter view (view.<topic>.counter in topic); OTHER is a
 * kind this display does not know (newer daemon).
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
    char type[DS_LAYOUT_TYPE];
    uint8_t at[2];   /* column, row of the top-left cell */
    uint8_t size[2]; /* columns, rows */
    /* Options (empty when absent). */
    char agent[DS_LAYOUT_OPTION];
    char app[DS_LAYOUT_OPTION];
    char topic[DS_LAYOUT_OPTION_TOPIC];
    /* Topics the widget reads. */
    char topics[DS_LAYOUT_WIDGET_TOPICS][DS_STR_TOPIC];
    int32_t n_topics;
    bool available;
    ds_layout_reason_t reason;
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
    int32_t n_screens; /* may be 0: nothing enabled */
    int32_t macros_screen; /* -1: no macros widget */
    char topics[DS_LAYOUT_MAX_TOPICS][DS_STR_TOPIC];
    int32_t n_topics;
} ds_layout_t;

/*
 * Parses the topic's data into *out. False when the data breaks a bound or the
 * structure (version other than 1, a missing list, a screen index out of range):
 * *out is then zeroed and the caller keeps its previous layout.
 */
bool ds_layout_parse(ds_layout_t *out, const struct cJSON *data);

/* The topic is in layout.topics. */
bool ds_layout_lists(const ds_layout_t *l, const char *topic);

#endif /* DS_LAYOUT_H */
