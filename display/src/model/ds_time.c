/* ISO 8601 time from the protocol to epoch (description in ds_time.h). */
#include "model/ds_time.h"

#include <stddef.h>

/* Exactly n digits from s; the result in *out. */
static bool digits(const char *s, int n, int *out)
{
    int v = 0;
    for (int i = 0; i < n; i++) {
        if (s[i] < '0' || s[i] > '9') {
            return false;
        }
        v = v * 10 + (s[i] - '0');
    }
    *out = v;
    return true;
}

static bool is_leap(int y)
{
    return (y % 4 == 0 && y % 100 != 0) || y % 400 == 0;
}

static int days_in_month(int y, int m)
{
    static const int k_days[12] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
    return m == 2 && is_leap(y) ? 29 : k_days[m - 1];
}

/* Days since 1970-01-01 (days_from_civil algorithm, H. Hinnant). */
static int64_t days_from_civil(int y, int m, int d)
{
    y -= m <= 2;
    int64_t era = (y >= 0 ? y : y - 399) / 400;
    int64_t yoe = y - era * 400;
    int64_t doy = (153 * (m + (m > 2 ? -3 : 9)) + 2) / 5 + d - 1;
    int64_t doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    return era * 146097 + doe - 719468;
}

bool ds_iso8601_to_epoch(const char *s, int64_t *out)
{
    if (s == NULL || out == NULL) {
        return false;
    }
    int y, mo, d, h, mi, sec = 0;
    /* Every character check ends at NUL, so we never read past the string. */
    if (!digits(s, 4, &y) || s[4] != '-' || !digits(s + 5, 2, &mo) || s[7] != '-' ||
        !digits(s + 8, 2, &d) || s[10] != 'T' || !digits(s + 11, 2, &h) || s[13] != ':' ||
        !digits(s + 14, 2, &mi)) {
        return false;
    }
    const char *p = s + 16;
    if (*p == ':') {
        if (!digits(p + 1, 2, &sec)) {
            return false;
        }
        p += 3;
        if (*p == '.') {
            /* Fraction of a second: 1–9 digits, discarded. */
            int n = 0;
            p++;
            while (*p >= '0' && *p <= '9') {
                p++;
                if (++n > 9) {
                    return false;
                }
            }
            if (n == 0) {
                return false;
            }
        }
    }

    int offset_s;
    if (*p == 'Z') {
        offset_s = 0;
        p++;
    } else if (*p == '+' || *p == '-') {
        int oh, om;
        if (!digits(p + 1, 2, &oh) || p[3] != ':' || !digits(p + 4, 2, &om) || oh > 23 || om > 59) {
            return false;
        }
        offset_s = (oh * 3600 + om * 60) * (*p == '-' ? -1 : 1);
        p += 6;
    } else {
        return false;
    }
    if (*p != '\0') {
        return false;
    }

    if (mo < 1 || mo > 12 || d < 1 || d > days_in_month(y, mo) || h > 23 || mi > 59 || sec > 59) {
        return false;
    }
    *out = days_from_civil(y, mo, d) * 86400 + h * 3600 + mi * 60 + sec - offset_s;
    return true;
}
