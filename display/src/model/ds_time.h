/*
 * ISO 8601 time from the daemon protocol.
 */
#ifndef DS_TIME_H
#define DS_TIME_H

#include <stdbool.h>
#include <stdint.h>

/*
 * The form YYYY-MM-DDTHH:MM[:SS[.ffffff]](Z|±HH:MM) to Unix time in seconds
 * (fraction of a second discarded). An invalid date, hour, zone or characters
 * after the end of the string give false, and *out stays unchanged.
 */
bool ds_iso8601_to_epoch(const char *s, int64_t *out);

#endif /* DS_TIME_H */
