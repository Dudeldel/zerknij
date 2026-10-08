#!/usr/bin/env bash
# Test dymny budowania web: zrzut strony w Chrome headless (osobny proces
# z tymczasowym profilem; przeglądarka użytkownika nietknięta). Wynik:
# build-web/smoke.png, kod 0 przy powodzeniu.
#
#   tools/web-smoke.sh                  serwuje build-web/ przez http.server
#                                       na 127.0.0.1 (token "test", bez daemona)
#   tools/web-smoke.sh --daemon <url>   strona z <url>/ui/ działającego daemona
#                                       (np. http://127.0.0.1:18765); token z
#                                       --token-file <plik>, domyślnie
#                                       $DESKSTATION_CONFIG_DIR/api_token albo
#                                       ~/.config/deskstation/api_token
#
# Token nie trafia do argv: Chrome otwiera plik 0600 w tymczasowym profilu
# z przekierowaniem (jak deskstation ui).
set -euo pipefail

usage() {
    echo "użycie: tools/web-smoke.sh [--daemon <url> [--token-file <plik>]]" >&2
    exit 2
}

daemon=""
token_file=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --daemon)
            [[ $# -ge 2 ]] || usage
            daemon="${2%/}"
            shift 2
            ;;
        --token-file)
            [[ $# -ge 2 ]] || usage
            token_file="$2"
            shift 2
            ;;
        *) usage ;;
    esac
done
if [[ -n "$token_file" && -z "$daemon" ]]; then
    usage
fi

root="$(cd "$(dirname "$0")/.." && pwd)"
build="$root/build-web"
shot="$build/smoke.png"

if [[ -z "$daemon" && ! -f "$build/index.html" ]]; then
    echo "web-smoke: brak $build/index.html (najpierw zbuduj web)" >&2
    exit 1
fi
if [[ -n "$daemon" ]]; then
    if [[ -z "$token_file" ]]; then
        token_file="${DESKSTATION_CONFIG_DIR:-$HOME/.config/deskstation}/api_token"
    fi
    if [[ ! -r "$token_file" ]]; then
        echo "web-smoke: brak pliku tokenu $token_file" >&2
        exit 1
    fi
fi

chrome="${DS_CHROME:-google-chrome}"
if ! command -v "$chrome" >/dev/null 2>&1; then
    echo "web-smoke: brak $chrome" >&2
    exit 1
fi

profile="$(mktemp -d "${TMPDIR:-/tmp}/ds-web-smoke.XXXXXX")"
server_pid=""

# Logi Chrome na stderr bez tokenu (w trybie --daemon adres go zawiera).
show_log() {
    sed -E 's/token=[^&" ]*/token=***/g' "$1" >&2
}

cleanup() {
    if [[ -n "$server_pid" ]]; then
        kill "$server_pid" 2>/dev/null || true
        wait "$server_pid" 2>/dev/null || true
    fi
    rm -rf "$profile"
}
trap cleanup EXIT

if [[ -n "$daemon" ]]; then
    # Strona z przekierowaniem na <daemon>/ui/?token=…; token czyta Python
    # z pliku (bez argv i bez zmiennych środowiska), plik strony ma 0600.
    # Bez tokenu daemon odpowiada 401: wystarczy, że odpowiada w ogóle.
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$daemon/ui/" || true)"
    if [[ "$code" == "000" || -z "$code" ]]; then
        echo "web-smoke: daemon nie odpowiada pod $daemon" >&2
        exit 1
    fi
    start="$profile/ui-start.html"
    (umask 077 && python3 - "$token_file" "$daemon" "$start" <<'PY'
import sys
from pathlib import Path
from urllib.parse import quote

token = Path(sys.argv[1]).read_text().strip()
url = f"{sys.argv[2]}/ui/?token={quote(token, safe='')}"
Path(sys.argv[3]).write_text(f'<script>location.replace("{url}")</script>\n')
PY
    )
    url="file://$start"
else
    # Wolny port od systemu (bind na 0), potem serwer na tym porcie.
    port="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()')"
    python3 -m http.server "$port" --bind 127.0.0.1 --directory "$build" \
        >"$profile/server.log" 2>&1 &
    server_pid=$!

    # Czekanie na serwer (do 5 s); padnięty serwer to od razu błąd.
    for _ in $(seq 50); do
        if ! kill -0 "$server_pid" 2>/dev/null; then
            echo "web-smoke: serwer HTTP nie wystartował" >&2
            cat "$profile/server.log" >&2
            exit 1
        fi
        if python3 -c "import socket,sys; s=socket.socket(); sys.exit(s.connect_ex(('127.0.0.1', $port)))" 2>/dev/null; then
            break
        fi
        sleep 0.1
    done

    url="http://127.0.0.1:$port/index.html?token=test"
fi

rm -f "$shot"
chrome_flags=(--headless=new --user-data-dir="$profile/chrome"
    --no-first-run --no-default-browser-check --disable-extensions
    --hide-scrollbars --window-size=800,480 --virtual-time-budget=5000)

timeout 60 "$chrome" "${chrome_flags[@]}" --screenshot="$shot" "$url" \
    >"$profile/chrome.log" 2>&1 || {
    echo "web-smoke: Chrome zakończył się błędem" >&2
    show_log "$profile/chrome.log"
    exit 1
}

if [[ ! -s "$shot" ]]; then
    echo "web-smoke: brak zrzutu $shot" >&2
    show_log "$profile/chrome.log"
    exit 1
fi

# Drugi przebieg (ten sam profil i adres): DOM po załadowaniu. Shell pokazuje
# ekran błędu stylem inline (`#error` dostaje display:flex), a płótno chowa
# (display:none); w dobrym DOM-ie `#error` nie ma stylu inline.
dom="$profile/dom.html"
timeout 60 "$chrome" "${chrome_flags[@]}" --dump-dom "$url" \
    >"$dom" 2>"$profile/chrome-dom.log" || {
    echo "web-smoke: Chrome (dump-dom) zakończył się błędem" >&2
    show_log "$profile/chrome-dom.log"
    exit 1
}
# Emscripten minifuje shell, a Chrome serializuje atrybuty w dowolnej
# kolejności, więc najpierw wycinamy same znaczniki.
canvas_tag="$(grep -o '<canvas[^>]*id="canvas"[^>]*>' "$dom" | head -n 1 || true)"
error_tag="$(grep -o '<div[^>]*id="error"[^>]*>' "$dom" | head -n 1 || true)"
if [[ -z "$canvas_tag" || -z "$error_tag" ]]; then
    echo "web-smoke: brak płótna albo #error w DOM" >&2
    exit 1
fi
if [[ "$error_tag" =~ display:\ *flex || "$canvas_tag" =~ display:\ *none ]]; then
    echo "web-smoke: ekran błędu widoczny (Nie można uruchomić ekranu)" >&2
    exit 1
fi

echo "web-smoke: zrzut $shot"
