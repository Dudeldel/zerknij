/* ds_iso8601_to_epoch: YYYY-MM-DDTHH:MM[:SS[.ffffff]](Z|±HH:MM). */
#include <stdint.h>

#include "model/ds_time.h"
#include "unity.h"

void setUp(void) {}
void tearDown(void) {}

#define T0 INT64_C(1791272460) /* 2026-10-06 07:41:00 UTC */

static void ok(const char *s, int64_t expected)
{
    int64_t out = -12345;
    TEST_ASSERT_TRUE_MESSAGE(ds_iso8601_to_epoch(s, &out), s);
    TEST_ASSERT_EQUAL_INT64(expected, out);
}

static void bad(const char *s)
{
    int64_t out = -12345;
    TEST_ASSERT_FALSE_MESSAGE(ds_iso8601_to_epoch(s, &out), s == NULL ? "NULL" : s);
    TEST_ASSERT_EQUAL_INT64(-12345, out);
}

static void test_offsets_and_utc(void)
{
    ok("2026-10-06T09:41:00+02:00", T0);
    ok("2026-10-06T07:41:00Z", T0);
    ok("2026-10-06T02:41:00-05:00", T0);
    ok("2026-10-06T07:41:00+00:00", T0);
    ok("2026-10-06T13:11:00+05:30", T0);
}

static void test_optional_seconds_and_fraction(void)
{
    ok("2026-10-06T09:41:00.123456+02:00", T0);
    ok("2026-10-06T07:41:00.5Z", T0);
    ok("2026-10-06T09:41+02:00", T0);
    ok("2026-10-06T09:41:59+02:00", T0 + 59);
}

static void test_calendar_edges(void)
{
    ok("1970-01-01T00:00:00Z", 0);
    ok("2028-02-29T00:00:00Z", INT64_C(1835395200));
    ok("2000-02-29T00:00:00Z", INT64_C(951782400));
    ok("2026-12-31T23:59:59Z", INT64_C(1798761599));
    ok("1969-12-31T23:59:59Z", -1);
}

static void test_invalid(void)
{
    bad("2026-02-30T00:00:00Z");
    bad("2026-02-29T00:00:00Z");
    bad("1900-02-29T00:00:00Z");
    bad("abc");
    bad("");
    bad(NULL);
    bad("2026-10-06");
    bad("2026-10-06T07:41:00");
    bad("2026-13-01T00:00:00Z");
    bad("2026-00-01T00:00:00Z");
    bad("2026-10-00T00:00:00Z");
    bad("2026-10-06T24:00:00Z");
    bad("2026-10-06T07:60:00Z");
    bad("2026-10-06T07:41:60Z");
    bad("2026-10-06T07:41:00+24:00");
    bad("2026-10-06T07:41:00+02:60");
    bad("2026-10-06T07:41:00+0200");
    bad("2026-10-06T07:41:00Zx");
    bad("2026-10-06T07:41:00.Z");
    bad("2026-10-06 07:41:00Z");
    bad("2026-1-06T07:41:00Z");
    bad("+026-10-06T07:41:00Z");
    bad("2026-10-06T07:41:00z");
    bad("2026-10-06T07:41:0Z");
    bad("2026-10-06T07:41:00.12345678901234567890Z");
}

static void test_null_out(void)
{
    TEST_ASSERT_FALSE(ds_iso8601_to_epoch("2026-10-06T07:41:00Z", NULL));
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_offsets_and_utc);
    RUN_TEST(test_optional_seconds_and_fraction);
    RUN_TEST(test_calendar_edges);
    RUN_TEST(test_invalid);
    RUN_TEST(test_null_out);
    return UNITY_END();
}
