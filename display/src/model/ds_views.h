/*
 * Topic views (view.<topic>.<shape>, daemon core/views.py): the data of the generic
 * list, value and counter widgets.
 *
 * Text limits are the daemon's (Unicode characters) and the buffers are in bytes with
 * NUL: four bytes per character, except the list items' title and subtitle (two bytes
 * per character: twenty items per list view, see the memory budget in the layouts
 * spec §9). A longer text is trimmed at a character boundary with "…" (ds_text_copy).
 * Icon names, action names and action parameters must pass unchanged: one that does
 * not fit is empty (an item without an icon or without an action), never trimmed.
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
#define DS_VIEW_ITEM_TEXT (DS_VIEW_TEXT_CHARS * 2 + 1)
#define DS_VIEW_HEADER (DS_VIEW_HEADER_CHARS * 4 + 1)
#define DS_VIEW_BADGE (DS_VIEW_BADGE_CHARS * 4 + 1)
#define DS_VIEW_ICON (DS_VIEW_ICON_CHARS + 1) /* a macro icon name (ASCII) */
#define DS_VIEW_ACTION_NAME 48                /* like DS_ACTION_NAME_CAP in ds_actions.h */
#define DS_VIEW_PARAMS (DS_VIEW_PARAMS_BYTES + 1)

typedef struct {
    char title[DS_VIEW_ITEM_TEXT];
    char subtitle[DS_VIEW_ITEM_TEXT]; /* empty: none */
    char icon[DS_VIEW_ICON];          /* empty: none */
    char badge[DS_VIEW_BADGE];        /* empty: none */
    /* Action on a tap: name and parameters as a JSON object; has_action false: none. */
    bool has_action;
    char action[DS_VIEW_ACTION_NAME];
    char params[DS_VIEW_PARAMS];
} ds_view_item_t;

typedef struct {
    char header[DS_VIEW_HEADER];
    ds_view_item_t items[DS_VIEW_MAX_ITEMS];
    int32_t n_items;
    /* The source's count (counter sources only). */
    bool has_count;
    int32_t count;
} ds_view_list_t;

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
