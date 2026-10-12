/*
 * USB link port on ESP: native USB-Serial-JTAG (GPIO19/20, /dev/ttyACM*
 * on the computer side, 303a:1001) as ds_link_port_t.
 *
 * Receive: a FreeRTOS task reads the driver and passes bytes through a StreamBuffer
 * (512 KiB in PSRAM) to read(), which ds_link_poll calls in the UI loop. Bytes that
 * do not fit in it are lost (the driver does not throttle the computer); overflowed()
 * reports this and ds_link closes the link with code 1011. Write: write()
 * without waiting straight into the driver's transmit buffer. All link logic stays
 * in one task (note 13 of the plan).
 */
#ifndef DS_USB_PORT_H
#define DS_USB_PORT_H

#include <stdbool.h>

/*
 * Installs the driver (RX and TX buffers of 16 KiB each), creates the StreamBuffer and the
 * receive task, then ds_link_init(port, app version, esp_random()). Called by the
 * UI loop before ds_main_start. false on error: the link stays without a port
 * (the screen shows no connection).
 */
bool ds_usb_port_start(void);

#endif /* DS_USB_PORT_H */
