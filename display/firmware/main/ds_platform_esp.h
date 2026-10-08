/*
 * Platforma ESP (ds_platform.h): czas z esp_timer, godzina z tematu clock
 * daemona (płytka nie ma Wi-Fi ani NTP), bez tokenu, adres "usb".
 * Wszystko woła pętla UI (jedno zadanie), więc bez blokad.
 */
#ifndef DS_PLATFORM_ESP_H
#define DS_PLATFORM_ESP_H

#include <stdint.h>

/*
 * Ustawia bazę czasu: epoch (s) teraz i przesunięcie strefy daemona (s).
 * ds_platform_epoch i ds_platform_local_hhmm liczą od niej dalej, także bez
 * połączenia. Przed pierwszym wywołaniem: 0 i "--:--". epoch <= 0 pomijane.
 */
void ds_platform_esp_set_time(int64_t epoch, int32_t offset_s);

#endif /* DS_PLATFORM_ESP_H */
