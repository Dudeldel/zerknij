/*
 * Window in the middle of the screen (part of the ds_ui singleton): title, "Zamknij"
 * (Close) button, scrollable content on a dimmed background. One at a time.
 */
#ifndef DS_MODAL_H
#define DS_MODAL_H

#include <stdbool.h>

#include "lvgl.h"

/* Window layer on parent (on top, hidden). */
void ds_modal_init(lv_obj_t *parent);

/*
 * Opens the window (closing the previous one) and returns an empty container for the content
 * (flex column, vertically scrollable). Outside active, without a connection and without
 * the shell NULL.
 *
 * The container and everything the screen creates in it are valid only until the window
 * is closed. The window is closed by: the background, "Zamknij", ds_modal_close, a subsequent ds_modal_open,
 * a lock and a disconnect. A screen that holds pointers into the content (e.g. to
 * write in an action result) sets ds_modal_set_on_close right after opening
 * and forgets the pointers in it (and cancels a pending action through ds_ui_cancel).
 */
lv_obj_t *ds_modal_open(const char *title);

/*
 * Like ds_modal_open, but a full-screen window: 800×480 at (0, 0), without
 * rounding, it also covers the top bar. The same closing rules
 * and ds_modal_set_on_close; a subsequent ds_modal_open returns to the normal window.
 */
lv_obj_t *ds_modal_open_full(const char *title);

/*
 * Close callback of the current window: called exactly once, on close
 * for any reason, after the window is hidden (the content is already invalid). Without
 * an open window it does nothing. A subsequent ds_modal_open starts without a callback.
 */
void ds_modal_set_on_close(void (*on_close)(void *user), void *user);

/* Closes the window and removes the content (asynchronously, so it can be called from a button in the window). */
void ds_modal_close(void);

bool ds_modal_is_open(void);

/* Disabled (lock, no connection): closes the window, ds_modal_open gives NULL. */
void ds_modal_set_enabled(bool enabled);

#endif /* DS_MODAL_H */
