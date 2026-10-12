/*
 * Waveshare ESP32-S3-Touch-LCD-7 board: 800×480 RGB panel (ST7262), GT911
 * touch and CH422G expander (backlight, resets, USB/CAN select), all
 * following the official Waveshare demo with LVGL 9 (ds_board.c).
 */
#ifndef DS_BOARD_H
#define DS_BOARD_H

#include "esp_err.h"
#include "esp_lcd_panel_ops.h"
#include "esp_lcd_touch.h"

#define DS_BOARD_H_RES 800
#define DS_BOARD_V_RES 480

typedef struct {
    /* RGB panel with two frame buffers in PSRAM (esp_lcd_rgb_panel_get_frame_buffer). */
    esp_lcd_panel_handle_t panel;
    /* NULL when touch did not respond (the screen then works without touch). */
    esp_lcd_touch_handle_t touch;
} ds_board_t;

/*
 * I2C, CH422G (backlight off, touch reset with GPIO4 low,
 * USB), RGB panel and GT911. A panel or I2C error: the error code (without an image there is no
 * point going on). A touch error only in the log, then touch = NULL.
 */
esp_err_t ds_board_init(ds_board_t *out);

/* Turns the backlight on (EXIO2). Called after the first rendered frame. */
esp_err_t ds_board_backlight_on(void);

#endif /* DS_BOARD_H */
