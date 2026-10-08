/*
 * Płytka Waveshare ESP32-S3-Touch-LCD-7: panel RGB 800×480 (ST7262), dotyk
 * GT911 i ekspander CH422G (podświetlenie, resety, wybór USB/CAN), wszystko
 * według oficjalnego dema Waveshare z LVGL 9 (ds_board.c).
 */
#ifndef DS_BOARD_H
#define DS_BOARD_H

#include "esp_err.h"
#include "esp_lcd_panel_ops.h"
#include "esp_lcd_touch.h"

#define DS_BOARD_H_RES 800
#define DS_BOARD_V_RES 480

typedef struct {
    /* Panel RGB z dwoma buforami ramki w PSRAM (esp_lcd_rgb_panel_get_frame_buffer). */
    esp_lcd_panel_handle_t panel;
    /* NULL, gdy dotyk nie odpowiedział (ekran działa wtedy bez dotyku). */
    esp_lcd_touch_handle_t touch;
} ds_board_t;

/*
 * I2C, CH422G (podświetlenie wyłączone, reset dotyku z GPIO4 w stanie niskim,
 * USB), panel RGB i GT911. Błąd panelu albo I2C: kod błędu (bez obrazu nie ma
 * sensu iść dalej). Błąd dotyku tylko w logu, wtedy touch = NULL.
 */
esp_err_t ds_board_init(ds_board_t *out);

/* Włącza podświetlenie (EXIO2). Woła się po pierwszej wyrenderowanej klatce. */
esp_err_t ds_board_backlight_on(void);

#endif /* DS_BOARD_H */
