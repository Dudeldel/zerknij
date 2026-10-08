/*
 * ds_net.h przez łącze USB (tylko firmware ESP; na hoście wkompilowany w
 * test_link zamiast atrapy sieci). Adresy są pomijane: daemon po drugiej
 * stronie kabla jest jeden, a token niepotrzebny (dostęp do portu to dostęp
 * do komputera).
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
