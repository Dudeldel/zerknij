/*
 * Local time for any moment (epoch) on the screens.
 *
 * The zone offset comes from clock.iso in the model (the daemon's zone; works
 * also without a zone database, e.g. on ESP), without localtime and TZ. "Today" relative to
 * ds_platform_epoch. Limitation: the current offset, so an hour on the
 * other side of a time change (DST) comes out an hour off.
 */
#ifndef DS_FMT_H
#define DS_FMT_H

#include <stddef.h>
#include <stdint.h>

#include "model/ds_model.h"

/*
 * Local time offset from UTC in seconds from the clock topic's iso
 * (the "Z" suffix or "±HH:MM", up to ±18 h). No model, empty or invalid
 * clock.iso: 0 (UTC).
 */
int32_t ds_fmt_offset_s(const ds_model_t *m);

/* "HH:MM" of local time (off from ds_fmt_offset_s); epoch 0 (none) gives "—". */
void ds_fmt_hhmm(int64_t epoch, int32_t off, char out[8]);

/*
 * Day and time: "dziś 13:20", "jutro 10:00", "czw 10:00" (abbreviated weekday),
 * further than a week or in the past "06.10 10:00"; 0 gives "—".
 */
void ds_fmt_day_hhmm(int64_t epoch, int32_t off, char *out, size_t cap);

/* Short: today "HH:MM", another day "DD.MM HH:MM"; 0 gives "—". */
void ds_fmt_when(int64_t epoch, int32_t off, char *out, size_t cap);

/* Number with decimals precision (0–2) and a decimal comma, e.g. "3,87". */
void ds_fmt_decimal(double value, int decimals, char *out, size_t cap);

/*
 * Polish noun declension after a number: one for 1; few when n % 10 is in 2–4
 * and n % 100 is outside 12–14; many otherwise (including 0).
 * E.g. ds_fmt_plural(n, "makro", "makra", "makr").
 */
const char *ds_fmt_plural(uint32_t n, const char *one, const char *few, const char *many);

/*
 * Size in powers of 1024 with the unit B, kB, MB, GB or TB (the largest in which
 * the value is ≥ 1): "0 B", "1,5 kB", "32,0 GB", "125 GB". B is an integer,
 * higher units have one decimal digit when the value rounded to 0.1 is less than
 * 100, otherwise an integer (halves round up). A buffer that is too small gives truncated text
 * with NUL; cap 0 and out NULL do nothing.
 */
void ds_fmt_bytes(uint64_t bytes, char *out, size_t cap);

/*
 * "{used} / {total} {unit}", e.g. "15,0 / 32,0 GB". The unit comes from total (as
 * in ds_fmt_bytes), each of the two numbers with the digit rule from ds_fmt_bytes.
 */
void ds_fmt_bytes_pair(uint64_t used, uint64_t total, char *out, size_t cap);

/*
 * Throughput: "{n} B/s" below 1024, above that kB/s, MB/s, GB/s (powers of 1024),
 * one decimal digit when the value rounded to 0.1 is less than 10,
 * otherwise an integer. DS_SYSTEM_NONE and negative values give "—".
 */
void ds_fmt_rate(int32_t bytes_per_s, char *out, size_t cap);

#endif /* DS_FMT_H */
