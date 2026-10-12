/*
 * ESP platform: monotonic time from esp_timer, Unix time and local time
 * from a base taken from the clock topic (ds_platform_esp_set_time), empty token
 * (USB link without a token) and the address "usb" (ignored by ds_net_usb.c).
 */
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#include "esp_timer.h"

#include "ds_platform.h"
#include "ds_platform_esp.h"
#include "ui/ds_fmt.h"

static bool s_time_set;
static int64_t s_base_epoch; /* s */
static int64_t s_base_us;    /* esp_timer_get_time() at the moment of setting */
static int32_t s_offset_s;

uint32_t ds_platform_ms(void)
{
    /* Truncation to 32 bits wraps around about every 49 days (as in ds_platform.h). */
    return (uint32_t)(esp_timer_get_time() / 1000);
}

void ds_platform_esp_set_time(int64_t epoch, int32_t offset_s)
{
    if (epoch <= 0) {
        return;
    }
    s_base_epoch = epoch;
    s_base_us = esp_timer_get_time();
    s_offset_s = offset_s;
    s_time_set = true;
}

int64_t ds_platform_epoch(void)
{
    if (!s_time_set) {
        return 0;
    }
    return s_base_epoch + (esp_timer_get_time() - s_base_us) / 1000000;
}

void ds_platform_local_hhmm(char out[6])
{
    if (!s_time_set) {
        snprintf(out, 6, "--:--");
        return;
    }
    /* The same arithmetic as the event hours (ds_fmt, host tests). */
    char buf[8];
    ds_fmt_hhmm(ds_platform_epoch(), s_offset_s, buf);
    if (strlen(buf) != 5u) {
        snprintf(out, 6, "--:--");
        return;
    }
    memcpy(out, buf, 6);
}

const char *ds_platform_token(void)
{
    return "";
}

const char *ds_platform_origin(void)
{
    return "usb";
}
