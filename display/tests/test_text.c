/* ds_text_copy: UTF-8 copy trimmed at a character boundary, with "…" and '?' for bad bytes. */
#include <stdlib.h>
#include <string.h>

#include "model/ds_text.h"
#include "unity.h"

void setUp(void) {}
void tearDown(void) {}

static void check(const char *src, size_t cap, const char *expected)
{
    char buf[64];
    memset(buf, 'X', sizeof(buf));
    size_t n = ds_text_copy(buf, cap, src);
    TEST_ASSERT_EQUAL_STRING(expected, buf);
    TEST_ASSERT_EQUAL_size_t(strlen(expected), n);
    /* Nothing beyond cap bytes. */
    for (size_t i = cap; i < sizeof(buf); i++) {
        TEST_ASSERT_EQUAL_CHAR('X', buf[i]);
    }
}

static void test_fits(void)
{
    check("abc", 10, "abc");
    check("abc", 4, "abc");
    check("", 10, "");
}

static void test_truncated_with_ellipsis(void)
{
    check("abcdef", 6, "ab\xe2\x80\xa6");
    check("abcdef", 7, "abcdef");
    check("abcdef", 4, "\xe2\x80\xa6");
}

static void test_truncated_on_char_boundary(void)
{
    /* "zażółć" is 10 bytes. With cap 7, 3 bytes remain for text: "za" and half of "ż". */
    check("za\xc5\xbc\xc3\xb3\xc5\x82\xc4\x87", 7, "za\xe2\x80\xa6");
    /* With cap 9, 5 bytes remain: "zaż" and half of "ó". */
    check("za\xc5\xbc\xc3\xb3\xc5\x82\xc4\x87", 9, "za\xc5\xbc\xe2\x80\xa6");
    check("za\xc5\xbc\xc3\xb3\xc5\x82\xc4\x87", 11, "za\xc5\xbc\xc3\xb3\xc5\x82\xc4\x87");
    /* A 4-byte character (emoji) is not split. */
    check("a\xf0\x9f\x98\x80" "b", 6, "a\xe2\x80\xa6");
    check("a\xf0\x9f\x98\x80" "b", 7, "a\xf0\x9f\x98\x80" "b");
}

static void test_invalid_utf8_replaced(void)
{
    check("\xff\xfe", 10, "??");
    /* A lone continuation byte, truncated sequence, overlong encoding, surrogate, > U+10FFFF. */
    check("a\x80" "b", 10, "a?b");
    check("a\xc5", 10, "a?");
    check("\xc5" "a", 10, "?a");
    check("\xc0\xaf", 10, "??");
    check("\xe0\x80\xaf", 10, "???");
    check("\xed\xa0\x80", 10, "???");
    check("\xf4\x90\x80\x80", 10, "????");
    check("\xf8\x88\x80\x80\x80", 10, "?????");
    /* Valid boundary cases: U+07FF, U+FFFF, U+10FFFF. */
    check("\xdf\xbf\xef\xbf\xbf\xf4\x8f\xbf\xbf", 20, "\xdf\xbf\xef\xbf\xbf\xf4\x8f\xbf\xbf");
}

static void test_invalid_counted_after_replacement(void)
{
    /* '?' takes 1 byte; trimming counts bytes after the replacement. */
    check("\xff\xff\xff\xff\xff\xff", 6, "??\xe2\x80\xa6");
}

static void test_null_and_tiny_caps(void)
{
    check(NULL, 10, "");
    check("abc", 1, "");
    check(NULL, 1, "");
    check("\xc5\xbc", 1, "");
    /* Not enough room for "…": trimmed without it, still at a character boundary. */
    check("abc", 3, "ab");
    check("\xc5\xbc\xc5\xbc", 3, "\xc5\xbc");
    check("\xc5\xbc\xc5\xbc", 2, "");

    char buf[4] = "XYZ";
    TEST_ASSERT_EQUAL_size_t(0, ds_text_copy(buf, 0, "abc"));
    TEST_ASSERT_EQUAL_STRING("XYZ", buf);
    TEST_ASSERT_EQUAL_size_t(0, ds_text_copy(NULL, 10, "abc"));
}

static void test_huge_source(void)
{
    /* 1 MB of text: the result is the start with "…", without reading outside the buffers. */
    size_t len = 1024 * 1024;
    char *big = malloc(len + 1);
    TEST_ASSERT_NOT_NULL(big);
    memset(big, 'a', len);
    big[len] = '\0';
    char out[576];
    size_t n = ds_text_copy(out, sizeof(out), big);
    TEST_ASSERT_EQUAL_size_t(sizeof(out) - 1, n);
    TEST_ASSERT_EQUAL_STRING("\xe2\x80\xa6", out + n - 3);
    free(big);
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_fits);
    RUN_TEST(test_truncated_with_ellipsis);
    RUN_TEST(test_truncated_on_char_boundary);
    RUN_TEST(test_invalid_utf8_replaced);
    RUN_TEST(test_invalid_counted_after_replacement);
    RUN_TEST(test_null_and_tiny_caps);
    RUN_TEST(test_huge_source);
    return UNITY_END();
}
