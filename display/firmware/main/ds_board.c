/*
 * Waveshare ESP32-S3-Touch-LCD-7 board.
 *
 * Reference: the official Waveshare demo with LVGL 9,
 *   https://github.com/waveshareteam/ESP32-S3-Touch-LCD-7
 *   examples/ESP-IDF/09_lvgl_v9_demo/components/waveshare_rgb_lcd_port.{c,h},
 *   commit bc51a84b30c0cea018fee6e0d7427ec10102060e (2026-07-25):
 *   pins, PCLK 16 MHz, HSYNC/VSYNC timings, pclk_active_neg, bounce buffer
 *   800×20 pixels, PSRAM alignment 64 B, CH422G at 0x24 and 0x38, GT911 0x5D.
 * Differences from the demo:
 *   - the new i2c_master API instead of i2c_param_config/i2c_driver_install;
 *   - ESP-IDF v6.1 has no psram_trans_align: PSRAM alignment and DMA bursts are
 *     dma_burst_size = 64 (the v6.1 rgb_panel example sets it the same way);
 *   - CH422G order from the plan: outputs 0x18, after 100 ms 0x1A, after the first
 *     frame 0x1E; EXIO5 (USB/CAN select) always 0, i.e. USB (the demo writes 0x2C and
 *     0x2E during the touch reset, with EXIO5 = 1, and only then 0x1E).
 *
 * CH422G output bits (EXIOn = bit n): EXIO1 touch reset (1 run), EXIO2
 * backlight, EXIO3 LCD reset (1 run), EXIO4 SD card CS (1 inactive),
 * EXIO5 USB/CAN select (0 = USB).
 */
#include <stdbool.h>

#include "driver/gpio.h"
#include "driver/i2c_master.h"
#include "esp_check.h"
#include "esp_lcd_io_i2c.h"
#include "esp_lcd_panel_io.h"
#include "esp_lcd_panel_rgb.h"
#include "esp_lcd_touch_gt911.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include "ds_board.h"

static const char *TAG = "ds_board";

/* RGB panel */
#define DS_LCD_PCLK_HZ (16 * 1000 * 1000)
#define DS_LCD_DATA_WIDTH 16
/* Bounce buffer: 20 lines (16 000 pixels) as in the demo and in the IDF rgb_panel example
 * (the field counts pixels, not bytes; "800×10" in the plan is a misreading).
 * Must divide the frame size (384 000 pixels). Two buffers of 32 000 B in
 * internal DMA memory. */
#define DS_LCD_BOUNCE_PX (DS_BOARD_H_RES * 20)
#define DS_LCD_DMA_BURST 64
#define DS_PIN_HSYNC GPIO_NUM_46
#define DS_PIN_VSYNC GPIO_NUM_3
#define DS_PIN_DE GPIO_NUM_5
#define DS_PIN_PCLK GPIO_NUM_7

/* I2C (CH422G and GT911) */
#define DS_PIN_SDA GPIO_NUM_8
#define DS_PIN_SCL GPIO_NUM_9
#define DS_I2C_HZ 400000
#define DS_I2C_TIMEOUT_MS 100

/* CH422G: mode address (0x01 enables the outputs) and the output byte address */
#define DS_CH422G_MODE_ADDR 0x24
#define DS_CH422G_MODE_OUTPUT 0x01
#define DS_CH422G_OUT_ADDR 0x38
#define DS_EXIO_TP_RST (1u << 1)
#define DS_EXIO_BACKLIGHT (1u << 2)
#define DS_EXIO_LCD_RST (1u << 3)
#define DS_EXIO_SD_CS (1u << 4)
/* EXIO5 (USB/CAN select): never set, 0 = USB */
#define DS_OUT_TP_RESET (DS_EXIO_LCD_RST | DS_EXIO_SD_CS)                    /* 0x18 */
#define DS_OUT_RUN (DS_OUT_TP_RESET | DS_EXIO_TP_RST)                        /* 0x1A */
#define DS_OUT_RUN_BACKLIGHT (DS_OUT_RUN | DS_EXIO_BACKLIGHT)                /* 0x1E */

/* GT911: the interrupt line (GPIO4) low when leaving reset
 * selects address 0x5D; then input. */
#define DS_PIN_TP_INT GPIO_NUM_4

static i2c_master_bus_handle_t s_bus;
static i2c_master_dev_handle_t s_ch422g_mode;
static i2c_master_dev_handle_t s_ch422g_out;

static esp_err_t ch422g_write(i2c_master_dev_handle_t dev, uint8_t value)
{
    return i2c_master_transmit(dev, &value, 1, DS_I2C_TIMEOUT_MS);
}

static esp_err_t i2c_init(void)
{
    i2c_master_bus_config_t bus = {
        .i2c_port = -1,
        .sda_io_num = DS_PIN_SDA,
        .scl_io_num = DS_PIN_SCL,
        .clk_source = I2C_CLK_SRC_DEFAULT,
        .glitch_ignore_cnt = 7,
        .flags.enable_internal_pullup = true,
    };
    ESP_RETURN_ON_ERROR(i2c_new_master_bus(&bus, &s_bus), TAG, "i2c bus");
    i2c_device_config_t dev = {
        .dev_addr_length = I2C_ADDR_BIT_LEN_7,
        .device_address = DS_CH422G_MODE_ADDR,
        .scl_speed_hz = DS_I2C_HZ,
    };
    ESP_RETURN_ON_ERROR(i2c_master_bus_add_device(s_bus, &dev, &s_ch422g_mode), TAG, "ch422g mode");
    dev.device_address = DS_CH422G_OUT_ADDR;
    ESP_RETURN_ON_ERROR(i2c_master_bus_add_device(s_bus, &dev, &s_ch422g_out), TAG, "ch422g out");
    return ESP_OK;
}

/* CH422G: outputs, touch reset with GPIO4 low (GT911 address 0x5D),
 * LCD out of reset, backlight off, USB. */
static esp_err_t expander_init(void)
{
    ESP_RETURN_ON_ERROR(ch422g_write(s_ch422g_mode, DS_CH422G_MODE_OUTPUT), TAG, "ch422g mode");

    gpio_config_t out = {
        .pin_bit_mask = 1ULL << DS_PIN_TP_INT,
        .mode = GPIO_MODE_OUTPUT,
    };
    ESP_RETURN_ON_ERROR(gpio_config(&out), TAG, "tp int out");
    ESP_RETURN_ON_ERROR(gpio_set_level(DS_PIN_TP_INT, 0), TAG, "tp int low");

    ESP_RETURN_ON_ERROR(ch422g_write(s_ch422g_out, DS_OUT_TP_RESET), TAG, "ch422g 0x18");
    vTaskDelay(pdMS_TO_TICKS(100));
    ESP_RETURN_ON_ERROR(ch422g_write(s_ch422g_out, DS_OUT_RUN), TAG, "ch422g 0x1a");
    /* GT911 reads the interrupt line when leaving reset; the demo waits 200 ms. */
    vTaskDelay(pdMS_TO_TICKS(200));

    gpio_config_t in = {
        .pin_bit_mask = 1ULL << DS_PIN_TP_INT,
        .mode = GPIO_MODE_INPUT,
    };
    ESP_RETURN_ON_ERROR(gpio_config(&in), TAG, "tp int in");
    return ESP_OK;
}

static esp_err_t panel_init(esp_lcd_panel_handle_t *panel)
{
    esp_lcd_rgb_panel_config_t cfg = {
        .clk_src = LCD_CLK_SRC_DEFAULT,
        .timings = {
            .pclk_hz = DS_LCD_PCLK_HZ,
            .h_res = DS_BOARD_H_RES,
            .v_res = DS_BOARD_V_RES,
            .hsync_pulse_width = 4,
            .hsync_back_porch = 8,
            .hsync_front_porch = 8,
            .vsync_pulse_width = 4,
            .vsync_back_porch = 8,
            .vsync_front_porch = 8,
            .flags.pclk_active_neg = 1,
        },
        .data_width = DS_LCD_DATA_WIDTH,
        .num_fbs = 2,
        .bounce_buffer_size_px = DS_LCD_BOUNCE_PX,
        .dma_burst_size = DS_LCD_DMA_BURST,
        .hsync_gpio_num = DS_PIN_HSYNC,
        .vsync_gpio_num = DS_PIN_VSYNC,
        .de_gpio_num = DS_PIN_DE,
        .pclk_gpio_num = DS_PIN_PCLK,
        .disp_gpio_num = GPIO_NUM_NC,
        .data_gpio_nums = {
            GPIO_NUM_14, GPIO_NUM_38, GPIO_NUM_18, GPIO_NUM_17,
            GPIO_NUM_10, GPIO_NUM_39, GPIO_NUM_0, GPIO_NUM_45,
            GPIO_NUM_48, GPIO_NUM_47, GPIO_NUM_21, GPIO_NUM_1,
            GPIO_NUM_2, GPIO_NUM_42, GPIO_NUM_41, GPIO_NUM_40,
        },
        .flags.fb_in_psram = 1,
    };
    ESP_RETURN_ON_ERROR(esp_lcd_new_rgb_panel(&cfg, panel), TAG, "rgb panel");
    ESP_RETURN_ON_ERROR(esp_lcd_panel_init(*panel), TAG, "rgb panel init");
    return ESP_OK;
}

static esp_err_t touch_init(esp_lcd_touch_handle_t *touch)
{
    esp_lcd_panel_io_handle_t io = NULL;
    esp_lcd_panel_io_i2c_config_t io_cfg = ESP_LCD_TOUCH_IO_I2C_GT911_CONFIG();
    io_cfg.scl_speed_hz = DS_I2C_HZ;
    ESP_RETURN_ON_ERROR(esp_lcd_new_panel_io_i2c(s_bus, &io_cfg, &io), TAG, "gt911 io");
    esp_lcd_touch_config_t cfg = {
        .x_max = DS_BOARD_H_RES,
        .y_max = DS_BOARD_V_RES,
        .rst_gpio_num = GPIO_NUM_NC,
        .int_gpio_num = GPIO_NUM_NC,
    };
    ESP_RETURN_ON_ERROR(esp_lcd_touch_new_i2c_gt911(io, &cfg, touch), TAG, "gt911");
    return ESP_OK;
}

esp_err_t ds_board_init(ds_board_t *out)
{
    out->panel = NULL;
    out->touch = NULL;
    ESP_RETURN_ON_ERROR(i2c_init(), TAG, "i2c");
    ESP_RETURN_ON_ERROR(expander_init(), TAG, "ch422g");
    ESP_RETURN_ON_ERROR(panel_init(&out->panel), TAG, "panel");
    if (touch_init(&out->touch) != ESP_OK) {
        ESP_LOGE(TAG, "touch unavailable");
        out->touch = NULL;
    }
    return ESP_OK;
}

esp_err_t ds_board_backlight_on(void)
{
    return ch422g_write(s_ch422g_out, DS_OUT_RUN_BACKLIGHT);
}
