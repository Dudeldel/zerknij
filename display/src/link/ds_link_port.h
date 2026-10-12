/*
 * Serial port of the USB link (ESP display plan, task E2). The firmware supplies the
 * board's native USB port (USB Serial/JTAG or CDC), tests an in-memory fake.
 * All functions are non-blocking.
 */
#ifndef DS_LINK_PORT_H
#define DS_LINK_PORT_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef struct {
    /* Accepts up to len B; the result is the number of bytes accepted, 0 when the buffer is full. */
    size_t (*write)(const uint8_t *data, size_t len);
    /* Reads up to cap B of what has already arrived; 0 when nothing is waiting. */
    size_t (*read)(uint8_t *buf, size_t cap);
    /*
     * Optional (NULL: the port does not lose bytes). true when since the previous
     * call the port lost received bytes (receive buffer full); the call
     * clears the flag. ds_link_poll then closes the link with code 1011.
     */
    bool (*overflowed)(void);
} ds_link_port_t;

#endif /* DS_LINK_PORT_H */
