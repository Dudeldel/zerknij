/*
 * Firmware entry point: the board, then the UI loop task (like main_web.c, without
 * esp_lvgl_port): LVGL on two panel frame buffers in DIRECT mode with
 * waiting for the buffer swap (reference: ESP-IDF v6.1
 * examples/peripherals/lcd/rgb_panel, variant CONFIG_EXAMPLE_USE_DOUBLE_FB),
 * GT911 touch, the USB link port, ds_main_start and the ds_app_tick +
 * lv_timer_handler loop. All screen and link logic in this one task.
 *
 * ESP_LOG* logs only from constants (start, board errors); the connection and close
 * codes are logged by the shared code (ds_app, ds_link) through printf. Console on UART0.
 */
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "cJSON.h"
#include "esp_attr.h"
#include "esp_heap_caps.h"
#include "esp_lcd_panel_rgb.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lvgl.h"

#include "app/ds_app.h"
#include "ds_board.h"
#include "ds_platform.h"
#include "ds_platform_esp.h"
#include "ds_usb_port.h"
#include "main/ds_main.h"
#include "model/ds_model.h"
#include "ui/ds_fmt.h"

static const char *TAG = "ds_main";

#define DS_UI_TASK_STACK (32u * 1024u)
#define DS_UI_TASK_PRIO 4
#define DS_UI_TASK_CORE 1
/* Loop pause: as long as LVGL wants until the next timer, within 1–10 ms. */
#define DS_LOOP_MIN_MS 1u
#define DS_LOOP_MAX_MS 10u
/* Longest wait for the frame buffer swap (at 16 MHz a frame takes about 25 ms). */
#define DS_FB_WAIT_MS 100u

static ds_board_t s_board;
static TaskHandle_t s_ui_task;

/* The panel has finished reading the previous frame buffer: it can be drawn into again (ISR). */
static IRAM_ATTR bool on_frame_buf_complete(esp_lcd_panel_handle_t panel, const esp_lcd_rgb_panel_event_data_t *edata,
                                            void *user_ctx)
{
    (void)panel;
    (void)edata;
    (void)user_ctx;
    BaseType_t need_yield = pdFALSE;
    if (s_ui_task != NULL) {
        vTaskNotifyGiveFromISR(s_ui_task, &need_yield);
    }
    return need_yield == pdTRUE;
}

/* DIRECT mode: LVGL draws straight into the frame buffer; after the last area of the frame
 * the panel switches to that buffer. */
static void flush_cb(lv_display_t *disp, const lv_area_t *area, uint8_t *px_map)
{
    (void)area;
    if (!lv_display_flush_is_last(disp)) {
        lv_display_flush_ready(disp);
        return;
    }
    esp_lcd_panel_handle_t panel = lv_display_get_user_data(disp);
    /* A stale notification from the previous frame must not shorten the wait. */
    ulTaskNotifyTake(pdTRUE, 0);
    esp_lcd_panel_draw_bitmap(panel, 0, 0, DS_BOARD_H_RES, DS_BOARD_V_RES, px_map);
}

/* LVGL does not draw into the second buffer while the panel is displaying it. */
static void flush_wait_cb(lv_display_t *disp)
{
    if (lv_display_flush_is_last(disp)) {
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(DS_FB_WAIT_MS));
    }
    lv_display_flush_ready(disp);
}

static void touch_read_cb(lv_indev_t *indev, lv_indev_data_t *data)
{
    esp_lcd_touch_handle_t tp = lv_indev_get_user_data(indev);
    esp_lcd_touch_point_data_t pt[1];
    uint8_t cnt = 0;
    if (esp_lcd_touch_read_data(tp) == ESP_OK && esp_lcd_touch_get_data(tp, pt, &cnt, 1) == ESP_OK && cnt > 0u) {
        data->point.x = (int32_t)pt[0].x;
        data->point.y = (int32_t)pt[0].y;
        data->state = LV_INDEV_STATE_PRESSED;
    } else {
        data->state = LV_INDEV_STATE_RELEASED;
    }
}

/* Time from the clock topic: the board has no Wi-Fi or NTP. */
static void on_model_hook(const ds_model_t *m, ds_slot_mask_t changed)
{
    const ds_clock_t *clock = ds_model_clock(m, "clock");
    if ((changed & ds_model_mask(m, "clock")) != 0u && clock != NULL && clock->epoch > 0) {
        ds_platform_esp_set_time(clock->epoch, ds_fmt_offset_s(m));
    }
}

/* cJSON in PSRAM: the tree of a large message (up to 256 KiB of text) is thousands of small
 * nodes that below the 16 KiB threshold would land in internal DRAM. */
static void *json_malloc(size_t n)
{
    return heap_caps_malloc(n, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
}

static void json_free(void *p)
{
    heap_caps_free(p);
}

/* Model slots (topic data, up to tens of KB each) in PSRAM; internal memory only as a
 * fallback for small blocks. Aligned for max_align_t (the hook's contract in ds_model.h);
 * heap_caps_aligned_alloc blocks are freed with heap_caps_free (ESP-IDF v6.1). */
#define DS_MODEL_INTERNAL_MAX 1024u
#define DS_MODEL_ALIGN _Alignof(max_align_t)

static void *model_malloc(size_t n)
{
    void *p = heap_caps_aligned_alloc(DS_MODEL_ALIGN, n, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (p == NULL && n < DS_MODEL_INTERNAL_MAX) {
        p = heap_caps_aligned_alloc(DS_MODEL_ALIGN, n, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    }
    return p;
}

static lv_display_t *display_create(void)
{
    void *fb0 = NULL;
    void *fb1 = NULL;
    if (esp_lcd_rgb_panel_get_frame_buffer(s_board.panel, 2, &fb0, &fb1) != ESP_OK) {
        ESP_LOGE(TAG, "frame buffers unavailable");
        return NULL;
    }
    lv_display_t *disp = lv_display_create(DS_BOARD_H_RES, DS_BOARD_V_RES);
    if (disp == NULL) {
        return NULL;
    }
    lv_display_set_color_format(disp, LV_COLOR_FORMAT_RGB565);
    lv_display_set_user_data(disp, s_board.panel);
    lv_display_set_buffers(disp, fb0, fb1, (uint32_t)DS_BOARD_H_RES * DS_BOARD_V_RES * 2u,
                           LV_DISPLAY_RENDER_MODE_DIRECT);
    lv_display_set_flush_cb(disp, flush_cb);
    lv_display_set_flush_wait_cb(disp, flush_wait_cb);

    esp_lcd_rgb_panel_event_callbacks_t cbs = {
        .on_frame_buf_complete = on_frame_buf_complete,
    };
    if (esp_lcd_rgb_panel_register_event_callbacks(s_board.panel, &cbs, NULL) != ESP_OK) {
        ESP_LOGE(TAG, "panel callbacks failed");
    }
    return disp;
}

static void ui_task(void *arg)
{
    (void)arg;
    s_ui_task = xTaskGetCurrentTaskHandle();

    cJSON_Hooks hooks = {.malloc_fn = json_malloc, .free_fn = json_free};
    cJSON_InitHooks(&hooks);
    /* Before ds_main_start: ds_app_init allocates the model's slots. */
    ds_model_set_alloc(model_malloc, json_free);

    lv_init();
    lv_tick_set_cb(ds_platform_ms);
    lv_display_t *disp = display_create();
    if (disp == NULL) {
        ESP_LOGE(TAG, "display create failed");
        vTaskDelete(NULL);
        return;
    }
    if (s_board.touch != NULL) {
        lv_indev_t *indev = lv_indev_create();
        lv_indev_set_type(indev, LV_INDEV_TYPE_POINTER);
        lv_indev_set_read_cb(indev, touch_read_cb);
        lv_indev_set_user_data(indev, s_board.touch);
        lv_indev_set_display(indev, disp);
    }

    /* ds_link_init before ds_main_start (ds_app connects right away). */
    if (!ds_usb_port_start()) {
        ESP_LOGE(TAG, "usb port unavailable");
    }
    ds_main_start(disp, on_model_hook);

    /* First frame in the buffer, then the backlight (no flash of PSRAM garbage). */
    lv_refr_now(disp);
    if (ds_board_backlight_on() != ESP_OK) {
        ESP_LOGE(TAG, "backlight on failed");
    }
    ESP_LOGI(TAG, "ui loop");

    for (;;) {
        ds_app_tick();
        uint32_t wait = lv_timer_handler();
        if (wait < DS_LOOP_MIN_MS) {
            wait = DS_LOOP_MIN_MS;
        } else if (wait > DS_LOOP_MAX_MS) {
            wait = DS_LOOP_MAX_MS;
        }
        vTaskDelay(pdMS_TO_TICKS(wait));
    }
}

void app_main(void)
{
    /* DO NOT REMOVE AND DO NOT MOVE LOWER: this must be the first instruction.
     * With MINIMAL_BUILD (no VFS) stdout goes through esp_stdio/stdio_simple.c to
     * esp_rom_output_tx_one_char, i.e. the ROM uart_tx_one_char. On ESP32-S3
     * this function, as long as g_usb_print != 0 (set by esp_rom_install_uart_printf
     * at startup), writes every character first to USB-Serial-JTAG and only
     * then to UART0. Without this line every printf, ESP_LOG, LVGL log and
     * esp_rom_printf (also from ds_link and from a panic) would land between link frames
     * and corrupt them. The ESP console stays on UART0 only. */
    extern bool g_usb_print;
    g_usb_print = false;

    ESP_LOGI(TAG, "start");
    if (ds_board_init(&s_board) != ESP_OK) {
        ESP_LOGE(TAG, "board init failed");
        return;
    }
    if (xTaskCreatePinnedToCore(ui_task, "ds_ui", DS_UI_TASK_STACK, NULL, DS_UI_TASK_PRIO, NULL, DS_UI_TASK_CORE) !=
        pdPASS) {
        ESP_LOGE(TAG, "ui task create failed");
    }
}
