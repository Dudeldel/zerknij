"""Pure logic of the Windows tray icon (`tray_logic`), tested on both systems.

Messages are given by their numeric values from the Windows headers, so the constants are pinned
too.
"""

from zerknij.platform.windows import tray_logic
from zerknij.platform.windows.tray_logic import TOOLTIP_MAX, cut_tooltip, opens_menu

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B


def test_constants() -> None:
    assert tray_logic.CALLBACK_MESSAGE == 0x8001
    assert tray_logic.STATE_MESSAGE == 0x8002
    assert tray_logic.ICON_ID == 1
    assert TOOLTIP_MAX == 127


def test_opens_menu_on_left_and_right_button_up_only() -> None:
    assert opens_menu(WM_LBUTTONUP)
    assert opens_menu(WM_RBUTTONUP)
    for other in (
        0,
        WM_MOUSEMOVE,
        WM_LBUTTONDOWN,
        WM_LBUTTONDBLCLK,
        WM_RBUTTONDOWN,
        WM_CONTEXTMENU,
        0x10000 | WM_LBUTTONUP,
    ):
        assert not opens_menu(other)


def test_tooltip_cut_to_127_with_ellipsis() -> None:
    text = "Zerknij: " + "x" * 200
    cut = cut_tooltip(text)
    assert len(cut) == TOOLTIP_MAX
    assert cut == text[: TOOLTIP_MAX - 1] + "…"


def test_tooltip_short_unchanged() -> None:
    assert cut_tooltip("Zerknij: ekran podłączony, 2 błędy") == (
        "Zerknij: ekran podłączony, 2 błędy"
    )
    exact = "y" * TOOLTIP_MAX
    assert cut_tooltip(exact) == exact
    assert cut_tooltip("") == ""


def utf16_units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def test_tooltip_counts_utf16_units_and_keeps_surrogate_pairs() -> None:
    faces = "😀" * 100  # outside the BMP: 2 units each
    cut = cut_tooltip(faces)
    assert cut == "😀" * 63 + "…"
    assert utf16_units(cut) == TOOLTIP_MAX
    # 125 + 2 + 2 units: the first face would leave no room for "…", so it goes whole.
    assert cut_tooltip("x" * 125 + "😀😀") == "x" * 125 + "…"
    fits = "x" * 125 + "😀"  # exactly 127 units
    assert cut_tooltip(fits) == fits
