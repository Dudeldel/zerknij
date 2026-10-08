/*
 * Łącze USB po stronie ekranu (zadanie E2): powitanie, puls, tekst, okładka,
 * koniec i błędy według „Kontraktu łącza USB (wersja 1)”. Port z atrapy
 * ds_fake_port (bufory w pamięci), czas z ds_platform_host_set_ms; ramki
 * po stronie testu przez ds_link_frame. Na końcu ds_net_usb.c (ds_net_* przez
 * łącze), wkompilowany w ten test zamiast atrapy sieci.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ds_fake_port.h"
#include "ds_net.h"
#include "ds_platform.h"
#include "ds_samples.h"
#include "link/ds_link.h"
#include "link/ds_link_frame.h"
#include "unity.h"

#define FIRMWARE "ds-esp 0.1"
#define SEED 100u

/* --- zdarzenia połączenia ------------------------------------------------------ */

static int s_open_calls;
static int s_close_calls;
static int s_close_code;
static int s_msg_calls;
static uint8_t *s_msg;
static size_t s_msg_len;

/* Zachowanie on_message: 1 woła ds_link_close, 2 ds_link_connect. */
static int s_msg_action;

static const ds_net_handlers_t k_h;

static void on_open(void *user)
{
    (void)user;
    s_open_calls++;
}

static void on_message(void *user, const char *text, size_t len)
{
    (void)user;
    s_msg_calls++;
    free(s_msg);
    s_msg = malloc(len + 1u);
    TEST_ASSERT_NOT_NULL(s_msg);
    memcpy(s_msg, text, len);
    s_msg_len = len;
    if (s_msg_action == 1) {
        ds_link_close();
    } else if (s_msg_action == 2) {
        TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    }
}

/* Kolejność wywołań: 'c' on_close, 'a' okładka. */
static char s_order[16];
static size_t s_order_len;

static void order_push(char c)
{
    if (s_order_len + 1u < sizeof(s_order)) {
        s_order[s_order_len++] = c;
        s_order[s_order_len] = '\0';
    }
}

static void on_close(void *user, int code)
{
    (void)user;
    s_close_calls++;
    s_close_code = code;
    order_push('c');
}

static const ds_net_handlers_t k_h = {on_open, on_message, on_close, NULL};

/* --- okładki ------------------------------------------------------------------ */

typedef struct {
    int calls;
    int status;
    bool data_null;
    size_t len;
    uint8_t data[16];
    char type[32];
} art_rec_t;

static art_rec_t s_art[DS_LINK_ART_PENDING_MAX + 2];

static void on_art(void *user, int status, const uint8_t *data, size_t len,
                   const char *content_type)
{
    art_rec_t *r = user;
    r->calls++;
    order_push('a');
    r->status = status;
    r->data_null = data == NULL;
    r->len = len;
    if (data != NULL) {
        memcpy(r->data, data, len < sizeof(r->data) ? len : sizeof(r->data));
    }
    TEST_ASSERT_NOT_NULL(content_type);
    snprintf(r->type, sizeof(r->type), "%s", content_type);
}

/* --- pomocnicze --------------------------------------------------------------- */

void setUp(void)
{
    ds_platform_host_set_ms(0);
    ds_fake_port_reset();
    s_open_calls = 0;
    s_close_calls = 0;
    s_close_code = 0;
    s_msg_calls = 0;
    s_msg_action = 0;
    free(s_msg);
    s_msg = NULL;
    s_msg_len = 0;
    memset(s_art, 0, sizeof(s_art));
    memset(s_order, 0, sizeof(s_order));
    s_order_len = 0;
    ds_link_init(ds_fake_port(), FIRMWARE, SEED);
}

void tearDown(void)
{
    /* Oczekujące okładki dostają status 0 przed końcem testu (rekordy są statyczne). */
    ds_link_close();
    ds_link_poll();
    ds_fake_port_reset();
    free(s_msg);
    s_msg = NULL;
}

static void poll_at(uint32_t ms)
{
    ds_platform_host_set_ms(ms);
    ds_link_poll();
}

/* Numer próby z hello_device (sprawdza też układ). */
static uint32_t hello_attempt(const ds_fake_frame_t *f)
{
    TEST_ASSERT_NOT_NULL(f);
    TEST_ASSERT_EQUAL_HEX8(DS_LINK_HELLO_DEVICE, f->type);
    TEST_ASSERT_EQUAL_size_t(4u + 1u + 4u + strlen(FIRMWARE), f->len);
    TEST_ASSERT_EQUAL_MEMORY("DSKS", f->payload, 4);
    TEST_ASSERT_EQUAL_UINT8(1, f->payload[4]);
    TEST_ASSERT_EQUAL_MEMORY(FIRMWARE, f->payload + 9, strlen(FIRMWARE));
    uint32_t attempt = 0;
    TEST_ASSERT_TRUE(ds_link_get_u32(f->payload + 5, 4, &attempt));
    return attempt;
}

static uint32_t last_hello_attempt(void)
{
    int n = ds_fake_port_frame_count();
    for (int i = n - 1; i >= 0; i--) {
        const ds_fake_frame_t *f = ds_fake_port_frame(i);
        if (f->type == DS_LINK_HELLO_DEVICE) {
            return hello_attempt(f);
        }
    }
    TEST_FAIL_MESSAGE("brak hello_device");
    return 0;
}

static int count_type(uint8_t type)
{
    int c = 0;
    for (int i = 0; i < ds_fake_port_frame_count(); i++) {
        if (ds_fake_port_frame(i)->type == type) {
            c++;
        }
    }
    return c;
}

/* Ostatnia ramka danego typu albo NULL. */
static const ds_fake_frame_t *last_of(uint8_t type)
{
    for (int i = ds_fake_port_frame_count() - 1; i >= 0; i--) {
        if (ds_fake_port_frame(i)->type == type) {
            return ds_fake_port_frame(i);
        }
    }
    return NULL;
}

static void feed_reply(uint8_t status, uint32_t attempt)
{
    uint8_t p[5];
    p[0] = status;
    ds_link_put_u32(p + 1, attempt);
    ds_fake_port_feed_frame(DS_LINK_HELLO_REPLY, p, sizeof(p));
}

static void feed_u32(uint8_t type, uint32_t v)
{
    uint8_t p[4];
    ds_link_put_u32(p, v);
    ds_fake_port_feed_frame(type, p, sizeof(p));
}

static void feed_end(uint16_t code)
{
    uint8_t p[2] = {(uint8_t)(code & 0xffu), (uint8_t)(code >> 8)};
    ds_fake_port_feed_frame(DS_LINK_END, p, sizeof(p));
}

static void feed_art_reply(uint32_t seq, uint16_t status, const char *type, const uint8_t *data,
                           size_t len)
{
    size_t tl = strlen(type);
    uint8_t *p = malloc(7u + tl + len + 1u);
    TEST_ASSERT_NOT_NULL(p);
    ds_link_put_u32(p, seq);
    p[4] = (uint8_t)(status & 0xffu);
    p[5] = (uint8_t)(status >> 8);
    p[6] = (uint8_t)tl;
    memcpy(p + 7, type, tl);
    if (len > 0u) {
        memcpy(p + 7 + tl, data, len);
    }
    ds_fake_port_feed_frame(DS_LINK_ART_REPLY, p, 7u + tl + len);
    free(p);
}

/* Zepsuty odcinek: blok COBS sięga poza koniec (błąd cobs). */
static void feed_garbage(void)
{
    static const uint8_t bad[] = {0x05, 0x01, 0x00};
    ds_fake_port_feed(bad, sizeof(bad));
}

/* Łączy i otwiera w chwili ms; po powrocie tx wyczyszczone. */
static void open_link_at(uint32_t ms)
{
    ds_platform_host_set_ms(ms);
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    feed_reply(DS_LINK_HELLO_OK, last_hello_attempt());
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_open_calls);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    ds_fake_port_tx_clear();
}

/* Numer prośby z art_request. */
static uint32_t art_seq(const ds_fake_frame_t *f)
{
    TEST_ASSERT_NOT_NULL(f);
    TEST_ASSERT_EQUAL_HEX8(DS_LINK_ART_REQUEST, f->type);
    uint32_t seq = 0;
    TEST_ASSERT_TRUE(ds_link_get_u32(f->payload, f->len, &seq));
    return seq;
}

/* --- powitanie ---------------------------------------------------------------- */

static void test_connect_sends_zero_and_hello(void)
{
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    size_t len = 0;
    const uint8_t *tx = ds_fake_port_tx(&len);
    TEST_ASSERT_TRUE(len > 1u);
    TEST_ASSERT_EQUAL_HEX8(0x00, tx[0]);
    TEST_ASSERT_NOT_EQUAL(0x00, tx[1]);
    TEST_ASSERT_EQUAL_INT(1, ds_fake_port_frame_count());
    TEST_ASSERT_EQUAL_INT(0, ds_fake_port_tx_errors());
    TEST_ASSERT_EQUAL_UINT32(SEED + 1u, hello_attempt(ds_fake_port_frame(0)));
    TEST_ASSERT_EQUAL_INT(0, s_open_calls);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
}

static void test_hello_repeats_every_second(void)
{
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    size_t one = 0;
    uint8_t first[64];
    const uint8_t *tx = ds_fake_port_tx(&one);
    TEST_ASSERT_TRUE(one <= sizeof(first));
    memcpy(first, tx, one);

    poll_at(999);
    TEST_ASSERT_EQUAL_INT(1, ds_fake_port_frame_count());
    poll_at(1000);
    TEST_ASSERT_EQUAL_INT(2, ds_fake_port_frame_count());
    poll_at(1999);
    TEST_ASSERT_EQUAL_INT(2, ds_fake_port_frame_count());
    poll_at(2000);
    TEST_ASSERT_EQUAL_INT(3, ds_fake_port_frame_count());
    /* Każde powitanie to 0x00 i ta sama ramka (ten sam numer próby). */
    size_t len = 0;
    tx = ds_fake_port_tx(&len);
    TEST_ASSERT_EQUAL_size_t(3u * one, len);
    for (int i = 0; i < 3; i++) {
        TEST_ASSERT_EQUAL_MEMORY(first, tx + (size_t)i * one, one);
    }
    /* Bez limitu czasu: po minucie nadal łączy. */
    poll_at(60000);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    TEST_ASSERT_EQUAL_INT(4, ds_fake_port_frame_count());
}

static void test_reply_ok_opens(void)
{
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    TEST_ASSERT_FALSE(ds_link_send_text("{}", 2));
    feed_reply(DS_LINK_HELLO_OK, last_hello_attempt());
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_open_calls);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    TEST_ASSERT_TRUE(ds_link_send_text("{}", 2));
    /* Po otwarciu bez powitań. */
    ds_fake_port_tx_clear();
    poll_at(1000);
    poll_at(2000);
    TEST_ASSERT_EQUAL_INT(0, count_type(DS_LINK_HELLO_DEVICE));
    /* Zdublowana odpowiedź nic nie zmienia. */
    feed_reply(DS_LINK_HELLO_OK, SEED + 1u);
    poll_at(2100);
    TEST_ASSERT_EQUAL_INT(1, s_open_calls);
}

static void test_reply_other_attempt_ignored(void)
{
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    uint32_t a = last_hello_attempt();
    feed_reply(DS_LINK_HELLO_OK, a + 7u);
    feed_reply(DS_LINK_HELLO_BUSY, a - 1u);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(0, s_open_calls);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    poll_at(1000);
    TEST_ASSERT_EQUAL_INT(2, count_type(DS_LINK_HELLO_DEVICE));
}

static void test_reply_busy_closes_4002(void)
{
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    feed_reply(DS_LINK_HELLO_BUSY, last_hello_attempt());
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(0, s_open_calls);
    TEST_ASSERT_EQUAL_INT(1, s_close_calls);
    TEST_ASSERT_EQUAL_INT(DS_LINK_CLOSE_BUSY, s_close_code);
    /* Po zamknięciu bez powitań. */
    poll_at(1000);
    poll_at(5000);
    TEST_ASSERT_EQUAL_INT(1, count_type(DS_LINK_HELLO_DEVICE));
    TEST_ASSERT_EQUAL_INT(1, s_close_calls);
}

static void test_reply_version_closes_4003(void)
{
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    feed_reply(DS_LINK_HELLO_VERSION, last_hello_attempt());
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(0, s_open_calls);
    TEST_ASSERT_EQUAL_INT(1, s_close_calls);
    TEST_ASSERT_EQUAL_INT(DS_LINK_CLOSE_VERSION, s_close_code);
}

static void test_reply_unknown_status_ignored(void)
{
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    feed_reply(9, last_hello_attempt());
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(0, s_open_calls);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
}

static void test_next_connect_uses_new_attempt(void)
{
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    uint32_t a1 = last_hello_attempt();
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    uint32_t a2 = last_hello_attempt();
    TEST_ASSERT_NOT_EQUAL(a1, a2);
    /* Odpowiedź na starą próbę jest pomijana. */
    feed_reply(DS_LINK_HELLO_OK, a1);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(0, s_open_calls);
    feed_reply(DS_LINK_HELLO_OK, a2);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_open_calls);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);

    /* Także po zamknięciu otwartego połączenia. */
    ds_link_close();
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    TEST_ASSERT_NOT_EQUAL(a2, last_hello_attempt());
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
}

static void test_hello_skipped_when_port_full(void)
{
    ds_fake_port_set_write_cap(0);
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    for (uint32_t t = 1000; t <= 30000; t += 1000) {
        poll_at(t);
    }
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    size_t len = 0;
    (void)ds_fake_port_tx(&len);
    TEST_ASSERT_EQUAL_size_t(0, len);
    /* Port znowu przyjmuje: jedno powitanie, nie nagromadzone. */
    ds_fake_port_set_write_cap(SIZE_MAX);
    poll_at(30500);
    TEST_ASSERT_EQUAL_INT(1, ds_fake_port_frame_count());
    TEST_ASSERT_EQUAL_INT(0, ds_fake_port_tx_errors());
    poll_at(31000);
    TEST_ASSERT_EQUAL_INT(2, ds_fake_port_frame_count());
}

static void test_partial_writes_keep_frames_whole(void)
{
    ds_fake_port_set_write_cap(3);
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    for (int i = 0; i < 40; i++) {
        ds_link_poll();
    }
    TEST_ASSERT_EQUAL_INT(1, ds_fake_port_frame_count());
    TEST_ASSERT_EQUAL_INT(0, ds_fake_port_tx_errors());
    TEST_ASSERT_EQUAL_UINT32(SEED + 1u, last_hello_attempt());
}

static void test_connect_with_bad_firmware(void)
{
    ds_link_init(ds_fake_port(), "", SEED);
    TEST_ASSERT_FALSE(ds_link_connect(&k_h));
    ds_link_init(ds_fake_port(), "zażółć", SEED);
    TEST_ASSERT_FALSE(ds_link_connect(&k_h));
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    size_t len = 0;
    (void)ds_fake_port_tx(&len);
    TEST_ASSERT_EQUAL_size_t(0, len);
}

/* --- puls ---------------------------------------------------------------------- */

static void test_ping_gets_pong_in_same_poll(void)
{
    open_link_at(0);
    feed_u32(DS_LINK_PING, 7);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, ds_fake_port_frame_count());
    const ds_fake_frame_t *f = ds_fake_port_frame(0);
    TEST_ASSERT_EQUAL_HEX8(DS_LINK_PONG, f->type);
    uint32_t n = 0;
    TEST_ASSERT_TRUE(ds_link_get_u32(f->payload, f->len, &n));
    TEST_ASSERT_EQUAL_UINT32(7, n);
}

static void test_ping_before_open_ignored(void)
{
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    ds_fake_port_tx_clear();
    feed_u32(DS_LINK_PING, 7);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(0, count_type(DS_LINK_PONG));
}

static void test_idle_timeout_1006(void)
{
    open_link_at(1000);
    poll_at(5999);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    poll_at(6000);
    TEST_ASSERT_EQUAL_INT(1, s_close_calls);
    TEST_ASSERT_EQUAL_INT(DS_LINK_CLOSE_IDLE, s_close_code);
    TEST_ASSERT_FALSE(ds_link_send_text("{}", 2));
    poll_at(20000);
    TEST_ASSERT_EQUAL_INT(1, s_close_calls);
}

static void test_bytes_of_big_frame_renew_idle(void)
{
    open_link_at(0);
    /* Część dużej ramki (bez 0x00) w 4000 ms odnawia czas. */
    size_t text_len = 100000u;
    uint8_t *text = malloc(text_len);
    TEST_ASSERT_NOT_NULL(text);
    memset(text, 'x', text_len);
    size_t cap = ds_link_encoded_max(text_len);
    uint8_t *enc = malloc(cap);
    TEST_ASSERT_NOT_NULL(enc);
    size_t n = ds_link_encode(DS_LINK_TEXT, text, text_len, enc, cap);
    TEST_ASSERT_TRUE(n > 0u);
    ds_fake_port_feed(enc, n / 2u);
    poll_at(4000);
    poll_at(8999);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    /* Reszta ramki w 8999 ms: tekst w całości. */
    ds_fake_port_feed(enc + n / 2u, n - n / 2u);
    poll_at(8999);
    TEST_ASSERT_EQUAL_INT(1, s_msg_calls);
    TEST_ASSERT_EQUAL_size_t(text_len, s_msg_len);
    poll_at(13998);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    poll_at(13999);
    TEST_ASSERT_EQUAL_INT(1, s_close_calls);
    TEST_ASSERT_EQUAL_INT(DS_LINK_CLOSE_IDLE, s_close_code);
    free(enc);
    free(text);
}

static void test_connecting_has_no_idle_limit(void)
{
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    poll_at(5000);
    poll_at(20000);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
}

/* --- tekst --------------------------------------------------------------------- */

static void test_text_reaches_on_message_whole(void)
{
    open_link_at(0);
    char *json = ds_samples_load("snapshot_active.json");
    TEST_ASSERT_NOT_NULL(json);
    size_t len = strlen(json);
    ds_fake_port_feed_frame(DS_LINK_TEXT, (const uint8_t *)json, len);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_msg_calls);
    TEST_ASSERT_EQUAL_size_t(len, s_msg_len);
    TEST_ASSERT_EQUAL_MEMORY(json, s_msg, len);
    free(json);
}

static void test_text_before_open_ignored(void)
{
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    ds_fake_port_feed_frame(DS_LINK_TEXT, (const uint8_t *)"{}", 2);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(0, s_msg_calls);
}

static void test_send_text_frame(void)
{
    TEST_ASSERT_FALSE(ds_link_send_text("{}", 2)); /* bez połączenia */
    open_link_at(0);
    static const char msg[] = "{\"type\":\"action\"}";
    TEST_ASSERT_TRUE(ds_link_send_text(msg, sizeof(msg) - 1u));
    ds_link_poll();
    const ds_fake_frame_t *f = last_of(DS_LINK_TEXT);
    TEST_ASSERT_NOT_NULL(f);
    TEST_ASSERT_EQUAL_size_t(sizeof(msg) - 1u, f->len);
    TEST_ASSERT_EQUAL_MEMORY(msg, f->payload, f->len);
}

/* --- okładka ------------------------------------------------------------------- */

static void test_art_request_with_rising_numbers(void)
{
    TEST_ASSERT_FALSE(ds_link_art_get(on_art, &s_art[0])); /* bez połączenia */
    open_link_at(0);
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[0]));
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[1]));
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(2, count_type(DS_LINK_ART_REQUEST));
    uint32_t s1 = art_seq(ds_fake_port_frame(0));
    uint32_t s2 = art_seq(ds_fake_port_frame(1));
    TEST_ASSERT_TRUE(s2 > s1);
    TEST_ASSERT_EQUAL_INT(0, s_art[0].calls);
}

static void test_art_reply_200_gives_data(void)
{
    open_link_at(0);
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[0]));
    ds_link_poll();
    uint32_t seq = art_seq(last_of(DS_LINK_ART_REQUEST));
    static const uint8_t jpeg[4] = {0xff, 0xd8, 0xff, 0xe0};
    feed_art_reply(seq, 200, "image/jpeg", jpeg, sizeof(jpeg));
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_art[0].calls);
    TEST_ASSERT_EQUAL_INT(200, s_art[0].status);
    TEST_ASSERT_EQUAL_size_t(4, s_art[0].len);
    TEST_ASSERT_EQUAL_MEMORY(jpeg, s_art[0].data, 4);
    TEST_ASSERT_EQUAL_STRING("image/jpeg", s_art[0].type);
    /* Drugi raz ta sama odpowiedź: prośba już zamknięta. */
    feed_art_reply(seq, 200, "image/jpeg", jpeg, sizeof(jpeg));
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_art[0].calls);
}

static void test_art_reply_404_without_data(void)
{
    open_link_at(0);
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[0]));
    ds_link_poll();
    feed_art_reply(art_seq(last_of(DS_LINK_ART_REQUEST)), 404, "", NULL, 0);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_art[0].calls);
    TEST_ASSERT_EQUAL_INT(404, s_art[0].status);
    TEST_ASSERT_TRUE(s_art[0].data_null);
    TEST_ASSERT_EQUAL_size_t(0, s_art[0].len);
    TEST_ASSERT_EQUAL_STRING("", s_art[0].type);
}

static void test_art_reply_unknown_number_ignored(void)
{
    open_link_at(0);
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[0]));
    ds_link_poll();
    uint32_t seq = art_seq(last_of(DS_LINK_ART_REQUEST));
    static const uint8_t jpeg[4] = {0xff, 0xd8, 0xff, 0xe0};
    feed_art_reply(seq + 1u, 200, "image/jpeg", jpeg, sizeof(jpeg));
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(0, s_art[0].calls);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    feed_art_reply(seq, 502, "", NULL, 0);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_art[0].calls);
    TEST_ASSERT_EQUAL_INT(502, s_art[0].status);
}

static void test_fifth_pending_art_refused(void)
{
    open_link_at(0);
    for (unsigned i = 0; i < DS_LINK_ART_PENDING_MAX; i++) {
        TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[i]));
    }
    TEST_ASSERT_FALSE(ds_link_art_get(on_art, &s_art[DS_LINK_ART_PENDING_MAX]));
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT((int)DS_LINK_ART_PENDING_MAX, count_type(DS_LINK_ART_REQUEST));
    /* Odpowiedź zwalnia miejsce. */
    feed_art_reply(art_seq(ds_fake_port_frame(0)), 404, "", NULL, 0);
    ds_link_poll();
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[DS_LINK_ART_PENDING_MAX]));
    TEST_ASSERT_EQUAL_INT(0, s_art[DS_LINK_ART_PENDING_MAX].calls);
}

static void test_close_gives_art_status_0_next_poll(void)
{
    open_link_at(0);
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[0]));
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[1]));
    ds_link_close();
    TEST_ASSERT_EQUAL_INT(0, s_art[0].calls);
    ds_link_poll();
    for (int i = 0; i < 2; i++) {
        TEST_ASSERT_EQUAL_INT(1, s_art[i].calls);
        TEST_ASSERT_EQUAL_INT(0, s_art[i].status);
        TEST_ASSERT_TRUE(s_art[i].data_null);
        TEST_ASSERT_EQUAL_size_t(0, s_art[i].len);
        TEST_ASSERT_EQUAL_STRING("", s_art[i].type);
    }
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_art[0].calls);
}

static void test_end_gives_art_status_0_next_poll(void)
{
    open_link_at(0);
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[0]));
    ds_link_poll();
    uint32_t seq = art_seq(last_of(DS_LINK_ART_REQUEST));
    feed_end(4001);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_close_calls);
    TEST_ASSERT_EQUAL_INT(0, s_art[0].calls);
    /* Spóźniona odpowiedź z zamkniętego połączenia nic nie zmienia. */
    static const uint8_t jpeg[4] = {0xff, 0xd8, 0xff, 0xe0};
    feed_art_reply(seq, 200, "image/jpeg", jpeg, sizeof(jpeg));
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_art[0].calls);
    TEST_ASSERT_EQUAL_INT(0, s_art[0].status);
}

/* Zepsuta ramka mogła być odpowiedzią na najstarszą prośbę (daemon odpowiada po
 * kolei, na ESP brak pamięci dekodera to too_long): ta prośba dostaje 0. */
static void test_bad_frame_fails_oldest_art(void)
{
    open_link_at(0);
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[0]));
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[1]));
    ds_link_poll();
    uint32_t s1 = art_seq(ds_fake_port_frame(0));
    uint32_t s2 = art_seq(ds_fake_port_frame(1));
    feed_garbage();
    ds_link_poll();
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_art[0].calls);
    TEST_ASSERT_EQUAL_INT(0, s_art[0].status);
    TEST_ASSERT_EQUAL_INT(0, s_art[1].calls);
    static const uint8_t jpeg[4] = {0xff, 0xd8, 0xff, 0xe0};
    feed_art_reply(s1, 200, "image/jpeg", jpeg, sizeof(jpeg));
    feed_art_reply(s2, 200, "image/png", jpeg, sizeof(jpeg));
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_art[0].calls);
    TEST_ASSERT_EQUAL_INT(1, s_art[1].calls);
    TEST_ASSERT_EQUAL_INT(200, s_art[1].status);
    TEST_ASSERT_EQUAL_STRING("image/png", s_art[1].type);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
}

/* Odcinek dłuższy niż limit ESP (too_long): ta sama ścieżka co brak pamięci. */
static void test_too_long_segment_fails_oldest_art(void)
{
    open_link_at(0);
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[0]));
    ds_link_poll();
    size_t n = DS_LINK_DEVICE_MAX_PAYLOAD + 64u * 1024u;
    uint8_t *junk = malloc(n);
    TEST_ASSERT_NOT_NULL(junk);
    memset(junk, 0x01, n);
    junk[n - 1u] = 0x00;
    ds_fake_port_feed(junk, n);
    free(junk);
    /* Odczyt po 256 KiB, w kolejnych chwilach (bajty odnawiają czas). */
    for (uint32_t t = 0; ds_fake_port_rx_left() > 0u; t += 100u) {
        poll_at(t);
    }
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_art[0].calls);
    TEST_ASSERT_EQUAL_INT(0, s_art[0].status);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
}

static void test_art_reply_bad_layout_ignored_not_counted(void)
{
    open_link_at(0);
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[0]));
    ds_link_poll();
    uint32_t seq = art_seq(last_of(DS_LINK_ART_REQUEST));
    /* 404 z danymi: zły układ, pomijany i nieliczony. */
    static const uint8_t jpeg[4] = {0xff, 0xd8, 0xff, 0xe0};
    for (int i = 0; i < 6; i++) {
        feed_art_reply(seq, 404, "", jpeg, sizeof(jpeg));
    }
    ds_link_poll();
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(0, s_art[0].calls);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
}

/* --- koniec i błędy ------------------------------------------------------------ */

static void test_end_gives_on_close_with_code(void)
{
    open_link_at(0);
    feed_end(4001);
    feed_u32(DS_LINK_PING, 3);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_close_calls);
    TEST_ASSERT_EQUAL_INT(4001, s_close_code);
    /* Ping po end należy do zamkniętego połączenia. */
    TEST_ASSERT_EQUAL_INT(0, count_type(DS_LINK_PONG));
    TEST_ASSERT_FALSE(ds_link_send_text("{}", 2));
}

static void test_end_codes_pass_through(void)
{
    open_link_at(0);
    feed_end(1011);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1011, s_close_code);
}

static void test_five_bad_frames_in_10s_close_1002(void)
{
    open_link_at(0);
    for (int i = 0; i < 4; i++) {
        feed_garbage();
    }
    poll_at(100);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    feed_garbage();
    poll_at(9999);
    TEST_ASSERT_EQUAL_INT(1, s_close_calls);
    TEST_ASSERT_EQUAL_INT(DS_LINK_CLOSE_PROTOCOL, s_close_code);
}

static void test_bad_frames_outside_window_do_not_close(void)
{
    open_link_at(0);
    for (int i = 0; i < 4; i++) {
        feed_garbage();
    }
    poll_at(0);
    feed_u32(DS_LINK_PING, 1);
    poll_at(5000);
    feed_u32(DS_LINK_PING, 2);
    poll_at(9000);
    feed_garbage();
    poll_at(10000);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    /* W oknie 10 s są teraz cztery (jedna z 0 ms wypadła): piąta zamyka. */
    feed_garbage();
    feed_garbage();
    feed_garbage();
    poll_at(10001);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    feed_garbage();
    poll_at(10002);
    TEST_ASSERT_EQUAL_INT(1, s_close_calls);
    TEST_ASSERT_EQUAL_INT(DS_LINK_CLOSE_PROTOCOL, s_close_code);
}

static void test_bad_frames_before_open_not_counted(void)
{
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    for (int i = 0; i < 10; i++) {
        feed_garbage();
    }
    ds_link_poll();
    feed_reply(DS_LINK_HELLO_OK, last_hello_attempt());
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_open_calls);
    for (int i = 0; i < 4; i++) {
        feed_garbage();
    }
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
}

static void test_unknown_type_and_bad_layout_not_counted(void)
{
    open_link_at(0);
    static const uint8_t three[3] = {1, 2, 3};
    for (int i = 0; i < 6; i++) {
        ds_fake_port_feed_frame(0x77, three, sizeof(three));
        ds_fake_port_feed_frame(DS_LINK_PING, three, sizeof(three));
        ds_fake_port_feed_frame(DS_LINK_END, three, sizeof(three));
        ds_fake_port_feed_frame(DS_LINK_HELLO_REPLY, three, sizeof(three));
    }
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    TEST_ASSERT_EQUAL_INT(0, count_type(DS_LINK_PONG));
}

static void test_queue_overflow_closes_1011(void)
{
    open_link_at(0);
    ds_fake_port_set_write_cap(0);
    size_t len = 8000u;
    char *text = malloc(len);
    TEST_ASSERT_NOT_NULL(text);
    memset(text, 'a', len);
    int accepted = 0;
    bool refused = false;
    for (int i = 0; i < 20 && !refused; i++) {
        if (ds_link_send_text(text, len)) {
            accepted++;
        } else {
            refused = true;
        }
    }
    free(text);
    TEST_ASSERT_TRUE(refused);
    TEST_ASSERT_EQUAL_INT(8, accepted); /* 8 × ok. 8 KB mieści się w 64 KiB */
    /* on_close tylko z ds_link_poll. */
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_close_calls);
    TEST_ASSERT_EQUAL_INT(DS_LINK_CLOSE_OVERFLOW, s_close_code);
    TEST_ASSERT_FALSE(ds_link_send_text("{}", 2));
}

static void test_pong_overflow_closes_1011(void)
{
    open_link_at(0);
    ds_fake_port_set_write_cap(0);
    /* Pongi bez odbioru: kolejka 64 KiB pęka po kilku tysiącach. */
    for (int i = 0; i < 8000; i++) {
        feed_u32(DS_LINK_PING, (uint32_t)i);
    }
    for (int i = 0; i < 4 && s_close_calls == 0; i++) {
        ds_link_poll();
    }
    TEST_ASSERT_EQUAL_INT(1, s_close_calls);
    TEST_ASSERT_EQUAL_INT(DS_LINK_CLOSE_OVERFLOW, s_close_code);
}

static void test_poll_reads_at_most_256k(void)
{
    open_link_at(0);
    size_t n = 300u * 1024u;
    uint8_t *junk = malloc(n);
    TEST_ASSERT_NOT_NULL(junk);
    memset(junk, 0x01, n);
    ds_fake_port_feed(junk, n);
    free(junk);
    ds_link_poll();
    TEST_ASSERT_EQUAL_size_t(n - DS_LINK_POLL_READ_MAX, ds_fake_port_rx_left());
    ds_link_poll();
    TEST_ASSERT_EQUAL_size_t(0, ds_fake_port_rx_left());
}

static void test_close_without_on_close(void)
{
    open_link_at(0);
    ds_link_close();
    feed_u32(DS_LINK_PING, 1);
    ds_fake_port_feed_frame(DS_LINK_TEXT, (const uint8_t *)"{}", 2);
    poll_at(100);
    poll_at(20000);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    TEST_ASSERT_EQUAL_INT(0, s_msg_calls);
    TEST_ASSERT_EQUAL_INT(0, count_type(DS_LINK_PONG));
    TEST_ASSERT_FALSE(ds_link_send_text("{}", 2));
}

static void test_close_inside_message_skips_rest(void)
{
    open_link_at(0);
    s_msg_action = 1;
    ds_fake_port_feed_frame(DS_LINK_TEXT, (const uint8_t *)"{\"a\":1}", 7);
    ds_fake_port_feed_frame(DS_LINK_TEXT, (const uint8_t *)"{\"b\":2}", 7);
    feed_end(4001);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_msg_calls);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_msg_calls);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
}

/* Tekst większy niż bufor odczytu (kilka kawałków w jednym poll). */
static void feed_big_text(size_t len)
{
    uint8_t *text = malloc(len);
    TEST_ASSERT_NOT_NULL(text);
    memset(text, 'y', len);
    ds_fake_port_feed_frame(DS_LINK_TEXT, text, len);
    free(text);
}

static void test_connect_inside_message_starts_fresh(void)
{
    open_link_at(0);
    s_msg_action = 2;
    ds_fake_port_feed_frame(DS_LINK_TEXT, (const uint8_t *)"{\"a\":1}", 7);
    /* Odpowiedź na nową próbę w bajtach odczytanych przed powitaniem (ten sam
     * kawałek i kolejne kawałki tego poll) należy do starego połączenia. */
    feed_reply(DS_LINK_HELLO_OK, SEED + 2u);
    ds_fake_port_feed_frame(DS_LINK_TEXT, (const uint8_t *)"{\"b\":2}", 7);
    feed_big_text(10000);
    feed_reply(DS_LINK_HELLO_OK, SEED + 2u);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_open_calls);
    TEST_ASSERT_EQUAL_INT(1, s_msg_calls);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    uint32_t a = last_hello_attempt();
    TEST_ASSERT_EQUAL_UINT32(SEED + 2u, a);
    s_msg_action = 0;
    feed_reply(DS_LINK_HELLO_OK, a);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(2, s_open_calls);
}

/* Zamknięcie z wnętrza on_message przy ramce większej niż 64 KiB (dekoder zwalnia
 * wtedy bufor przy resecie): reset odłożony do powrotu z dekodera, bez błędów pamięci. */
static void test_close_inside_big_message(void)
{
    open_link_at(0);
    s_msg_action = 1;
    feed_big_text(100000);
    feed_big_text(100000);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_msg_calls);
    TEST_ASSERT_EQUAL_size_t(100000, s_msg_len);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    /* Nowe połączenie działa od czystego dekodera. */
    s_msg_action = 0;
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    feed_reply(DS_LINK_HELLO_OK, last_hello_attempt());
    feed_big_text(100000);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(2, s_open_calls);
    TEST_ASSERT_EQUAL_INT(2, s_msg_calls);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
}

/* --- ds_net przez łącze (ds_net_usb.c) ------------------------------------------ */

static void test_net_usb_wraps_link(void)
{
    TEST_ASSERT_FALSE(ds_net_needs_token());
    TEST_ASSERT_TRUE(ds_net_connect("usb", &k_h));
    feed_reply(DS_LINK_HELLO_OK, last_hello_attempt());
    ds_net_poll();
    TEST_ASSERT_EQUAL_INT(1, s_open_calls);
    ds_fake_port_tx_clear();
    TEST_ASSERT_TRUE(ds_net_send("{}", 2));
    TEST_ASSERT_TRUE(ds_http_get("usb", on_art, &s_art[0]));
    ds_net_poll();
    TEST_ASSERT_EQUAL_INT(1, count_type(DS_LINK_TEXT));
    TEST_ASSERT_EQUAL_INT(1, count_type(DS_LINK_ART_REQUEST));
    ds_net_close();
    ds_net_poll();
    TEST_ASSERT_EQUAL_INT(1, s_art[0].calls);
    TEST_ASSERT_EQUAL_INT(0, s_art[0].status);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
}

/* --- przegląd E2: limit czasu okładki, kolejność, zawinięcie czasu ---------------- */

/* Pingi co 4 s utrzymują połączenie do chwili to (włącznie). */
static void keep_alive_until(uint32_t from, uint32_t to)
{
    for (uint32_t t = from; (int32_t)(to - t) > 0; t += 4000u) {
        feed_u32(DS_LINK_PING, t);
        poll_at(t);
    }
    feed_u32(DS_LINK_PING, to);
}

static void test_art_timeout_60s(void)
{
    open_link_at(0);
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[0]));
    ds_link_poll();
    uint32_t seq = art_seq(last_of(DS_LINK_ART_REQUEST));
    keep_alive_until(0, DS_LINK_ART_TIMEOUT_MS - 1u);
    poll_at(DS_LINK_ART_TIMEOUT_MS - 1u);
    TEST_ASSERT_EQUAL_INT(0, s_art[0].calls);
    feed_u32(DS_LINK_PING, 1);
    poll_at(DS_LINK_ART_TIMEOUT_MS);
    TEST_ASSERT_EQUAL_INT(1, s_art[0].calls);
    TEST_ASSERT_EQUAL_INT(0, s_art[0].status);
    TEST_ASSERT_TRUE(s_art[0].data_null);
    TEST_ASSERT_EQUAL_STRING("", s_art[0].type);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    /* Spóźniona odpowiedź pomijana. */
    static const uint8_t jpeg[4] = {0xff, 0xd8, 0xff, 0xe0};
    feed_art_reply(seq, 200, "image/jpeg", jpeg, sizeof(jpeg));
    poll_at(DS_LINK_ART_TIMEOUT_MS + 10u);
    TEST_ASSERT_EQUAL_INT(1, s_art[0].calls);
}

/* Cztery prośby bez odpowiedzi (np. zgubione w drodze do daemona) nie blokują
 * okładek do końca sesji: po limicie miejsca są wolne. */
static void test_art_slots_reusable_after_timeout(void)
{
    open_link_at(0);
    for (unsigned i = 0; i < DS_LINK_ART_PENDING_MAX; i++) {
        TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[i]));
    }
    TEST_ASSERT_FALSE(ds_link_art_get(on_art, &s_art[DS_LINK_ART_PENDING_MAX]));
    keep_alive_until(0, DS_LINK_ART_TIMEOUT_MS);
    poll_at(DS_LINK_ART_TIMEOUT_MS);
    for (unsigned i = 0; i < DS_LINK_ART_PENDING_MAX; i++) {
        TEST_ASSERT_EQUAL_INT(1, s_art[i].calls);
        TEST_ASSERT_EQUAL_INT(0, s_art[i].status);
    }
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[DS_LINK_ART_PENDING_MAX]));
    ds_fake_port_tx_clear();
    ds_link_poll();
    uint32_t seq = art_seq(last_of(DS_LINK_ART_REQUEST));
    static const uint8_t jpeg[4] = {0xff, 0xd8, 0xff, 0xe0};
    feed_art_reply(seq, 200, "image/jpeg", jpeg, sizeof(jpeg));
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_art[DS_LINK_ART_PENDING_MAX].calls);
    TEST_ASSERT_EQUAL_INT(200, s_art[DS_LINK_ART_PENDING_MAX].status);
}

/* Limit liczony od chwili wpisania prośby, osobno dla każdej. */
static void test_art_timeout_per_request(void)
{
    open_link_at(0);
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[0]));
    keep_alive_until(0, 30000);
    poll_at(30000);
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[1]));
    keep_alive_until(30000, 60000);
    poll_at(60000);
    TEST_ASSERT_EQUAL_INT(1, s_art[0].calls);
    TEST_ASSERT_EQUAL_INT(0, s_art[1].calls);
    keep_alive_until(60000, 89999);
    poll_at(89999);
    TEST_ASSERT_EQUAL_INT(0, s_art[1].calls);
    feed_u32(DS_LINK_PING, 1);
    poll_at(90000);
    TEST_ASSERT_EQUAL_INT(1, s_art[1].calls);
    TEST_ASSERT_EQUAL_INT(0, s_art[1].status);
}

/* ds_app dostaje on_close przed okładką ze statusem 0 (jest już rozłączony). */
static void test_close_before_art_status_0(void)
{
    open_link_at(0);
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[0]));
    ds_fake_port_set_write_cap(0);
    char *big = calloc(DS_LINK_OUT_MAX, 1);
    TEST_ASSERT_NOT_NULL(big);
    memset(big, 'z', DS_LINK_OUT_MAX - 1u);
    TEST_ASSERT_FALSE(ds_link_send_text(big, DS_LINK_OUT_MAX - 1u));
    free(big);
    ds_link_poll();
    TEST_ASSERT_EQUAL_STRING("ca", s_order);
    TEST_ASSERT_EQUAL_INT(DS_LINK_CLOSE_OVERFLOW, s_close_code);
}

static void test_close_by_end_before_art_status_0(void)
{
    open_link_at(0);
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[0]));
    feed_end(4001);
    ds_link_poll();
    ds_link_poll();
    TEST_ASSERT_EQUAL_STRING("ca", s_order);
}

/* ds_platform_ms zawija się po ok. 49 dniach. */
static void test_idle_timeout_across_wrap(void)
{
    uint32_t t0 = UINT32_MAX - 1000u;
    open_link_at(t0);
    poll_at(t0 + DS_LINK_IDLE_TIMEOUT_MS - 1u);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    poll_at(t0 + DS_LINK_IDLE_TIMEOUT_MS);
    TEST_ASSERT_EQUAL_INT(1, s_close_calls);
    TEST_ASSERT_EQUAL_INT(DS_LINK_CLOSE_IDLE, s_close_code);
}

static void test_hello_interval_across_wrap(void)
{
    uint32_t t0 = UINT32_MAX - 500u;
    ds_platform_host_set_ms(t0);
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    poll_at(t0 + 999u);
    TEST_ASSERT_EQUAL_INT(1, ds_fake_port_frame_count());
    poll_at(t0 + 1000u);
    TEST_ASSERT_EQUAL_INT(2, ds_fake_port_frame_count());
    poll_at(t0 + 1999u);
    TEST_ASSERT_EQUAL_INT(2, ds_fake_port_frame_count());
    poll_at(t0 + 2000u);
    TEST_ASSERT_EQUAL_INT(3, ds_fake_port_frame_count());
}

static void test_art_timeout_across_wrap(void)
{
    uint32_t t0 = UINT32_MAX - 10000u;
    open_link_at(t0);
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[0]));
    keep_alive_until(t0, t0 + DS_LINK_ART_TIMEOUT_MS - 1u);
    poll_at(t0 + DS_LINK_ART_TIMEOUT_MS - 1u);
    TEST_ASSERT_EQUAL_INT(0, s_art[0].calls);
    feed_u32(DS_LINK_PING, 1);
    poll_at(t0 + DS_LINK_ART_TIMEOUT_MS);
    TEST_ASSERT_EQUAL_INT(1, s_art[0].calls);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
}

/* Powitanie zapisane częściowo, a mija 1 s: następne pominięte, bez uciętych ramek. */
static void test_hello_while_previous_partly_written(void)
{
    ds_fake_port_set_write_budget(10);
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    size_t len = 0;
    (void)ds_fake_port_tx(&len);
    TEST_ASSERT_EQUAL_size_t(10, len);
    poll_at(1000);
    poll_at(1500);
    ds_fake_port_set_write_budget(SIZE_MAX);
    poll_at(1600);
    TEST_ASSERT_EQUAL_INT(1, ds_fake_port_frame_count());
    TEST_ASSERT_EQUAL_INT(0, ds_fake_port_tx_errors());
    poll_at(2000);
    TEST_ASSERT_EQUAL_INT(2, ds_fake_port_frame_count());
    TEST_ASSERT_EQUAL_INT(0, ds_fake_port_tx_errors());
}

/* --- zgubione bajty odbioru (port.overflowed) ---------------------------------- */

/* Otwarte łącze: on_close(1011) w tym poll, okładki 0 po nim, reszta bajtów pominięta. */
static void test_rx_overflow_open_closes_1011(void)
{
    open_link_at(0);
    TEST_ASSERT_TRUE(ds_link_art_get(on_art, &s_art[0]));
    ds_fake_port_feed_frame(DS_LINK_TEXT, (const uint8_t *)"{}", 2);
    ds_fake_port_set_overflow(true);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_close_calls);
    TEST_ASSERT_EQUAL_INT(DS_LINK_CLOSE_OVERFLOW, s_close_code);
    TEST_ASSERT_EQUAL_INT(0, s_msg_calls);
    TEST_ASSERT_EQUAL_size_t(0, ds_fake_port_rx_left());
    ds_link_poll();
    TEST_ASSERT_EQUAL_STRING("ca", s_order);
    TEST_ASSERT_EQUAL_INT(1, s_art[0].calls);
    TEST_ASSERT_EQUAL_INT(0, s_art[0].status);
    TEST_ASSERT_TRUE(s_art[0].data_null);
    TEST_ASSERT_FALSE(ds_link_send_text("{}", 2));
    TEST_ASSERT_EQUAL_INT(1, s_close_calls);
}

/* Luka w trakcie odczytu: ramki sprzed luki dochodzą, bajty spoza luki nie. */
static void test_rx_overflow_mid_read_drops_bytes_after_gap(void)
{
    open_link_at(0);
    ds_fake_port_feed_frame(DS_LINK_TEXT, (const uint8_t *)"[1]", 3);
    ds_fake_port_mark_lost();
    ds_fake_port_feed_frame(DS_LINK_TEXT, (const uint8_t *)"[2]", 3);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_msg_calls);
    TEST_ASSERT_EQUAL_MEMORY("[1]", s_msg, 3);
    TEST_ASSERT_EQUAL_INT(1, s_close_calls);
    TEST_ASSERT_EQUAL_INT(DS_LINK_CLOSE_OVERFLOW, s_close_code);
    TEST_ASSERT_EQUAL_size_t(0, ds_fake_port_rx_left());
}

/* Pół ramki przed luką nie skleja się z bajtami nowego połączenia. */
static void test_rx_overflow_drops_decoder_state(void)
{
    open_link_at(0);
    uint8_t enc[64];
    size_t n = ds_link_encode(DS_LINK_TEXT, (const uint8_t *)"[1]", 3, enc, sizeof(enc));
    TEST_ASSERT_TRUE(n > 4u);
    ds_fake_port_feed(enc, n / 2u); /* bez końcowego 0x00 */
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(0, s_msg_calls);
    ds_fake_port_set_overflow(true);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(DS_LINK_CLOSE_OVERFLOW, s_close_code);

    s_open_calls = 0;
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    feed_reply(DS_LINK_HELLO_OK, last_hello_attempt());
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_open_calls);
    ds_fake_port_feed_frame(DS_LINK_TEXT, (const uint8_t *)"[2]", 3);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_msg_calls);
    TEST_ASSERT_EQUAL_MEMORY("[2]", s_msg, 3);
    TEST_ASSERT_EQUAL_INT(1, s_close_calls);
}

/* Łączenie: on_close(1011) bez on_open, następne łączenie z nowym numerem otwiera. */
static void test_rx_overflow_connecting_restarts(void)
{
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    uint32_t first = last_hello_attempt();
    feed_reply(DS_LINK_HELLO_OK, first);
    ds_fake_port_set_overflow(true);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(0, s_open_calls);
    TEST_ASSERT_EQUAL_INT(1, s_close_calls);
    TEST_ASSERT_EQUAL_INT(DS_LINK_CLOSE_OVERFLOW, s_close_code);
    TEST_ASSERT_EQUAL_size_t(0, ds_fake_port_rx_left());

    ds_fake_port_tx_clear();
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    uint32_t second = last_hello_attempt();
    TEST_ASSERT_TRUE(second != first);
    feed_reply(DS_LINK_HELLO_OK, first); /* spóźniona odpowiedź na starą próbę */
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(0, s_open_calls);
    feed_reply(DS_LINK_HELLO_OK, second);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_open_calls);
    TEST_ASSERT_EQUAL_INT(1, s_close_calls);
}

/* Bez połączenia znacznik jest zerowany bez on_close; ds_link_connect też go zeruje. */
static void test_rx_overflow_idle_ignored(void)
{
    ds_fake_port_set_overflow(true);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    ds_fake_port_set_overflow(true);
    TEST_ASSERT_TRUE(ds_link_connect(&k_h));
    feed_reply(DS_LINK_HELLO_OK, last_hello_attempt());
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_open_calls);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
}

/* Port bez overflowed (NULL): zachowanie jak dotąd. */
static void test_rx_overflow_null_port(void)
{
    ds_link_init(ds_fake_port_no_overflow(), FIRMWARE, SEED);
    open_link_at(0);
    ds_fake_port_set_overflow(true);
    ds_fake_port_feed_frame(DS_LINK_TEXT, (const uint8_t *)"{}", 2);
    ds_link_poll();
    TEST_ASSERT_EQUAL_INT(1, s_msg_calls);
    TEST_ASSERT_EQUAL_INT(0, s_close_calls);
    TEST_ASSERT_TRUE(ds_link_send_text("{}", 2));
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_connect_sends_zero_and_hello);
    RUN_TEST(test_hello_repeats_every_second);
    RUN_TEST(test_reply_ok_opens);
    RUN_TEST(test_reply_other_attempt_ignored);
    RUN_TEST(test_reply_busy_closes_4002);
    RUN_TEST(test_reply_version_closes_4003);
    RUN_TEST(test_reply_unknown_status_ignored);
    RUN_TEST(test_next_connect_uses_new_attempt);
    RUN_TEST(test_hello_skipped_when_port_full);
    RUN_TEST(test_partial_writes_keep_frames_whole);
    RUN_TEST(test_connect_with_bad_firmware);
    RUN_TEST(test_ping_gets_pong_in_same_poll);
    RUN_TEST(test_ping_before_open_ignored);
    RUN_TEST(test_idle_timeout_1006);
    RUN_TEST(test_bytes_of_big_frame_renew_idle);
    RUN_TEST(test_connecting_has_no_idle_limit);
    RUN_TEST(test_text_reaches_on_message_whole);
    RUN_TEST(test_text_before_open_ignored);
    RUN_TEST(test_send_text_frame);
    RUN_TEST(test_art_request_with_rising_numbers);
    RUN_TEST(test_art_reply_200_gives_data);
    RUN_TEST(test_art_reply_404_without_data);
    RUN_TEST(test_art_reply_unknown_number_ignored);
    RUN_TEST(test_fifth_pending_art_refused);
    RUN_TEST(test_close_gives_art_status_0_next_poll);
    RUN_TEST(test_end_gives_art_status_0_next_poll);
    RUN_TEST(test_bad_frame_fails_oldest_art);
    RUN_TEST(test_too_long_segment_fails_oldest_art);
    RUN_TEST(test_art_reply_bad_layout_ignored_not_counted);
    RUN_TEST(test_end_gives_on_close_with_code);
    RUN_TEST(test_end_codes_pass_through);
    RUN_TEST(test_five_bad_frames_in_10s_close_1002);
    RUN_TEST(test_bad_frames_outside_window_do_not_close);
    RUN_TEST(test_bad_frames_before_open_not_counted);
    RUN_TEST(test_unknown_type_and_bad_layout_not_counted);
    RUN_TEST(test_queue_overflow_closes_1011);
    RUN_TEST(test_pong_overflow_closes_1011);
    RUN_TEST(test_poll_reads_at_most_256k);
    RUN_TEST(test_close_without_on_close);
    RUN_TEST(test_close_inside_message_skips_rest);
    RUN_TEST(test_connect_inside_message_starts_fresh);
    RUN_TEST(test_close_inside_big_message);
    RUN_TEST(test_net_usb_wraps_link);
    RUN_TEST(test_art_timeout_60s);
    RUN_TEST(test_art_slots_reusable_after_timeout);
    RUN_TEST(test_art_timeout_per_request);
    RUN_TEST(test_close_before_art_status_0);
    RUN_TEST(test_close_by_end_before_art_status_0);
    RUN_TEST(test_idle_timeout_across_wrap);
    RUN_TEST(test_hello_interval_across_wrap);
    RUN_TEST(test_art_timeout_across_wrap);
    RUN_TEST(test_hello_while_previous_partly_written);
    RUN_TEST(test_rx_overflow_open_closes_1011);
    RUN_TEST(test_rx_overflow_mid_read_drops_bytes_after_gap);
    RUN_TEST(test_rx_overflow_drops_decoder_state);
    RUN_TEST(test_rx_overflow_connecting_restarts);
    RUN_TEST(test_rx_overflow_idle_ignored);
    RUN_TEST(test_rx_overflow_null_port);
    return UNITY_END();
}
