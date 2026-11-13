/*
 * Topic views (view.<topic>.<shape>, daemon core/views.py): the data of the generic
 * list, value and counter widgets.
 *
 * Text limits are the daemon's (Unicode characters); value and counter buffers are in
 * bytes with NUL, four bytes per character. A list view keeps its header and every item's
 * texts in one arena of DS_VIEW_LIST_ARENA bytes (uint16 offsets, read through the
 * ds_view_list_* and ds_view_item_* functions): texts are trimmed only when the whole list
 * does not fit, then the longest first, at a character boundary with "…" (ds_text_copy),
 * like other topics. Icon names, action names and action parameters must pass unchanged:
 * one that does not fit its limit is empty (an item without an icon or an action).
 */
#ifndef DS_VIEWS_H
#define DS_VIEWS_H

#include <stdbool.h>
#include <stdint.h>

/* cJSON tree (cJSON.h): the parsers take the data object of a topic message. */
struct cJSON;

/* Limits of the daemon's view models (characters). */
#define DS_VIEW_TEXT_CHARS 96
#define DS_VIEW_HEADER_CHARS 48
#define DS_VIEW_BADGE_CHARS 16
#define DS_VIEW_ICON_CHARS 32
#define DS_VIEW_MAX_ITEMS 20
/* Action parameters as compact JSON (bytes, like PARAMS_BYTES in the daemon). */
#define DS_VIEW_PARAMS_BYTES 128

/* Buffers (bytes with NUL). */
#define DS_VIEW_TEXT (DS_VIEW_TEXT_CHARS * 4 + 1)
#define DS_VIEW_HEADER (DS_VIEW_HEADER_CHARS * 4 + 1)
#define DS_VIEW_BADGE (DS_VIEW_BADGE_CHARS * 4 + 1)
#define DS_VIEW_ICON (DS_VIEW_ICON_CHARS + 1) /* a macro icon name (ASCII) */
#define DS_VIEW_ACTION_NAME 48                /* like DS_ACTION_NAME_CAP in ds_actions.h */
#define DS_VIEW_PARAMS (DS_VIEW_PARAMS_BYTES + 1)

/* Texts of one list view (header and items), offset 0 is the empty string. */
#define DS_VIEW_LIST_ARENA 6144u

/* Item texts by offset into the list's arena (read with ds_view_item_*). */
typedef struct {
    uint16_t title;
    uint16_t subtitle; /* empty: none */
    uint16_t icon;     /* empty: none */
    uint16_t badge;    /* empty: none */
    /* Action on a tap: name and parameters as a JSON object; has_action false: none. */
    uint16_t action;
    uint16_t params;
    bool has_action;
} ds_view_item_t;

typedef struct {
    uint16_t header;
    uint16_t used; /* arena bytes in use */
    ds_view_item_t items[DS_VIEW_MAX_ITEMS];
    int32_t n_items;
    /* The source's count (counter sources only). */
    bool has_count;
    int32_t count;
    char arena[DS_VIEW_LIST_ARENA];
} ds_view_list_t;

/* The list's header; "" for NULL. */
const char *ds_view_list_header(const ds_view_list_t *l);

/* Texts of item i; "" for NULL, an index out of range or a missing field. */
const char *ds_view_item_title(const ds_view_list_t *l, int i);
const char *ds_view_item_subtitle(const ds_view_list_t *l, int i);
const char *ds_view_item_icon(const ds_view_list_t *l, int i);
const char *ds_view_item_badge(const ds_view_list_t *l, int i);
/* The action's name and parameters (a JSON object); "" without an action. */
const char *ds_view_item_action(const ds_view_list_t *l, int i);
const char *ds_view_item_params(const ds_view_list_t *l, int i);
bool ds_view_item_has_action(const ds_view_list_t *l, int i);

typedef struct {
    char label[DS_VIEW_TEXT];
    char value[DS_VIEW_TEXT];
    char detail[DS_VIEW_TEXT]; /* empty: none */
    bool has_count;
    int32_t count;
} ds_view_value_t;

typedef struct {
    int32_t count;
    char label[DS_VIEW_TEXT];
} ds_view_counter_t;

/*
 * Parsers of a view's data into a zeroed struct; each returns the gate counter (the
 * view's count, -1 without one). Wrong types and missing fields give zero values.
 */
int32_t ds_view_parse_list(ds_view_list_t *d, const struct cJSON *data);
int32_t ds_view_parse_value(ds_view_value_t *d, const struct cJSON *data);
int32_t ds_view_parse_counter(ds_view_counter_t *d, const struct cJSON *data);

#endif /* DS_VIEWS_H */
