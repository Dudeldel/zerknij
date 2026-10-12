/*
 * Host platform (tests): time set from tests, local time always
 * in the Europe/Warsaw zone, fixed token and address. No network.
 */
#define _POSIX_C_SOURCE 200809L

#include <stdio.h>
#include <stdlib.h>
#include <time.h>

#include "ds_platform.h"

static uint32_t s_ms;
static int64_t s_epoch;
static const char *s_token = "test";

uint32_t ds_platform_ms(void)
{
    return s_ms;
}

int64_t ds_platform_epoch(void)
{
    return s_epoch;
}

void ds_platform_local_hhmm(char out[6])
{
    /* The zone is set on every call: the result does not depend on the environment's TZ. */
    setenv("TZ", "Europe/Warsaw", 1);
    tzset();

    time_t t = (time_t)s_epoch;
    struct tm tm;
    if (localtime_r(&t, &tm) == NULL) {
        snprintf(out, 6, "--:--");
        return;
    }
    snprintf(out, 6, "%02u:%02u", (unsigned)tm.tm_hour % 100u, (unsigned)tm.tm_min % 100u);
}

const char *ds_platform_token(void)
{
    return s_token;
}

const char *ds_platform_origin(void)
{
    return "127.0.0.1:8765";
}

void ds_platform_host_set_ms(uint32_t ms)
{
    s_ms = ms;
}

void ds_platform_host_set_epoch(int64_t epoch)
{
    s_epoch = epoch;
}

void ds_platform_host_set_token(const char *token)
{
    s_token = token != NULL ? token : "test";
}
