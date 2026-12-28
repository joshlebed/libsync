"""Exercise the owner gateway with synthetic peers, no external account or files."""

import threading
import time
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
        self.position = 61
        self.data = {
            "id": self.search_id,
            "isComplete": True,
            "searchText": "Test Artist Test Track",
            "startedAt": "2026-01-01T10:30:00Z",
            "responses": [
                dict(
                    username="backlog",
                    hasFreeUploadSlot=True,
                    uploadSpeed=9620830,
                    queueLength=3137,
                    files=[audio("Backlog.mp3")],
                ),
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
                    queueLength=0,
                    files=[audio("Slow.mp3", 315), audio("Low.mp3", 314), audio("Lossless.flac")],
                ),
                dict(
                    username="fast peer",
                    hasFreeUploadSlot=True,
                    uploadSpeed=2000000,
                    queueLength=0,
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
        if path.endswith("/position"):
            assert path == f"transfers/downloads/fast%20peer/{self.queue[0]['id']}/position"
            return self.position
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
        assert len(rows) == 7
        assert rows[0]["free"] and rows[0]["queue"] == 3137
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


def test_missing_queue_is_not_an_empty_queue():
    worker = Fixture()
    peer = worker.data["responses"][0]
    del peer["queueLength"]
    assert next(offers(worker.data))["queue"] is None
    for value in (-1, "0", None, False):
        peer["queueLength"] = value
        assert next(offers(worker.data))["queue"] is None
    peer["queueLength"] = 0
    assert next(offers(worker.data))["queue"] == 0


def test_queue_check_nonblocking_shared_and_throttled(monkeypatch):
    worker = Fixture()
    item = dict(
        id=str(uuid4()),
        filename="share\\Waiting.mp3",
        size=1234,
        state="Queued, Remotely",
        requestedAt="2026-01-01T10:31:00Z",
    )
    worker.queue.append(item)
    started, release = threading.Event(), threading.Event()
    calls = []
    request = worker.request

    def slow(path, *args, **kwargs):
        if path.endswith("/position"):
            calls.append(path)
            started.set()
            assert release.wait(3)
            if len(calls) == 2:
                raise Problem(503, "Peer disconnected")
        return request(path, *args, **kwargs)

    monkeypatch.setattr(worker, "request", slow)

    def current():
        return worker.status()["downloads"][0]

    def settled():
        until = time.monotonic() + 2
        while (row := current()).get("checking"):
            assert time.monotonic() < until
            time.sleep(0.01)
        return row

    assert current()["checking"]
    assert started.wait(1)
    assert current()["checking"] and len(calls) == 1
    release.set()
    assert settled()["queue"] == 61
    assert current()["confirmed"] and len(calls) == 1
    item["placeInQueue"] = 61
    worker.positions.clear()  # simulate the next refresh interval
    assert current()["checking"]
    stale = settled()
    assert stale["queue"] == 61 and not stale["confirmed"]
    assert len(calls) == 2
    for state in ("InProgress", "Queued, Locally", "Completed, Succeeded"):
        item["state"] = state
        assert current()["queue"] is None
        assert not worker.positions and not worker.checking
    assert len(calls) == 2


def test_no_worker_or_peer_injection(tmp_path):
    with gateway(Hub(tmp_path), None) as url:
        assert requests.get(url + "/soulseek/status", headers=HEADERS).status_code == 503
    worker = Fixture()
    worker.data["responses"][2]["username"] = "../else"
    assert not any(row["user"] == "../else" for row in offers(worker.data))
    with pytest.raises(Problem):
        worker.search(" ")


def test_download_receipt_survives_deduplicated_transfer(tmp_path):
    from libsync.staging import Staging

    worker = Fixture()
    hub = Hub(tmp_path / "hub")
    stage = Staging(hub)
    folder = tmp_path / "inbox"
    folder.mkdir()
    for i in (1, 2):
        path = folder / f"fixture{i}.mp3"
        path.write_bytes(b"fixture")
        worker.queue.append(
            dict(
                filename=path.name,
                id=str(uuid4()),
                state="Completed, Succeeded",
                bytesTransferred=7,
                size=7,
                requestedAt="2026-01-01T10:31:00Z",
                endedAt="2026-01-01T10:32:00Z",
            )
        )
    assert stage.discover(worker, folder) == 2
    assert stage.discover(worker, folder) == 0
    (row,) = stage.status()["items"]
    worker.queue.append(dict(worker.queue[0], id=str(uuid4())))
    with gateway(hub, worker) as url:
        downloads = requests.get(url + "/soulseek/status", headers=HEADERS).json()["downloads"]
        assert [item["receipt"] for item in downloads] == [
            {"id": row["id"], "state": "waiting"},
            {"id": row["id"], "state": "waiting"},
            None,
        ]


@pytest.mark.parametrize("count", [1, 2])
def test_spotify_hint_requires_one_new_transfer(tmp_path, count):
    from libsync.staging import Staging

    class ReceiptFixture(Fixture):
        def request(self, path, body=None, method=None):
            result = super().request(path, body, method)
            if path == "transfers/downloads/fast%20peer":
                if count == 2:
                    self.queue.append(dict(self.queue[0], id=str(uuid4())))
                return {"enqueued": count}
            return result

    hub = Hub(tmp_path)
    worker = ReceiptFixture()
    uri = "spotify:track:" + "a" * 22
    choices = worker.results(worker.search_id)["files"]
    key = next(x["key"] for x in choices if x["name"] == "Fast.mp3")
    with gateway(hub, worker) as url:

        def assign(value):
            return requests.post(
                url + "/soulseek/download",
                headers=HEADERS,
                json={"id": worker.search_id, "key": key, "spotify": value},
            )

        assert assign("invalid").status_code == 400 and not worker.queue
        response = assign(uri)
        assert response.status_code == 202 and response.json()["queued"]
        assert response.json()["matchSaved"] == (count == 1)
        with hub.snapshot() as db:
            saved = Staging(hub)._hints(db)
        assert saved == ({worker.queue[0]["id"]: uri} if count == 1 else {})
        assert all(uri not in str(call) for call in worker.calls)
