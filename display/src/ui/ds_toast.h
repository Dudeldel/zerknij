/*
 * Notifications (part of the ds_ui singleton): a tile sliding in from the top
 * (200 ms) for 5 s, a queue of at most 10 pending (on overflow
 * the oldest are dropped). An error (4 s) and "Cofnij" (Undo, 5 s) show up immediately,
 * and the displaced notification returns to the front of the queue.
 */
#ifndef DS_TOAST_H
#define DS_TOAST_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "lvgl.h"
#include "model/ds_proto.h"

#define DS_TOAST_QUEUE_MAX 10
#define DS_TOAST_SLIDE_MS 200u
#define DS_TOAST_EVENT_MS 5000u
#define DS_TOAST_ERROR_MS 4000u
#define DS_TOAST_UNDO_MS 5000u
#define DS_TOAST_INFO_MS 3000u

/* Tile on parent (on top); without notifications until ds_toast_set_enabled(true). */
void ds_toast_init(lv_obj_t *parent);

/* Disabled (lock, no connection): clears the queue and hides the tile, skips new ones. */
void ds_toast_set_enabled(bool enabled);

/* Event notification (session.changed and unknown ones are skipped). */
void ds_toast_event(const ds_event_t *ev);

/* Red tile with a message for 4 s. */
void ds_toast_error(const char *message);

/*
 * Information after a tap (e.g. "Odświeżanie…", "Otwarto spotkanie"): icon
 * and header of the source of topic topic (protocol name), text; immediately, for 3 s.
 * One displaced by an error or "Cofnij" does not return; a shown "Cofnij" returns
 * after it with the rest of its time.
 */
void ds_toast_info(const char *topic, const char *text);

/*
 * Tile with text and a "Cofnij" (Undo) button for 5 s; a tap calls
 * on_undo(user). After it disappears, is displaced or on lock on_undo is not called.
 */
void ds_toast_undo(const char *text, void (*on_undo)(void *), void *user);

/* Removes the shown tile and the pending ones. */
void ds_toast_clear(void);

/* Passage of time: end of the show and the next one from the queue. */
void ds_toast_tick(uint32_t now_ms);

/* Number of pending (without the shown one). */
size_t ds_toast_queue_len(void);

/* Shown tile or NULL. */
lv_obj_t *ds_toast_current(void);

#endif /* DS_TOAST_H */
