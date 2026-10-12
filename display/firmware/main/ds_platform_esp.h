/*
 * ESP platform (ds_platform.h): time from esp_timer, local time from the daemon's
 * clock topic (the board has no Wi-Fi or NTP), no token, address "usb".
 * Everything is called by the UI loop (one task), so no locks.
 */
#ifndef DS_PLATFORM_ESP_H
#define DS_PLATFORM_ESP_H

#include <stdint.h>

/*
 * Sets the time base: epoch (s) now and the daemon's zone offset (s).
 * ds_platform_epoch and ds_platform_local_hhmm count on from it, also without
 * a connection. Before the first call: 0 and "--:--". epoch <= 0 is ignored.
 */
void ds_platform_esp_set_time(int64_t epoch, int32_t offset_s);

#endif /* DS_PLATFORM_ESP_H */
