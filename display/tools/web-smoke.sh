#!/usr/bin/env bash
# Smoke test of the web build: a page screenshot in headless Chrome (a separate process
# with a temporary profile; the user's browser is untouched). Result:
# build-web/smoke.png, exit code 0 on success.
#
#   tools/web-smoke.sh                  serves build-web/ through http.server
#                                       on 127.0.0.1 (token "test", no daemon)
#   tools/web-smoke.sh --daemon <url>   the page from <url>/ui/ of a running daemon
#                                       (e.g. http://127.0.0.1:18765); token from
#                                       --token-file <file>, by default
#                                       $ZERKNIJ_CONFIG_DIR/api_token or
#                                       ~/.config/zerknij/api_token
#
# The token does not go into argv: Chrome opens a 0600 file in a temporary profile
# with a redirect (like zerknij ui).
set -euo pipefail

usage() {
    echo "usage: tools/web-smoke.sh [--daemon <url> [--token-file <file>]]" >&2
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
    echo "web-smoke: missing $build/index.html (build web first)" >&2
    exit 1
fi
if [[ -n "$daemon" ]]; then
    if [[ -z "$token_file" ]]; then
        token_file="${ZERKNIJ_CONFIG_DIR:-$HOME/.config/zerknij}/api_token"
    fi
    if [[ ! -r "$token_file" ]]; then
        echo "web-smoke: token file $token_file missing" >&2
        exit 1
    fi
fi

chrome="${DS_CHROME:-google-chrome}"
if ! command -v "$chrome" >/dev/null 2>&1; then
    echo "web-smoke: $chrome not found" >&2
    exit 1
fi

profile="$(mktemp -d "${TMPDIR:-/tmp}/ds-web-smoke.XXXXXX")"
server_pid=""

# Chrome logs to stderr without the token (in --daemon mode the URL contains it).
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
    # A page redirecting to <daemon>/ui/?token=…; Python reads the token
    # from the file (no argv and no environment variables), the page file is 0600.
    # Without a token the daemon answers 401: it is enough that it answers at all.
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$daemon/ui/" || true)"
    if [[ "$code" == "000" || -z "$code" ]]; then
        echo "web-smoke: the daemon does not respond at $daemon" >&2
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
    # A free port from the system (bind to 0), then the server on that port.
    port="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()')"
    python3 -m http.server "$port" --bind 127.0.0.1 --directory "$build" \
        >"$profile/server.log" 2>&1 &
    server_pid=$!

    # Waiting for the server (up to 5 s); a crashed server is an immediate error.
    for _ in $(seq 50); do
        if ! kill -0 "$server_pid" 2>/dev/null; then
            echo "web-smoke: the HTTP server did not start" >&2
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
    echo "web-smoke: Chrome exited with an error" >&2
    show_log "$profile/chrome.log"
    exit 1
}

if [[ ! -s "$shot" ]]; then
    echo "web-smoke: screenshot $shot missing" >&2
    show_log "$profile/chrome.log"
    exit 1
fi

# Second run (the same profile and URL): the DOM after loading. The shell shows
# the error screen with an inline style (`#error` gets display:flex) and hides the canvas
# (display:none); in a good DOM `#error` has no inline style.
dom="$profile/dom.html"
timeout 60 "$chrome" "${chrome_flags[@]}" --dump-dom "$url" \
    >"$dom" 2>"$profile/chrome-dom.log" || {
    echo "web-smoke: Chrome (dump-dom) exited with an error" >&2
    show_log "$profile/chrome-dom.log"
    exit 1
}
# Emscripten minifies the shell, and Chrome serializes attributes in any
# order, so we first cut out the bare tags.
canvas_tag="$(grep -o '<canvas[^>]*id="canvas"[^>]*>' "$dom" | head -n 1 || true)"
error_tag="$(grep -o '<div[^>]*id="error"[^>]*>' "$dom" | head -n 1 || true)"
if [[ -z "$canvas_tag" || -z "$error_tag" ]]; then
    echo "web-smoke: canvas or #error missing from the DOM" >&2
    exit 1
fi
if [[ "$error_tag" =~ display:\ *flex || "$canvas_tag" =~ display:\ *none ]]; then
    echo "web-smoke: error screen visible (Nie można uruchomić ekranu)" >&2
    exit 1
fi

echo "web-smoke: screenshot $shot"
