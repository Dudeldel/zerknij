#!/usr/bin/env bash
# Generates the Inter fonts and the icon font (Material Symbols Rounded and brand
# logos from Simple Icons and local SVG files through tools/gen_brand_font.py)
# into src/assets/.
#
# Downloads the sources into assets-src/ (the font files do not go into the repo, only
# the licenses in assets-src/LICENSES.md) and converts them to C with lv_font_conv.
# The generated .c files and src/assets/ds_icons.h are in the repo, so a normal
# build needs neither node nor the network. Run it only when changing
# the character set or the icons.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$ROOT/assets-src"
OUT="$ROOT/src/assets"
FONT_CONV=(npx --yes lv_font_conv@1.5.2)

# Pinned source versions.
INTER_URL="https://github.com/rsms/inter/releases/download/v4.1/Inter-4.1.zip"
INTER_SHA256="9883fdd4a49d4fb66bd8177ba6625ef9a64aa45899767dde3d36aa425756b11e"
# Inter weights used by the fonts below.
INTER_WEIGHTS=(Medium SemiBold)
MS_COMMIT="737e3324305806514d7909874fa1818ae1808232"
MS_BASE="https://raw.githubusercontent.com/google/material-design-icons/$MS_COMMIT/variablefont"
MS_NAME="MaterialSymbolsRounded[FILL,GRAD,opsz,wght]"

# Icons: name in ds_icons.h (DS_ICON_<NAME>) and the glyph name in Material Symbols.
ICONS=(
    # communication
    MAIL:mail CHAT:chat FORUM:forum SMS:sms
    # calendar and time
    EVENT:event SCHEDULE:schedule VIDEOCAM:videocam
    # player
    PLAY:play_arrow PAUSE:pause NEXT:skip_next PREV:skip_previous MUSIC:music_note
    # microphone
    MIC:mic MIC_OFF:mic_off
    # lock and connection
    LOCK:lock CLOUD_OFF:cloud_off
    # tasks
    TASK:task_alt CHECK:check_circle UNCHECKED:radio_button_unchecked UNDO:undo
    # actions
    REFRESH:refresh OPEN:open_in_new BOLT:bolt ROCKET:rocket_launch VOICE:record_voice_over
    # work
    TICKET:confirmation_number MERGE:merge
    # Claude
    CLAUDE:smart_toy
    # states
    WARNING:warning ERROR:error SYNC:sync MORE:more_horiz CHEVRON:chevron_right
    HISTORY:history HOURGLASS:hourglass_top DONE:check
    # macros: icons to choose from in config.yaml (the daemon's protocol/macro_icons.json)
    APPS:apps LANGUAGE:language LINK:link HOME:home WORK:work CODE:code
    TERMINAL:terminal FOLDER:folder DESCRIPTION:description BUG:bug_report
    BUILD:build SETTINGS:settings SEARCH:search CLOUD:cloud DATABASE:database
    DNS:dns CART:shopping_cart PAYMENTS:payments RECEIPT:receipt_long
    BANK:account_balance SCHOOL:school STAR:star FAVORITE:favorite
    BOOKMARK:bookmark CALENDAR_MONTH:calendar_month CALL:call GROUPS:groups
    PERSON:person CAMERA:photo_camera MONITORING:monitoring DASHBOARD:dashboard
    MAP:map
    # computer (the Computer screen)
    CPU:memory RAM:memory_alt TEMP:device_thermostat NETWORK:lan DOWN:arrow_downward
    UP:arrow_upward DISK:hard_drive PROCESSES:list_alt
)

# Brand logos: name in ds_icons.h (DS_ICON_<NAME>) and the glyph name in
# assets-src/ds-brands.codepoints (a Simple Icons slug or a LOCAL_SVGS name;
# tools/gen_brand_font.py builds assets-src/ds-brands.ttf from them).
BRANDS=(
    MEET:googlemeet MESSENGER:messenger WHATSAPP:whatsapp JIRA:jira
    BITBUCKET:bitbucket CLAUDE_LOGO:claude SPOTIFY:spotify DISCORD:discord
    OPENAI:openai
)
# Local SVG sources of tools/gen_brand_font.py (LOCAL_SVGS), put into assets-src/ by hand.
BRAND_SVGS=(openai-logomark.svg)

# Text characters outside ASCII 0x20–0x7E: Polish, typography and the most common
# accented letters (names and titles in other languages).
TEXT_SYMBOLS="ąćęłńóśźżĄĆĘŁŃÓŚŹŻ‘’“”„–—…•€→°·×éèüöäßçñáíú"
# Clock: digits, colon, space, minus, en dash and degree.
CLOCK_SYMBOLS="0123456789: -–°"

mkdir -p "$SRC" "$OUT"

# Temporary directory for downloads and lv_font_conv, always cleaned up on exit.
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# --- Fetching the sources (only when missing from assets-src/) --------------

inter_ready=1
for w in "${INTER_WEIGHTS[@]}"; do
    [[ -f "$SRC/Inter-$w.ttf" ]] || inter_ready=0
done
if [[ $inter_ready -eq 0 ]]; then
    curl -fsSL -o "$TMP/inter.zip" "$INTER_URL"
    echo "$INTER_SHA256  $TMP/inter.zip" | sha256sum -c --quiet
    for w in "${INTER_WEIGHTS[@]}"; do
        unzip -p "$TMP/inter.zip" "extras/ttf/Inter-$w.ttf" > "$SRC/Inter-$w.ttf"
    done
    unzip -p "$TMP/inter.zip" LICENSE.txt > "$SRC/Inter-LICENSE.txt"
fi
if [[ ! -f "$SRC/$MS_NAME.ttf" ]]; then
    curl -fsSL -o "$SRC/$MS_NAME.ttf" "$MS_BASE/MaterialSymbolsRounded%5BFILL,GRAD,opsz,wght%5D.ttf"
    curl -fsSL -o "$SRC/$MS_NAME.codepoints" \
        "$MS_BASE/MaterialSymbolsRounded%5BFILL,GRAD,opsz,wght%5D.codepoints"
fi

# ds-brands.ttf is rebuilt when missing or older than the script or a local SVG.
brands_stale=0
if [[ ! -f "$SRC/ds-brands.ttf" || "$ROOT/tools/gen_brand_font.py" -nt "$SRC/ds-brands.ttf" ]]; then
    brands_stale=1
fi
for svg in "${BRAND_SVGS[@]}"; do
    if [[ "$SRC/$svg" -nt "$SRC/ds-brands.ttf" ]]; then
        brands_stale=1
    fi
done
if [[ $brands_stale -eq 1 ]]; then
    (cd "$ROOT" && uv run --no-project --with fonttools==4.61.1 tools/gen_brand_font.py)
fi

# --- Text fonts -------------------------------------------------------------

# lv_font_conv 1.5.2 takes the C variable name from the output file name, so
# the file is created as <C name>.c in the temporary directory and then gets its final name.
# conv <C name> <output file> <fallback font or -> <lv_font_conv arguments…>
conv() {
    local name="$1" file="$2" fallback="$3"
    shift 3
    "${FONT_CONV[@]}" "$@" --bpp 4 --format lvgl --no-compress \
        --lv-include lvgl.h -o "$TMP/$name.c"
    # Fixes for LVGL 9:
    # - LV_VERSION_CHECK(8, 0, 0) is false in LVGL 9, and without the fix the font would
    #   not be const (inconsistent with extern const in ds_fonts.h);
    # - lv_font_fmt_txt_dsc_t in LVGL 9 has no cache field: after removing it
    #   an empty #if block remains, described by a comment in the output;
    # - a fallback font (the fallback field) for characters outside the font, e.g. icons in text.
    # Paths in the header are relative, so the result does not depend on the directory or mktemp.
    DS_SRC="$SRC" DS_NAME="$name" DS_FALLBACK="$fallback" perl -0pi -e '
        s/LV_VERSION_CHECK\(8, 0, 0\)/LVGL_VERSION_MAJOR >= 8/g;
        s/^static\s+lv_font_fmt_txt_glyph_cache_t cache;\n//mg;
        s/^\s*\.cache = &cache\n/    \/* cache field removed by tools\/gen-fonts.sh (absent in LVGL 9) *\/\n/mg;
        s{\Q$ENV{DS_SRC}\E/}{assets-src/}g;
        s{-o \S*/(\Q$ENV{DS_NAME}\E\.c)}{-o $1}g;
        if ($ENV{DS_FALLBACK} ne "-") {
            s{^(#include "lvgl.h"\n#endif\n)}{$1\n/* Fallback font (tools/gen-fonts.sh). */\nextern const lv_font_t $ENV{DS_FALLBACK};\n}m
                or die "no place for the fallback font declaration\n";
            s{^(\s*)(\.dsc = &font_dsc)}{$1.fallback = &$ENV{DS_FALLBACK},\n$1$2}m
                or die "no dsc field\n";
        }
    ' "$TMP/$name.c"
    mv "$TMP/$name.c" "$OUT/$file"
}

# font <C name> <output file> <Inter weight> <size> <fallback font or -> <range…>
font() {
    local name="$1" file="$2" weight="$3" size="$4" fallback="$5"
    shift 5
    conv "$name" "$file" "$fallback" --font "$SRC/Inter-$weight.ttf" "$@" --size "$size"
}

# Text at 20 and 28 px has icons of similar height as the fallback font, so
# DS_ICON_* can be inserted straight into strings; 16 px and the clock have no fallback.
font ds_font_16 font_inter_16.c Medium 16 - -r 0x20-0x7E --symbols "$TEXT_SYMBOLS"
font ds_font_20 font_inter_20.c Medium 20 ds_icons_24 -r 0x20-0x7E --symbols "$TEXT_SYMBOLS"
font ds_font_28 font_inter_28.c SemiBold 28 ds_icons_32 -r 0x20-0x7E --symbols "$TEXT_SYMBOLS"
font ds_font_72 font_inter_72.c SemiBold 72 - --symbols "$CLOCK_SYMBOLS"

# --- Icon font and ds_icons.h -----------------------------------------------

codes=()
brand_codes=()
header="$OUT/ds_icons.h"

# icon_define <DS_ICON_ name> <glyph name> <.codepoints file>: prints the #define
# and returns the glyph code in the $hex variable.
icon_define() {
    local id="$1" glyph="$2" table="$3"
    hex="$(awk -v n="$glyph" '$1 == n { print $2; exit }' "$table")"
    if [[ -z "$hex" ]]; then
        echo "Glyph $glyph missing from $(basename "$table")" >&2
        exit 1
    fi
    # The glyph's UTF-8 string as a \x.. sequence in C.
    local utf8
    utf8="$(printf "\\U$(printf '%08x' "0x$hex")" | od -An -tx1 | tr -d ' \n' | sed 's/../\\x&/g')"
    printf '#define DS_ICON_%-15s "%s" /* %s U+%s */\n' "$id" "$utf8" "$glyph" "${hex^^}"
}
{
    echo "/*"
    echo " * Icons from the Material Symbols Rounded font and brand logos (ds_icons_24, ds_icons_32)."
    echo " * File generated by tools/gen-fonts.sh, do not edit by hand."
    echo " */"
    echo "#ifndef DS_ICONS_H"
    echo "#define DS_ICONS_H"
    echo
    for entry in "${ICONS[@]}"; do
        icon_define "${entry%%:*}" "${entry#*:}" "$SRC/$MS_NAME.codepoints"
        codes+=("0x$hex")
    done
    echo
    echo "/* Brand logos (Simple Icons, CC0; OpenAI logomark, assets-src/LICENSES.md), in the same font. */"
    for entry in "${BRANDS[@]}"; do
        icon_define "${entry%%:*}" "${entry#*:}" "$SRC/ds-brands.codepoints"
        brand_codes+=("0x$hex")
    done
    echo
    echo "#endif /* DS_ICONS_H */"
} > "$header.tmp"
mv "$header.tmp" "$header"

range="$(IFS=,; echo "${codes[*]}")"
brand_range="$(IFS=,; echo "${brand_codes[*]}")"
for size in 24 32; do
    conv "ds_icons_$size" "font_icons_$size.c" - --font "$SRC/$MS_NAME.ttf" -r "$range" \
        --font "$SRC/ds-brands.ttf" -r "$brand_range" --size "$size"
done

echo "Done: $OUT"
