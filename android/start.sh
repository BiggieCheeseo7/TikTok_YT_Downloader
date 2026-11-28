#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
project_dir=$(cd -- "$script_dir/.." && pwd -P)
python="$project_dir/.venv/bin/python"
url=http://127.0.0.1:8765

if [[ ! -x $python ]]; then
    printf 'Run bash "%s/install.sh" to install ClipPocket first.\n' "$script_dir" >&2
    exit 1
fi

open_app() {
    printf 'ClipPocket is ready at %s\n' "$url"
    if command -v termux-open-url >/dev/null 2>&1; then
        termux-open-url "$url" || printf 'Open the address in your browser.\n'
    fi
}

is_ready() {
    "$python" - "$url" <<'PY'
import json
import sys
from urllib.request import ProxyHandler, build_opener

opener = build_opener(ProxyHandler({}))
base_url = sys.argv[1]
try:
    with opener.open(f"{base_url}/api/health", timeout=0.5) as response:
        ready = json.load(response) == {"status": "ok"}
    with opener.open(base_url, timeout=0.5) as response:
        ready = ready and b"<title>ClipPocket</title>" in response.read(16384)
except (OSError, ValueError):
    ready = False
sys.exit(0 if ready else 1)
PY
}

if is_ready; then
    open_app
    exit 0
fi

cd -- "$project_dir"
HOST=127.0.0.1 PORT=8765 "$python" app.py &
server_pid=$!

stop_server() {
    kill "$server_pid" 2>/dev/null || true
    wait "$server_pid" 2>/dev/null || true
}
trap stop_server EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

for ((attempt = 0; attempt < 30; attempt++)); do
    if ! kill -0 "$server_pid" 2>/dev/null; then
        printf 'ClipPocket could not start. Check the error above.\n' >&2
        exit 1
    fi
    if is_ready; then
        printf 'Keep this Termux session open while downloading. Press Ctrl+C to stop.\n'
        open_app
        wait "$server_pid"
        exit
    fi
    sleep 0.25
done

printf 'ClipPocket did not become ready. Check that Python, Node and FFmpeg are installed.\n' >&2
exit 1
