#!/bin/bash
# The per-user LaunchAgent owns the helper and its SSH connection.
set -eu
umask 077
cd "$HOME/.local/share/libsync"
if [[ "${1:-}" = --serve ]]; then
    export PYTHONPATH="$PWD/src"
    exec venv/bin/python -B -m libsync.companion
fi
domain="gui/$(id -u)"
label=org.libsync.companion
if ! launchctl print "$domain/$label" >/dev/null 2>&1; then
    launchctl bootstrap "$domain" "$HOME/Library/LaunchAgents/$label.plist"
fi
url=http://127.0.0.1:8788/
for ((i=0; i<40; i++)); do
    if curl -fsS --noproxy '*' --max-time 1 "${url}api/device" 2>/dev/null | grep -q '"online"'; then
        exec open "$url"
    fi
    sleep 0.15
done
echo "Mac helper unavailable. Opening the hosted library." >&2
exec open "$(cat web-origin)/"
