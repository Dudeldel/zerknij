#!/usr/bin/env bash
# Generuje czcionki Inter i font ikon (Material Symbols Rounded i logo marek
# z Simple Icons przez tools/gen_brand_font.py) do src/assets/.
#
# Pobiera źródła do assets-src/ (pliki fontów nie trafiają do repo, tylko
# licencje w assets-src/LICENSES.md) i zamienia je na C przez lv_font_conv.
# Wygenerowane pliki .c i src/assets/ds_icons.h są w repo, więc zwykłe
# budowanie nie potrzebuje node ani sieci. Uruchamiać tylko przy zmianie
# zestawu znaków albo ikon.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$ROOT/assets-src"
OUT="$ROOT/src/assets"
FONT_CONV=(npx --yes lv_font_conv@1.5.2)

# Przypięte wersje źródeł.
INTER_URL="https://github.com/rsms/inter/releases/download/v4.1/Inter-4.1.zip"
INTER_SHA256="9883fdd4a49d4fb66bd8177ba6625ef9a64aa45899767dde3d36aa425756b11e"
# Grubości Inter używane przez czcionki niżej.
INTER_WEIGHTS=(Medium SemiBold)
MS_COMMIT="737e3324305806514d7909874fa1818ae1808232"
MS_BASE="https://raw.githubusercontent.com/google/material-design-icons/$MS_COMMIT/variablefont"
MS_NAME="MaterialSymbolsRounded[FILL,GRAD,opsz,wght]"

# Ikony: nazwa w ds_icons.h (DS_ICON_<NAZWA>) i nazwa znaku w Material Symbols.
ICONS=(
    # komunikacja
    MAIL:mail CHAT:chat FORUM:forum SMS:sms
    # kalendarz i czas
    EVENT:event SCHEDULE:schedule VIDEOCAM:videocam
    # odtwarzacz
    PLAY:play_arrow PAUSE:pause NEXT:skip_next PREV:skip_previous MUSIC:music_note
    # mikrofon
    MIC:mic MIC_OFF:mic_off
    # blokada i połączenie
    LOCK:lock CLOUD_OFF:cloud_off
    # zadania
    TASK:task_alt CHECK:check_circle UNCHECKED:radio_button_unchecked UNDO:undo
    # akcje
    REFRESH:refresh OPEN:open_in_new BOLT:bolt ROCKET:rocket_launch VOICE:record_voice_over
    # praca
    TICKET:confirmation_number MERGE:merge
    # Claude
    CLAUDE:smart_toy
    # stany
    WARNING:warning ERROR:error SYNC:sync MORE:more_horiz CHEVRON:chevron_right
    HISTORY:history HOURGLASS:hourglass_top DONE:check
    # makra: ikony do wyboru w config.yaml (protocol/macro_icons.json daemona)
    APPS:apps LANGUAGE:language LINK:link HOME:home WORK:work CODE:code
    TERMINAL:terminal FOLDER:folder DESCRIPTION:description BUG:bug_report
    BUILD:build SETTINGS:settings SEARCH:search CLOUD:cloud DATABASE:database
    DNS:dns CART:shopping_cart PAYMENTS:payments RECEIPT:receipt_long
    BANK:account_balance SCHOOL:school STAR:star FAVORITE:favorite
    BOOKMARK:bookmark CALENDAR_MONTH:calendar_month CALL:call GROUPS:groups
    PERSON:person CAMERA:photo_camera MONITORING:monitoring DASHBOARD:dashboard
    MAP:map
    # komputer (ekran Komputer)
    CPU:memory RAM:memory_alt TEMP:device_thermostat NETWORK:lan DOWN:arrow_downward
    UP:arrow_upward DISK:hard_drive PROCESSES:list_alt
)

# Logo marek: nazwa w ds_icons.h (DS_ICON_<NAZWA>) i slug Simple Icons
# (tools/gen_brand_font.py buduje z nich assets-src/ds-brands.ttf).
BRANDS=(
    MEET:googlemeet MESSENGER:messenger WHATSAPP:whatsapp JIRA:jira
    BITBUCKET:bitbucket CLAUDE_LOGO:claude SPOTIFY:spotify DISCORD:discord
)

# Znaki tekstu poza ASCII 0x20–0x7E: polskie, typografia i najczęstsze
# litery z akcentami (nazwy i tytuły w innych językach).
TEXT_SYMBOLS="ąćęłńóśźżĄĆĘŁŃÓŚŹŻ‘’“”„–—…•€→°·×éèüöäßçñáíú"
# Zegar: cyfry, dwukropek, spacja oraz minus, półpauza i stopień.
CLOCK_SYMBOLS="0123456789: -–°"

mkdir -p "$SRC" "$OUT"

# Katalog tymczasowy dla pobrań i lv_font_conv, sprzątany zawsze przy wyjściu.
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# --- Pobranie źródeł (tylko gdy brak w assets-src/) -------------------------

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

if [[ ! -f "$SRC/ds-brands.ttf" || "$ROOT/tools/gen_brand_font.py" -nt "$SRC/ds-brands.ttf" ]]; then
    (cd "$ROOT" && uv run --no-project --with fonttools==4.61.1 tools/gen_brand_font.py)
fi

# --- Czcionki tekstu --------------------------------------------------------

# lv_font_conv 1.5.2 bierze nazwę zmiennej C z nazwy pliku wyjściowego, więc
# plik powstaje jako <nazwa C>.c w katalogu tymczasowym i dostaje docelową nazwę.
# conv <nazwa C> <plik wyjściowy> <font zapasowy albo -> <argumenty lv_font_conv…>
conv() {
    local name="$1" file="$2" fallback="$3"
    shift 3
    "${FONT_CONV[@]}" "$@" --bpp 4 --format lvgl --no-compress \
        --lv-include lvgl.h -o "$TMP/$name.c"
    # Poprawki pod LVGL 9:
    # - LV_VERSION_CHECK(8, 0, 0) jest w LVGL 9 fałszem, a bez niego font nie
    #   byłby const (niezgodny z extern const w ds_fonts.h);
    # - lv_font_fmt_txt_dsc_t w LVGL 9 nie ma pola cache: po jego usunięciu
    #   zostaje pusty blok #if, opisany komentarzem w wyniku;
    # - font zapasowy (pole fallback) dla znaków spoza fontu, np. ikon w tekście.
    # Ścieżki w nagłówku względne, żeby wynik nie zależał od katalogu i mktemp.
    DS_SRC="$SRC" DS_NAME="$name" DS_FALLBACK="$fallback" perl -0pi -e '
        s/LV_VERSION_CHECK\(8, 0, 0\)/LVGL_VERSION_MAJOR >= 8/g;
        s/^static\s+lv_font_fmt_txt_glyph_cache_t cache;\n//mg;
        s/^\s*\.cache = &cache\n/    \/* pole cache usunięte przez tools\/gen-fonts.sh (brak w LVGL 9) *\/\n/mg;
        s{\Q$ENV{DS_SRC}\E/}{assets-src/}g;
        s{-o \S*/(\Q$ENV{DS_NAME}\E\.c)}{-o $1}g;
        if ($ENV{DS_FALLBACK} ne "-") {
            s{^(#include "lvgl.h"\n#endif\n)}{$1\n/* Font zapasowy (tools/gen-fonts.sh). */\nextern const lv_font_t $ENV{DS_FALLBACK};\n}m
                or die "brak miejsca na deklarację fontu zapasowego\n";
            s{^(\s*)(\.dsc = &font_dsc)}{$1.fallback = &$ENV{DS_FALLBACK},\n$1$2}m
                or die "brak pola dsc\n";
        }
    ' "$TMP/$name.c"
    mv "$TMP/$name.c" "$OUT/$file"
}

# font <nazwa C> <plik wyjściowy> <grubość Inter> <rozmiar> <font zapasowy albo -> <zakres…>
font() {
    local name="$1" file="$2" weight="$3" size="$4" fallback="$5"
    shift 5
    conv "$name" "$file" "$fallback" --font "$SRC/Inter-$weight.ttf" "$@" --size "$size"
}

# Tekst 20 i 28 px ma ikony o zbliżonej wysokości jako font zapasowy, więc
# DS_ICON_* można wstawiać wprost do napisów; 16 px i zegar bez zapasowego.
font ds_font_16 font_inter_16.c Medium 16 - -r 0x20-0x7E --symbols "$TEXT_SYMBOLS"
font ds_font_20 font_inter_20.c Medium 20 ds_icons_24 -r 0x20-0x7E --symbols "$TEXT_SYMBOLS"
font ds_font_28 font_inter_28.c SemiBold 28 ds_icons_32 -r 0x20-0x7E --symbols "$TEXT_SYMBOLS"
font ds_font_72 font_inter_72.c SemiBold 72 - --symbols "$CLOCK_SYMBOLS"

# --- Font ikon i ds_icons.h -------------------------------------------------

codes=()
brand_codes=()
header="$OUT/ds_icons.h"

# icon_define <nazwa DS_ICON_> <nazwa znaku> <plik .codepoints>: wypisuje #define
# i zwraca kod znaku w zmiennej $hex.
icon_define() {
    local id="$1" glyph="$2" table="$3"
    hex="$(awk -v n="$glyph" '$1 == n { print $2; exit }' "$table")"
    if [[ -z "$hex" ]]; then
        echo "Brak znaku $glyph w $(basename "$table")" >&2
        exit 1
    fi
    # Napis UTF-8 znaku jako sekwencja \x.. w C.
    local utf8
    utf8="$(printf "\\U$(printf '%08x' "0x$hex")" | od -An -tx1 | tr -d ' \n' | sed 's/../\\x&/g')"
    printf '#define DS_ICON_%-15s "%s" /* %s U+%s */\n' "$id" "$utf8" "$glyph" "${hex^^}"
}
{
    echo "/*"
    echo " * Ikony z fontu Material Symbols Rounded i logo marek (ds_icons_24, ds_icons_32)."
    echo " * Plik generowany przez tools/gen-fonts.sh, nie edytować ręcznie."
    echo " */"
    echo "#ifndef DS_ICONS_H"
    echo "#define DS_ICONS_H"
    echo
    for entry in "${ICONS[@]}"; do
        icon_define "${entry%%:*}" "${entry#*:}" "$SRC/$MS_NAME.codepoints"
        codes+=("0x$hex")
    done
    echo
    echo "/* Logo marek (Simple Icons, CC0), w tym samym foncie. */"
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

echo "Gotowe: $OUT"
