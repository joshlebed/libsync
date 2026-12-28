#!/bin/sh
# Run in the checked-out repo on the Docker host.
set -eu
store=$1
export LIBSYNC_WEB_HOST="${2:-}"
export LIBSYNC_WEB_OWNER="${3:-}"
if [ -n "$LIBSYNC_WEB_HOST" ]; then
    test -n "$LIBSYNC_WEB_OWNER"
    sudo -n tailscale serve status --json | python3 -c '
import json, os, sys
cfg=json.load(sys.stdin)
host=os.environ["LIBSYNC_WEB_HOST"]
assert host.endswith(":8788") and not cfg.get("AllowFunnel",{}).get(host)
if "8788" in cfg.get("TCP",{}):
    assert cfg["Web"][host]["Handlers"]=={"/":{"Proxy":"http://127.0.0.1:8790"}}
'
fi
test -d "$store/data" && test -f "$store/.env" || exit 1
compose() {
    if [ -f "$store/soulseek/api-key" ]; then
        set -- -f deploy/soulseek.yaml "$@"
    fi
    docker compose -p libsync --env-file "$store/.env" -f deploy/compose.yaml "$@"
}
compose config -q
if [ -f "$store/soulseek/api-key" ]; then
    test ! -L "$store/data/intake"
    test -d "$store/data/intake" || mkdir -m 700 "$store/data/intake"
fi
compose up --build -d --wait
compose exec -T hub python -B - <<'PY'
import json
import os
import time
from urllib.request import Request, urlopen
from shutil import which

request = Request("http://127.0.0.1:8787/history",
                  headers={"Authorization": "Bearer " + os.environ["LIBSYNC_HUB_TOKEN"]})
for attempt in range(15):
    try:
        with urlopen(request, timeout=4) as response:
            history = json.load(response)
        assert isinstance(history, list)
        print(f"✓ libsync authenticated · {len(history)} revisions")
        break
    except OSError:
        if attempt == 14:
            raise
        time.sleep(1)

assert which("ffmpeg")
if inbox := os.environ.get("LIBSYNC_INBOX"):
    assert os.statvfs(inbox).f_flag & os.ST_RDONLY
if host := os.environ.get("LIBSYNC_WEB_HOST"):
    check = Request("http://127.0.0.1:8790/stage/status",
                    headers={"Host": host, "Tailscale-User-Login": os.environ["LIBSYNC_WEB_OWNER"]})
    with urlopen(check, timeout=10) as response:
        assert isinstance(json.load(response)["items"], list)
    print("✓ staging available · FFmpeg installed")
    check = Request("http://127.0.0.1:8790/library-state",
                    headers={"Host": host, "Tailscale-User-Login": os.environ["LIBSYNC_WEB_OWNER"]})
    with urlopen(check, timeout=10) as response:
        page = response.read()
        assert b"Library State" in page and b"Reconcile fields" in page
    check = Request("http://127.0.0.1:8790/reconcile", data=b'{"action":"list"}',
                    headers={"Host": host, "Origin": "https://" + host, "X-libsync": "1",
                             "Content-Type": "application/json",
                             "Tailscale-User-Login": os.environ["LIBSYNC_WEB_OWNER"]})
    with urlopen(check, timeout=10) as response:
        assert isinstance(json.load(response)["plans"], list)
    print("✓ Library State available · decision history readable")
PY
if [ -f "$store/soulseek/api-key" ]; then
    compose exec -T cleanup python -B - <<'PY'
import os

assert os.statvfs("/data/blobs").f_flag & os.ST_RDONLY
assert os.access("/data/intake", os.W_OK) and os.access("/inbox", os.W_OK)
print("✓ gateway inbox and cleanup worker library mounts are read-only")
PY
fi

if [ -n "$LIBSYNC_WEB_HOST" ]; then
    sudo -n tailscale serve --bg --https=8788 http://127.0.0.1:8790
    sudo -n tailscale serve status | grep -F "https://$LIBSYNC_WEB_HOST (tailnet only)"
    test "$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8790/)" = 403
fi
