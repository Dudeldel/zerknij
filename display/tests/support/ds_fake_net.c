/* Network fake (ds_net.h) for host tests. */
#define _POSIX_C_SOURCE 200809L

#include "ds_fake_net.h"

#include <stdlib.h>
#include <string.h>

typedef struct {
    char *url;
    ds_http_cb cb;
    void *user;
} fake_http_t;

static struct {
    int connect_count;
    int close_count;
    char *last_url;
    bool connect_fails;
    bool connecting;
    bool open;
    ds_net_handlers_t h;
    char *sent[DS_FAKE_NET_MAX_SENT];
    int sent_count;
    fake_http_t http[DS_FAKE_NET_MAX_HTTP];
    int http_count;
    bool no_token; /* inverse of ds_net_needs_token: zero after reset gives true */
    int poll_count;
} s_fake;

void ds_fake_net_reset(void)
{
    /* Requests without a response end with a network error: the cb owner releases its state. */
    while (s_fake.http_count > 0) {
        ds_fake_net_http_respond(0, NULL, 0, "");
    }
    free(s_fake.last_url);
    for (int i = 0; i < s_fake.sent_count; i++) {
        free(s_fake.sent[i]);
    }
    for (int i = 0; i < s_fake.http_count; i++) {
        free(s_fake.http[i].url);
    }
    memset(&s_fake, 0, sizeof(s_fake));
}

bool ds_net_connect(const char *url, const ds_net_handlers_t *h)
{
    s_fake.connect_count++;
    free(s_fake.last_url);
    s_fake.last_url = strdup(url);
    s_fake.open = false;
    s_fake.connecting = false;
    if (s_fake.connect_fails) {
        return false;
    }
    s_fake.h = *h;
    s_fake.connecting = true;
    return true;
}

bool ds_net_send(const char *text, size_t len)
{
    if (!s_fake.open || s_fake.sent_count >= DS_FAKE_NET_MAX_SENT) {
        return false;
    }
    char *copy = malloc(len + 1);
    if (copy == NULL) {
        return false;
    }
    memcpy(copy, text, len);
    copy[len] = '\0';
    s_fake.sent[s_fake.sent_count++] = copy;
    return true;
}

void ds_net_close(void)
{
    s_fake.close_count++;
    s_fake.open = false;
    s_fake.connecting = false;
}

bool ds_http_get(const char *url, ds_http_cb cb, void *user)
{
    if (s_fake.http_count >= DS_FAKE_NET_MAX_HTTP) {
        return false;
    }
    fake_http_t *r = &s_fake.http[s_fake.http_count++];
    r->url = strdup(url);
    r->cb = cb;
    r->user = user;
    return true;
}

bool ds_net_needs_token(void)
{
    return !s_fake.no_token;
}

void ds_net_poll(void)
{
    s_fake.poll_count++;
}

void ds_fake_net_set_needs_token(bool needs)
{
    s_fake.no_token = !needs;
}

int ds_fake_net_poll_count(void)
{
    return s_fake.poll_count;
}

int ds_fake_net_connect_count(void)
{
    return s_fake.connect_count;
}

const char *ds_fake_net_last_url(void)
{
    return s_fake.last_url;
}

void ds_fake_net_set_connect_fails(bool fails)
{
    s_fake.connect_fails = fails;
}

bool ds_fake_net_is_open(void)
{
    return s_fake.open;
}

int ds_fake_net_close_count(void)
{
    return s_fake.close_count;
}

void ds_fake_net_open(void)
{
    if (!s_fake.connecting) {
        return;
    }
    s_fake.connecting = false;
    s_fake.open = true;
    if (s_fake.h.on_open != NULL) {
        s_fake.h.on_open(s_fake.h.user);
    }
}

void ds_fake_net_message(const char *text)
{
    if (s_fake.open && s_fake.h.on_message != NULL) {
        s_fake.h.on_message(s_fake.h.user, text, strlen(text));
    }
}

void ds_fake_net_closed(int code)
{
    if (!s_fake.open && !s_fake.connecting) {
        return;
    }
    s_fake.open = false;
    s_fake.connecting = false;
    if (s_fake.h.on_close != NULL) {
        s_fake.h.on_close(s_fake.h.user, code);
    }
}

void ds_fake_net_raw_open(void)
{
    if (s_fake.h.on_open != NULL) {
        s_fake.h.on_open(s_fake.h.user);
    }
}

void ds_fake_net_raw_message(const char *text)
{
    if (s_fake.h.on_message != NULL) {
        s_fake.h.on_message(s_fake.h.user, text, strlen(text));
    }
}

void ds_fake_net_raw_close(int code)
{
    if (s_fake.h.on_close != NULL) {
        s_fake.h.on_close(s_fake.h.user, code);
    }
}

void ds_fake_net_clear_sent(void)
{
    for (int i = 0; i < s_fake.sent_count; i++) {
        free(s_fake.sent[i]);
        s_fake.sent[i] = NULL;
    }
    s_fake.sent_count = 0;
}

int ds_fake_net_sent_count(void)
{
    return s_fake.sent_count;
}

const char *ds_fake_net_sent(int i)
{
    return (i >= 0 && i < s_fake.sent_count) ? s_fake.sent[i] : NULL;
}

int ds_fake_net_http_count(void)
{
    return s_fake.http_count;
}

const char *ds_fake_net_http_url(int i)
{
    return (i >= 0 && i < s_fake.http_count) ? s_fake.http[i].url : NULL;
}

void ds_fake_net_http_respond(int status, const uint8_t *data, size_t len,
                              const char *content_type)
{
    if (s_fake.http_count == 0) {
        return;
    }
    fake_http_t r = s_fake.http[0];
    memmove(&s_fake.http[0], &s_fake.http[1],
            (size_t)(s_fake.http_count - 1) * sizeof(s_fake.http[0]));
    s_fake.http_count--;
    r.cb(r.user, status, data, len, content_type != NULL ? content_type : "");
    free(r.url);
}
