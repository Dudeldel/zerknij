/*
 * USB link port on ESP (ds_usb_port.h). Logs only from constants, never with link
 * bytes. The ESP console is on UART0, so nothing except link frames reaches
 * USB-Serial-JTAG.
 */
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include "driver/usb_serial_jtag.h"
#include "esp_app_desc.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_random.h"
#include "freertos/FreeRTOS.h"
#include "freertos/idf_additions.h"
#include "freertos/stream_buffer.h"
#include "freertos/task.h"

#include "ds_usb_port.h"
#include "link/ds_link.h"
#include "link/ds_link_port.h"

static const char *TAG = "ds_usb";

/* Driver buffers (internal DRAM, a driver requirement). */
#define DS_USB_DRIVER_BUF (16u * 1024u)
/* Between the receive task and the UI loop (PSRAM). Headroom for when the UI loop
 * is drawing or decoding cover art and not reading (USB FS delivers at most about 1 MB/s,
 * so about 0.5 s); ds_link_poll reads at most 256 KiB at a time. Bytes beyond that
 * are lost and close the link (rx_task). */
#define DS_USB_STREAM_BYTES (512u * 1024u)
/* Driver read at a time in the receive task. */
#define DS_USB_RX_CHUNK 1024u
/* Driver write at a time. usb_serial_jtag_write_bytes accepts everything or
 * nothing (ring buffer), so small pieces let the buffer fill
 * almost to the end, while one larger than the buffer would never fit. */
#define DS_USB_TX_CHUNK 512u
#define DS_USB_RX_TASK_STACK 3072u
#define DS_USB_RX_TASK_PRIO 5
#define DS_USB_RX_TASK_CORE 0
/* Firmware version in hello_device: ASCII 0x20–0x7E, 1–32 B (link contract). */
#define DS_USB_FW_MAX 32u

static StreamBufferHandle_t s_stream;
static uint8_t s_rx_buf[DS_USB_RX_CHUNK];
/* The receive task lost bytes (s_stream full); clears port_overflowed. */
static atomic_bool s_overflow;

static size_t port_write(const uint8_t *data, size_t len)
{
    size_t done = 0;
    while (done < len) {
        size_t n = len - done;
        if (n > DS_USB_TX_CHUNK) {
            n = DS_USB_TX_CHUNK;
        }
        int w = usb_serial_jtag_write_bytes(data + done, n, 0);
        if (w <= 0) {
            break;
        }
        done += (size_t)w;
    }
    return done;
}

static size_t port_read(uint8_t *buf, size_t cap)
{
    if (cap == 0u) {
        return 0;
    }
    return xStreamBufferReceive(s_stream, buf, cap, 0);
}

/*
 * The USB-Serial-JTAG interrupt in ESP-IDF always drains the FIFO and ignores the result
 * of the write to the driver ring: with a full buffer bytes are lost without
 * throttling the computer's transmission. Therefore this task never waits on
 * s_stream (the driver ring drains continuously), and bytes that did not
 * fit cannot be recovered: the s_overflow flag and ds_link_poll
 * close the link with code 1011 (ds_app connects again, new snapshot).
 * The flag is set before sending bytes from outside the gap, so ds_link,
 * checking it after the read, does not let them through to the decoder.
 */
static void rx_task(void *arg)
{
    (void)arg;
    for (;;) {
        int n = usb_serial_jtag_read_bytes(s_rx_buf, sizeof s_rx_buf, portMAX_DELAY);
        if (n <= 0) {
            continue;
        }
        size_t sent = xStreamBufferSend(s_stream, s_rx_buf, (size_t)n, 0);
        if (sent < (size_t)n) {
            atomic_store_explicit(&s_overflow, true, memory_order_release);
        }
    }
}

static bool port_overflowed(void)
{
    return atomic_exchange_explicit(&s_overflow, false, memory_order_acq_rel);
}

/* Application version (git describe or PROJECT_VER) as the link firmware version:
 * characters outside 0x20–0x7E replaced with '?', at most 32 B, empty becomes "unknown".
 * Otherwise ds_link_connect would refuse to connect. */
static void firmware_version(char out[DS_USB_FW_MAX + 1u])
{
    const char *v = esp_app_get_description()->version;
    size_t n = 0;
    while (n < DS_USB_FW_MAX && v[n] != '\0') {
        unsigned char c = (unsigned char)v[n];
        out[n] = (c >= 0x20u && c <= 0x7Eu) ? (char)c : '?';
        n++;
    }
    out[n] = '\0';
    if (n == 0u) {
        memcpy(out, "unknown", sizeof "unknown");
    }
}

bool ds_usb_port_start(void)
{
    usb_serial_jtag_driver_config_t cfg = {
        .tx_buffer_size = DS_USB_DRIVER_BUF,
        .rx_buffer_size = DS_USB_DRIVER_BUF,
    };
    if (usb_serial_jtag_driver_install(&cfg) != ESP_OK) {
        ESP_LOGE(TAG, "usb_serial_jtag_driver_install failed");
        return false;
    }
    s_stream = xStreamBufferCreateWithCaps(DS_USB_STREAM_BYTES, 1, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (s_stream == NULL) {
        ESP_LOGE(TAG, "stream buffer alloc failed");
        return false;
    }
    if (xTaskCreatePinnedToCore(rx_task, "ds_usb_rx", DS_USB_RX_TASK_STACK, NULL, DS_USB_RX_TASK_PRIO, NULL,
                                DS_USB_RX_TASK_CORE) != pdPASS) {
        ESP_LOGE(TAG, "rx task create failed");
        return false;
    }

    static const ds_link_port_t port = {
        .write = port_write,
        .read = port_read,
        .overflowed = port_overflowed,
    };
    char fw[DS_USB_FW_MAX + 1u];
    firmware_version(fw);
    ds_link_init(&port, fw, esp_random());
    ESP_LOGI(TAG, "port ready");
    return true;
}
