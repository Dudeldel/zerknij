from deskstation.sources.preview import PREVIEW_CHARS, preview


def test_preview_limit_is_140() -> None:
    assert PREVIEW_CHARS == 140


def test_text_at_limit_is_unchanged() -> None:
    text = "x" * 140
    assert preview(text) == text


def test_longer_text_is_cut_with_ellipsis() -> None:
    result = preview("x" * 141)
    assert len(result) == 140
    assert result == "x" * 139 + "…"


def test_whitespace_is_collapsed_and_stripped() -> None:
    assert preview("a\n\n b\t c") == "a b c"
    assert preview("  \n a  ") == "a"


def test_empty_text() -> None:
    assert preview("") == ""
    assert preview(" \n\t ") == ""


def test_cut_drops_trailing_space_before_ellipsis() -> None:
    assert preview("abcd efgh", limit=6) == "abcd…"


def test_collapsing_happens_before_cutting() -> None:
    assert preview("a" + " " * 200 + "b") == "a b"
