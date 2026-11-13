/*
 * Lock layer (part of the ds_ui singleton): a full screen with a dimmed
 * clock. On lock the time and date from the clock topic, without a connection
 * the time from ds_platform_local_hhmm, an icon and "Brak połączenia z daemonem";
 * connected to a daemon without layouts the time and date, an icon and
 * "Brak układu: zaktualizuj daemona".
 * Apart from the clock no topic content.
 */
#ifndef DS_LOCKED_H
#define DS_LOCKED_H

#include <stdint.h>

#include "lvgl.h"
#include "model/ds_model.h"

#define DS_C_LOCKED_BG 0x1a1714
#define DS_C_LOCKED_TEXT 0x8a8178

/* NO_LAYOUT: connected and active, but the daemon has no layout (the clock and a hint). */
typedef enum {
    DS_LOCKED_HIDDEN,
    DS_LOCKED_SESSION,
    DS_LOCKED_DISCONNECTED,
    DS_LOCKED_NO_LAYOUT
} ds_locked_mode_t;

/* Layer on parent (on top, hidden). */
lv_obj_t *ds_locked_create(lv_obj_t *parent);

/* Mode and texts (m may be NULL: then the time comes from the platform). */
void ds_locked_set(ds_locked_mode_t mode, const ds_model_t *m);

ds_locked_mode_t ds_locked_mode(void);

/* Time from the platform (without a connection or clock without a time) refreshed this often. */
#define DS_LOCKED_CLOCK_REFRESH_MS 1000u

/* Refreshes the time from the platform at most every DS_LOCKED_CLOCK_REFRESH_MS. */
void ds_locked_tick(uint32_t now_ms);

/* Text for no connection; NULL restores "Brak połączenia z daemonem". */
void ds_locked_set_offline_text(const char *text);

/* Layer to the top (above the window and notifications). */
void ds_locked_raise(void);

#endif /* DS_LOCKED_H */
