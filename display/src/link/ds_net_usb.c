/*
 * ds_net.h over the USB link (ESP firmware only; on the host compiled into
 * test_link instead of the network fake). Addresses are ignored: there is only one
 * daemon at the other end of the cable, and no token is needed (access to the port is access
 * to the computer).
 */
#include "ds_net.h"
#include "link/ds_link.h"

bool ds_net_connect(const char *url, const ds_net_handlers_t *h)
{
    (void)url;
    return ds_link_connect(h);
}

bool ds_net_send(const char *text, size_t len)
{
    return ds_link_send_text(text, len);
}

void ds_net_close(void)
{
    ds_link_close();
}

bool ds_http_get(const char *url, ds_http_cb cb, void *user)
{
    (void)url;
    return ds_link_art_get(cb, user);
}

bool ds_net_needs_token(void)
{
    return false;
}

void ds_net_poll(void)
{
    ds_link_poll();
}
