/*
 * Screen theme (spec §4.6, style B): warm light background, light cards
 * with rounding and a soft shadow, colored source icons.
 */
#ifndef DS_THEME_H
#define DS_THEME_H

#include "lvgl.h"

/* Base colors (0xRRGGBB, for lv_color_hex). */
#define DS_C_BG     0xf4efe8
#define DS_C_CARD   0xfffaf3
#define DS_C_TEXT   0x2b2622
#define DS_C_MUTED  0x6d645c
#define DS_C_ACCENT 0xe0662b
#define DS_C_DANGER 0xd93b3b
#define DS_C_OK     0x2f9e6e

/*
 * Bottom color of the accent button gradient: white text has a contrast of at
 * least 4.5:1 in the lower half of the button (4.65:1 at half height).
 * DS_C_MUTED has at least 4.5:1 on the background, the card and the unavailable card.
 */
#define DS_C_ACCENT_DARK 0x9a461d
/* Background of the grey unavailable-topic card (error, disabled). */
#define DS_C_UNAVAILABLE 0xebe5dc

/* Source colors (background of the source icon). */
#define DS_C_MAIL      0xe0662b
#define DS_C_CHAT      0x2f9e6e
#define DS_C_MESSENGER 0x4b6bdc
#define DS_C_WHATSAPP  0x3bb56b
#define DS_C_JIRA      0x2f6fde
#define DS_C_BITBUCKET 0x3657c9
#define DS_C_CALENDAR  0x8e5bd6
#define DS_C_TASKS     0x2b8fd6
#define DS_C_CLAUDE    0xc96442
#define DS_C_SPOTIFY   0x1db954
#define DS_C_MACROS    0xd64a7a
#define DS_C_DISCORD   0x5865f2
/*
 * OpenAI logo (DS_ICON_OPENAI) and Codex: neutral black, not a brand tint. The
 * mark is monochrome and must not be given added colours (assets-src/LICENSES.md).
 */
#define DS_C_CODEX     0x000000
/* Macro palette (next to DS_C_ACCENT, DS_C_OK, DS_C_JIRA, DS_C_CALENDAR, DS_C_DANGER, DS_C_MUTED). */
#define DS_C_YELLOW    0xd4a017
#define DS_C_CYAN      0x1aa3b8
/* Series of the Computer screen charts (light card background; line contrast with the gradient below it). */
#define DS_C_SYS_CPU      0x2f6fde
#define DS_C_SYS_RAM      0x8e5bd6
#define DS_C_SYS_TEMP     0xe0662b
#define DS_C_SYS_NET_DOWN 0x1aa3b8
#define DS_C_SYS_NET_UP   0xd64a7a
#define DS_C_SYS_DISK     0x2f9e6e

/*
 * Carousel screens: background of a pressed row, pills (neutral, countdown,
 * PR states; text on the background with a contrast of at least 4.5:1), past
 * events, top of the weather card gradient, white mark on a colored background.
 */
#define DS_C_PRESSED     0xf1e8dd
#define DS_C_CHIP        0xebe5dc
#define DS_C_SOON_BG     0xfbe3d6
#define DS_C_OK_BG       0xdcf1e6
#define DS_C_OK_TEXT     0x1d6b48
#define DS_C_DANGER_BG   0xfadede
#define DS_C_DANGER_TEXT 0xa52a2a
#define DS_C_PAST        0xb9aea3
#define DS_C_WEATHER_TOP 0xfdf0e2
#define DS_C_WHITE       0xffffff

/* Card shadow color (warm brown, 12% opacity). */
#define DS_C_SHADOW 0x50401e

/* Card: DS_C_CARD background, radius 16, shadow 14 px, padding 14. */
extern lv_style_t ds_style_card;
/* Title: Inter 28 in the text color. */
extern lv_style_t ds_style_title;
/* Secondary text: Inter 16 in the DS_C_MUTED color. */
extern lv_style_t ds_style_muted;

/*
 * LVGL default theme in light mode (accent DS_C_ACCENT, font ds_font_20)
 * with the DS_C_BG screen background and DS_C_TEXT text; also initializes the ds_style_* styles.
 * Call after lv_init and creating the display, before creating widgets;
 * call once per display (there is one child theme, in static memory).
 */
void ds_theme_init(lv_display_t *disp);

#endif /* DS_THEME_H */
