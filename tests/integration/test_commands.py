"""The hub owns saved history. Clients only propose directions and confirm previews."""

import hashlib
import io
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from libsync import commands
from libsync.catalog import edit
from libsync.hub import Hub, Problem
from libsync.staging import Staging


@pytest.fixture(params=["sqlite", "postgres"])
def store(tmp_path, request):
    def init(dsn=None):
        hub = Hub(tmp_path, dsn)
        data = b"placeholder"
        sha = hashlib.sha256(data).hexdigest()
        hub.upload(sha, io.BytesIO(data), len(data))
        a, b = str(uuid4()), str(uuid4())
        tracks = {
            a: dict(name="a.mp3", sha256=sha, tags={"comments": "/* disco / House */"}),
            b: dict(name="b.mp3", sha256=sha, tags={"review": "pending", "rating": "0"}),
        }
        hub.commit({**hub.state(), "tracks": tracks, "device": "seed"})
        return hub, a, b

    if request.param == "sqlite":
        yield init()
    else:
        if not os.getenv("LIBSYNC_PG_BIN"):
            pytest.skip("requires disposable postgres")
        from test_sync_browser import cluster

        with cluster() as dsn:
            yield init(dsn)


def preview(hub, direction="undo"):
    return edit(hub, dict(revision=hub.state()["revision"], direction=direction))


def confirmation(plan):
    return dict(revision=plan["revision"], direction=plan["direction"], confirm=plan["token"])


def reverse(hub, direction="undo"):
    return edit(hub, confirmation(preview(hub, direction)))["revision"]


def test_shared_stack_reopen_exact_values_and_branch(store):
    h, a, b = store
    before = h.state()
    edit(h, dict(revision=1, ids=[a, b], changes={"add_labels": "Warm", "genre": "Jazz"}))
    batch = h.state()
    other = Hub(h.root, h.dsn)
    edit(other, dict(revision=2, patches={a: {"rating": "5"}, b: {"rating": "4"}}))
    edit(h, dict(revision=3, ids=[b], changes={"review": "approved"}))
    assert commands.history(other)[0]["commands"]["undo"]["target"] == 4
    assert reverse(other) == 5
    assert reverse(h) == 6 and h.state()["tracks"] == batch["tracks"]
    plan = preview(other)
    assert [c["fields"]["labels"] for c in plan["changes"]] == [
        ["disco, House, Warm", "disco, House"],
        ["Warm", ""],
    ]
    assert h.state()["revision"] == 6
    assert reverse(h) == 7
    assert h.state()["tracks"] == before["tracks"]
    assert h.state(2) == batch
    assert reverse(Hub(h.root, h.dsn), "redo") == 8
    assert h.state()["tracks"] == batch["tracks"]
    edit(h, dict(revision=8, ids=[a], changes={"genre": "Jazz"}))
    assert reverse(other, "redo") == 9
    edit(h, dict(revision=9, ids=[a], changes={"comments": "new branch"}))
    with pytest.raises(Problem):
        preview(h, "redo")
    assert reverse(h) == 11 and h.state()["tracks"] == h.state(3)["tracks"]


def test_revision_barriers_and_bad_requests(store):
    h, a, b = store
    edit(h, dict(revision=1, ids=[b], changes={"review": "dismissed"}))
    old = confirmation(preview(h))
    for bad in (
        dict(direction="undo", revision=True),
        {**old, "tracks": {}},
        {**old, "direction": "restore"},
        {**old, "confirm": None},
    ):
        with pytest.raises(ValueError):
            edit(h, bad)
    with pytest.raises(Problem):
        edit(h, {**old, "confirm": "invented"})
    assert h.state()["revision"] == 2
    assert reverse(h) == 3
    assert reverse(h, "redo") == 4
    with pytest.raises(Problem):
        edit(h, old)
    state = h.state()
    state["tracks"][a]["tags"]["rating"] = "4"
    h.sync({**state, "device": "Edit tags"})
    assert not commands.history(h)[0]["commands"]
    with pytest.raises(Problem):
        preview(h)
    edit(h, dict(revision=5, ids=[a], changes={"genre": "Techno"}))
    assert reverse(h) == 7
    assert h.state()["tracks"] == state["tracks"]
    with pytest.raises(Problem):
        preview(h)


def test_concurrent_confirm_is_applied_exactly_once(store):
    h, a, _ = store
    edit(h, dict(revision=1, ids=[a], changes={"comments": "updated"}))
    request = confirmation(preview(h))
    other = Hub(h.root, h.dsn)

    def confirm(client):
        try:
            return edit(client, request)["revision"]
        except Problem as error:
            return error.status

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(confirm, (h, other))) == [3, 409]
    assert h.state()["tracks"] == h.state(1)["tracks"]


def test_filing_and_atomic_failure(store, monkeypatch):
    h, a, _ = store
    s = Staging(h)
    plan = s.filing(1, [dict(uid=a, playlists=[["Sets", "Night"]], labels="Set")])
    s.file_batch(plan["token"])
    saved = h.state()
    change = preview(h)["changes"][0]
    assert change["fields"]["playlists"] == [["Sets / Night"], []]

    def fail(*args):
        raise RuntimeError("interrupted")

    with monkeypatch.context() as m:
        m.setattr(commands, "_journal", fail)
        with pytest.raises(RuntimeError):
            reverse(h)
        with pytest.raises(RuntimeError):
            edit(h, dict(revision=2, ids=[a], changes={"rating": "4"}))
    assert h.state() == saved
    assert reverse(h) == 3
    assert h.state()["tracks"] == h.state(1)["tracks"]
    assert reverse(h, "redo") == 4
    assert h.state()["tracks"] == saved["tracks"]
    bad = h.state()
    bad["tracks"][a]["name"] = "forbidden.mp3"
    with pytest.raises(ValueError):
        commands.record(h, bad, "edit")
    assert h.state()["revision"] == 4
