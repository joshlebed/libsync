"""Exercise the owner gateway with synthetic peers, no external account or files."""

import threading
from contextlib import contextmanager
from uuid import uuid4

import pytest
import requests

from libsync.catalog import browser_server
from libsync.hub import Hub, Problem
from libsync.soulseek_web import Soulseek, offers

HOST = "library.invalid:8788"
ORIGIN = "https://" + HOST
HEADERS = {"Host": HOST, "Tailscale-User-Login": "owner", "Origin": ORIGIN, "X-libsync": "1"}


def audio(name, rate=320):
    return dict(filename="share\\" + name, size=8400000, bitRate=rate, length=241)


class Fixture(Soulseek):
    def __init__(self):
        super().__init__("never-visible")
        self.search_id = str(uuid4())
        self.calls = []
        self.queue = []
        self.data = {
            "id": self.search_id,
            "isComplete": True,
            "searchText": "Test Artist Test Track",
            "startedAt": "2026-01-01T10:30:00Z",
            "responses": [
                dict(
                    username="busy",
                    hasFreeUploadSlot=False,
                    uploadSpeed=9000000,
                    queueLength=8,
                    files=[audio("Busy.mp3")],
                ),
                dict(
                    username="slow",
                    hasFreeUploadSlot=True,
                    uploadSpeed=555,
                    files=[audio("Slow.mp3", 315), audio("Low.mp3", 314), audio("Lossless.flac")],
                ),
                dict(
                    username="fast peer",
                    hasFreeUploadSlot=True,
                    uploadSpeed=2000000,
                    files=[
                        audio("Fast.mp3"),
                        audio("Fast.mp3"),
                        audio("bad.exe"),
                        audio("..\\traversal.mp3"),
                    ],
                    lockedFiles=[audio("Private.mp3")],
                ),
            ],
        }

    def request(self, path, body=None, method=None):
        self.calls.append((path, body, method))
        if path == "application":
            return {"server": {"isLoggedIn": True, "username": "never-visible"}}
        if path == "searches":
            if body:
                assert body["searchTimeout"] == 5000 and body["fileLimit"] == 10000
            return self.data if body else [self.data]
        if path == f"searches/{self.search_id}?includeResponses=true":
            return self.data
        if path == "transfers/downloads":
            return [{"username": "fast peer", "directories": [{"files": self.queue}]}]
        if path == "transfers/downloads/fast%20peer":
            assert body == [{"filename": "share\\Fast.mp3", "size": 8400000}]
            self.queue.append(
                dict(
                    **body[0],
                    id=str(uuid4()),
                    state="InProgress",
                    bytesTransferred=4200000,
                    requestedAt="2026-01-01T10:31:00Z",
                )
            )
            return {"enqueued": self.queue}
        if method == "DELETE" and path == "transfers/downloads/fast%20peer/" + self.queue[0]["id"]:
            self.queue.clear()
            return {}
        raise AssertionError(path)


@contextmanager
def gateway(hub, worker):
    with browser_server(hub, HOST, "owner", soulseek=worker) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()


def test_gateway_owner_and_selection(tmp_path):
    hub = Hub(tmp_path)
    worker = Fixture()
    before = hub.state()
    with gateway(hub, worker) as url:
        root = url + "/soulseek/"
        assert requests.get(root + "status").status_code == 403
        assert (
            requests.post(
                root + "search", headers={**HEADERS, "Origin": "https://else.invalid"}, json={}
            ).status_code
            == 403
        )
        assert (
            requests.post(
                root + "search", headers={**HEADERS, "X-libsync": "0"}, json={}
            ).status_code
            == 403
        )
        assert requests.get(root + "results/no-id", headers=HEADERS).status_code == 400
        assert not worker.calls

        def post(path, **data):
            return requests.post(root + path, headers=HEADERS, json=data)

        def status():
            response = requests.get(root + "status", headers=HEADERS)
            assert "never-visible" not in response.text
            return response.json()

        assert status()["online"]
        sid = post("search", query="Test Artist Test Track").json()["id"]
        assert post("search", query="Test Artist Test Track").json()["id"] == sid
        assert post("search", query="another").status_code == 429
        rows = requests.get(root + "results/" + sid, headers=HEADERS).json()["files"]
        assert len(rows) == 6
        assert post("download", id=sid, key=rows[-1]["key"]).status_code == 409
        assert post("download", id=sid, key="fake", filename="fake.mp3").status_code == 409
        assert not worker.queue
        key = next(x["key"] for x in rows if x["name"] == "Fast.mp3")
        assert post("download", id=sid, key=key).status_code == 202
        assert post("download", id=sid, key=key).status_code == 409
        transfer = status()["downloads"][0]
        assert transfer["bytes"] == 4200000
        assert post("cancel", id=transfer["id"]).ok and not worker.queue
        assert post("cancel", id=transfer["id"]).status_code == 409
    assert hub.state() == before


def test_no_worker_or_peer_injection(tmp_path):
    with gateway(Hub(tmp_path), None) as url:
        assert requests.get(url + "/soulseek/status", headers=HEADERS).status_code == 503
    worker = Fixture()
    worker.data["responses"][2]["username"] = "../else"
    assert not any(row["user"] == "../else" for row in offers(worker.data))
    with pytest.raises(Problem):
        worker.search(" ")
