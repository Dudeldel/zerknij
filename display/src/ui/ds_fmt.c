/* Local time and numbers on the screens (no localtime: the offset comes from the platform layer). */
#include "ds_fmt.h"

#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#include "ds_platform.h"
#include "model/ds_time.h"

#define DS_FMT_DAY_S 86400

/* Division rounding down (also for negatives). */
static int64_t floor_div(int64_t a, int64_t b)
{
    int64_t q = a / b;
    return (a % b != 0 && (a < 0) != (b < 0)) ? q - 1 : q;
}

static bool two_digits(const char *p, int *out)
{
    if (p[0] < '0' || p[0] > '9' || p[1] < '0' || p[1] > '9') {
        return false;
    }
    *out = (p[0] - '0') * 10 + (p[1] - '0');
    return true;
}

int32_t ds_fmt_offset_s(const ds_model_t *m)
{
    const ds_clock_t *clock = m != NULL ? ds_model_clock(m, "clock") : NULL;
    if (clock == NULL) {
        return 0;
    }
    const char *iso = clock->iso;
    int64_t epoch = 0;
    /* First the whole string must be a valid ISO 8601 time with a zone. */
    if (!ds_iso8601_to_epoch(iso, &epoch)) {
        return 0;
    }
    size_t len = strlen(iso);
    if (len >= 1 && iso[len - 1] == 'Z') {
        return 0;
    }
    if (len < 6) {
        return 0;
    }
    const char *z = iso + len - 6;
    int hh = 0;
    int mm = 0;
    if ((z[0] != '+' && z[0] != '-') || !two_digits(z + 1, &hh) || z[3] != ':' ||
        !two_digits(z + 4, &mm) || hh > 18 || mm > 59) {
        return 0;
    }
    int32_t off = (int32_t)(hh * 3600 + mm * 60);
    return z[0] == '-' ? -off : off;
}

/* "HH:MM" for local time local (seconds with the offset). */
static void hhmm_of_local(int64_t local, char out[8])
{
    int64_t sec = local - floor_div(local, DS_FMT_DAY_S) * DS_FMT_DAY_S;
    snprintf(out, 8, "%02d:%02d", (int)(sec / 3600), (int)(sec / 60 % 60));
}

void ds_fmt_hhmm(int64_t epoch, int32_t off, char out[8])
{
    if (epoch == 0) {
        snprintf(out, 8, "%s", "—");
        return;
    }
    hhmm_of_local(epoch + off, out);
}

/* "DD.MM" of day day (days since 1970-01-01): civil_from_days (H. Hinnant). */
static void ddmm_of_day(int64_t day, char out[8])
{
    int64_t z = day + 719468;
    int64_t era = floor_div(z, 146097);
    int64_t doe = z - era * 146097;
    int64_t yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    int64_t doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    int64_t mp = (5 * doy + 2) / 153;
    int d = (int)(doy - (153 * mp + 2) / 5 + 1);
    int m = (int)(mp < 10 ? mp + 3 : mp - 9);
    snprintf(out, 8, "%02d.%02d", d, m);
}

void ds_fmt_when(int64_t epoch, int32_t off, char *out, size_t cap)
{
    if (out == NULL || cap == 0) {
        return;
    }
    if (epoch == 0) {
        snprintf(out, cap, "%s", "—");
        return;
    }
    int64_t day = floor_div(epoch + off, DS_FMT_DAY_S);
    int64_t today = floor_div(ds_platform_epoch() + off, DS_FMT_DAY_S);
    char hhmm[8];
    hhmm_of_local(epoch + off, hhmm);
    if (day == today) {
        snprintf(out, cap, "%s", hhmm);
    } else {
        char ddmm[8];
        ddmm_of_day(day, ddmm);
        snprintf(out, cap, "%s %s", ddmm, hhmm);
    }
}

void ds_fmt_day_hhmm(int64_t epoch, int32_t off, char *out, size_t cap)
{
    static const char *const k_days[7] = {"pn", "wt", "śr", "czw", "pt", "sob", "nd"};
    if (out == NULL || cap == 0) {
        return;
    }
    if (epoch == 0) {
        snprintf(out, cap, "%s", "—");
        return;
    }
    int64_t day = floor_div(epoch + off, DS_FMT_DAY_S);
    int64_t today = floor_div(ds_platform_epoch() + off, DS_FMT_DAY_S);
    char hhmm[8];
    hhmm_of_local(epoch + off, hhmm);
    int64_t diff = day - today;
    if (diff == 0) {
        snprintf(out, cap, "dziś %s", hhmm);
    } else if (diff == 1) {
        snprintf(out, cap, "jutro %s", hhmm);
    } else if (diff > 1 && diff < 7) {
        /* 1970-01-01 is a Thursday (index 3 from Monday). */
        int64_t wd = day + 3 - floor_div(day + 3, 7) * 7;
        snprintf(out, cap, "%s %s", k_days[wd], hhmm);
    } else {
        char ddmm[8];
        ddmm_of_day(day, ddmm);
        snprintf(out, cap, "%s %s", ddmm, hhmm);
    }
}

void ds_fmt_decimal(double value, int decimals, char *out, size_t cap)
{
    if (out == NULL || cap == 0) {
        return;
    }
    if (decimals < 0) {
        decimals = 0;
    } else if (decimals > 2) {
        decimals = 2;
    }
    /* Values outside a sensible range (also NaN) without long strings. */
    if (!(value > -1e12 && value < 1e12)) {
        snprintf(out, cap, "%s", "—");
        return;
    }
    char buf[48];
    snprintf(buf, sizeof(buf), "%.*f", decimals, value);
    char *dot = strchr(buf, '.');
    if (dot != NULL) {
        *dot = ',';
    }
    snprintf(out, cap, "%s", buf);
}

const char *ds_fmt_plural(uint32_t n, const char *one, const char *few, const char *many)
{
    if (n == 1) {
        return one;
    }
    uint32_t tens = n % 100;
    uint32_t units = n % 10;
    if (units >= 2 && units <= 4 && (tens < 12 || tens > 14)) {
        return few;
    }
    return many;
}

/* --- bytes and throughput (integers: exact result, no double) --- */

/*
 * Value bytes / 2^shift (without a unit) with one decimal digit (halves
 * round up) or an integer when rounded to 0.1 it is at least
 * int_from_tenths tenths. The carry from the remainder does not overflow: remainder < 2^40.
 */
static void fmt_scaled(uint64_t bytes, unsigned shift, uint64_t int_from_tenths, char *out,
                       size_t cap)
{
    uint64_t unit_size = (uint64_t)1 << shift;
    uint64_t whole = bytes >> shift;
    uint64_t rem = bytes & (unit_size - 1u);
    uint64_t tenths = whole * 10u + ((rem * 10u + unit_size / 2u) >> shift);
    if (tenths >= int_from_tenths) {
        uint64_t rounded = whole + (rem >= unit_size / 2u ? 1u : 0u);
        snprintf(out, cap, "%llu", (unsigned long long)rounded);
    } else {
        snprintf(out, cap, "%llu,%llu", (unsigned long long)(tenths / 10u),
                 (unsigned long long)(tenths % 10u));
    }
}

/* Byte unit: index 0 (B) to 4 (TB) with the largest power of 1024 not greater than bytes. */
static unsigned byte_unit(uint64_t bytes)
{
    unsigned k = 0;
    while (k < 4 && (bytes >> (10u * (k + 1u))) != 0) {
        k++;
    }
    return k;
}

static const char *const k_byte_units[] = {"B", "kB", "MB", "GB", "TB"};

void ds_fmt_bytes(uint64_t bytes, char *out, size_t cap)
{
    if (out == NULL || cap == 0) {
        return;
    }
    unsigned k = byte_unit(bytes);
    if (k == 0) {
        snprintf(out, cap, "%llu B", (unsigned long long)bytes);
        return;
    }
    char text[32];
    fmt_scaled(bytes, 10u * k, 1000, text, sizeof(text));
    snprintf(out, cap, "%s %s", text, k_byte_units[k]);
}

void ds_fmt_bytes_pair(uint64_t used, uint64_t total, char *out, size_t cap)
{
    if (out == NULL || cap == 0) {
        return;
    }
    unsigned k = byte_unit(total);
    char a[32];
    char b[32];
    if (k == 0) {
        snprintf(a, sizeof(a), "%llu", (unsigned long long)used);
        snprintf(b, sizeof(b), "%llu", (unsigned long long)total);
    } else {
        fmt_scaled(used, 10u * k, 1000, a, sizeof(a));
        fmt_scaled(total, 10u * k, 1000, b, sizeof(b));
    }
    snprintf(out, cap, "%s / %s %s", a, b, k_byte_units[k]);
}

void ds_fmt_rate(int32_t bytes_per_s, char *out, size_t cap)
{
    if (out == NULL || cap == 0) {
        return;
    }
    if (bytes_per_s < 0) { /* also DS_SYSTEM_NONE */
        snprintf(out, cap, "%s", "—");
        return;
    }
    uint64_t v = (uint64_t)bytes_per_s;
    unsigned k = byte_unit(v);
    if (k == 0) {
        snprintf(out, cap, "%llu B/s", (unsigned long long)v);
        return;
    }
    char text[32];
    fmt_scaled(v, 10u * k, 100, text, sizeof(text));
    snprintf(out, cap, "%s %s/s", text, k_byte_units[k]);
}
