/*
 * Fake of the USB link port (ds_link_port_t) for host tests: in-memory buffers.
 * Bytes "from the daemon" are supplied by the test (raw or as frames), bytes written by the
 * link are remembered and decoded into frames by ds_link_frame.
 */
#ifndef DS_FAKE_PORT_H
#define DS_FAKE_PORT_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "link/ds_link_port.h"

typedef struct {
    uint8_t type;
    uint8_t *payload; /* malloc, at least 1 B */
    size_t len;
} ds_fake_frame_t;

/* Port for ds_link_init. */
const ds_link_port_t *ds_fake_port(void);
/* The same port without overflowed (NULL), like a port that does not drop bytes. */
const ds_link_port_t *ds_fake_port_no_overflow(void);
/* Dropped-bytes flag; overflowed returns it and clears it (reset clears it too). */
void ds_fake_port_set_overflow(bool overflow);
/* Receive gap at the current end of rx: reading bytes supplied later sets the
 * dropped-bytes flag first (a single read does not cross the gap). */
void ds_fake_port_mark_lost(void);

/* Frees the buffers, writes without a limit. */
void ds_fake_port_reset(void);

/* Maximum bytes accepted by a single write (0: the port accepts nothing). */
void ds_fake_port_set_write_cap(size_t cap);
/* Maximum bytes accepted in total, from this call on (SIZE_MAX: no limit). */
void ds_fake_port_set_write_budget(size_t budget);

/* Bytes for the link to read (at the end of the queue). */
void ds_fake_port_feed(const uint8_t *data, size_t len);
/* Frame encoded by ds_link_encode (with the trailing 0x00). */
void ds_fake_port_feed_frame(uint8_t type, const uint8_t *payload, size_t len);
/* Bytes not yet read by the link. */
size_t ds_fake_port_rx_left(void);
/* Number of read calls with a non-empty result. */
int ds_fake_port_read_calls(void);

/* All bytes written by the link since the last tx_clear. */
const uint8_t *ds_fake_port_tx(size_t *len);
void ds_fake_port_tx_clear(void);

/* Frames decoded from the written bytes (oldest first). */
int ds_fake_port_frame_count(void);
const ds_fake_frame_t *ds_fake_port_frame(int i);
/* Decoder errors on the written bytes (should be 0). */
int ds_fake_port_tx_errors(void);

#endif /* DS_FAKE_PORT_H */
