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


def playlist(hub, op, parts, **options):
    state = hub.state()
    body = dict(revision=state["revision"], playlist=dict(op=op, parts=parts, **options))
    plan = edit(hub, body)
    assert plan["changes"] and state == hub.state()
    assert edit(hub, {**body, "confirm": plan["token"]})["revision"] == state["revision"] + 1
    with pytest.raises(Problem, match="changed"):
        edit(hub, {**body, "confirm": plan["token"]})
    return hub.state()


def test_shared_playlist_lifecycle(store, tmp_path):
    from libsync.hub import backup_states
    from libsync.projection import display_catalog

    h, a, b = store
    edit(h, dict(revision=1, ids=[b], changes=dict(review="approved")))
    start = h.state()
    with pytest.raises(Problem, match="reserved"):
        playlist(h, "create", ["Import"])
    playlist(h, "folder", ["Sets"])
    path = ["Sets", "Warm / Early"]
    playlist(h, "create", path)
    with pytest.raises(Problem, match="in use"):
        playlist(h, "create", ["Sets", "WARM / Early"])
    playlist(h, "add", path, ids=[a])
    with pytest.raises(Problem, match="already"):
        playlist(h, "add", path, ids=[a])
    playlist(h, "add", path, ids=[a, b])
    moved = playlist(h, "move", path, ids=[b], position=1)
    assert display_catalog(moved, {})["playlists"][0]["ids"] == [b, a]
    playlist(h, "duplicate", path, to=["Copy"])
    playlist(h, "remove", path, ids=[b])
    # Removing the first row does not make every later row a replacement.
    assert preview(h)["changes"][0]["fields"] == {
        "Playlist": ["1 track", "2 tracks"],
        "#1": [None, "b.mp3"],
    }
    playlist(h, "rename", path, to=["Opening"])
    playlist(h, "delete", ["Sets"])
    end = playlist(h, "delete", ["Copy"])
    assert display_catalog(end, {})["playlists"] == [
        dict(path="Opening", parts=["Opening"], ids=[a])
    ]
    assert end["tracks"][b]["tags"]["filing"] == "[]"
    assert end["tracks"][b]["sha256"] == start["tracks"][b]["sha256"]
    archive = tmp_path / "playlists.gz"
    with archive.open("wb") as f:
        h.backup(f)
    restored = list(backup_states(archive))
    assert restored[-1]["layout"] == end["layout"]
    for _ in range(10):
        reverse(h)
    assert h.state() == {**start, "revision": h.state()["revision"]}
    for _ in range(10):
        reverse(h, "redo")
    assert h.state() == {**end, "revision": h.state()["revision"]}


def test_smart_playlist_and_guards(store):
    from libsync.projection import display_catalog, display_tracks
    from libsync.smart import members

    h, a, b = store
    rule = dict(match="all", conditions=[dict(field="labels", op="is", value="HOUSE")])
    # Old archives remain readable. New definitions must map to the native editor.
    assert members(rule, display_tracks(h.state())) == [a]
    with pytest.raises(Problem):
        playlist(h, "smart", ["Legacy"], rule=rule)
    rule = dict(match="all", conditions=[dict(field="comments", op="contains", value="HOUSE")])
    state = playlist(h, "smart", ["New"], rule=rule)
    assert display_catalog(state, {})["smart"][0]["ids"] == [a]
    with pytest.raises(Problem):
        h.sync({**state, "device": "custom", "layout": {}})
    with pytest.raises(Problem):
        playlist(h, "add", ["New"], ids=[a])
    with pytest.raises(Problem):
        playlist(h, "create", ["Bad"], ids=[b])
    with pytest.raises(Problem):
        playlist(h, "rules", ["New"], rule=dict(match="all", conditions=[]))
    with pytest.raises(Problem):
        playlist(h, "folder", ["\n"])
    bad = dict(
        revision=state["revision"], playlist=dict(op="delete", parts=["New"]), confirm="wrong"
    )
    with pytest.raises(Problem):
        edit(h, bad)
    assert h.state() == state
    rule["conditions"].append(dict(field="genre", op="is", value="House"))
    new = playlist(h, "rules", ["New"], rule=rule)
    assert not display_catalog(new, {})["smart"][0]["ids"]
    edit(h, dict(revision=new["revision"], ids=[a], changes=dict(genre="House")))
    assert display_catalog(h.state(), {})["smart"][0]["ids"] == [a]
    assert "filing" not in h.state()["tracks"][a]["tags"]


def test_rule_refresh_protects_imports_and_reverses_the_whole_batch(store, monkeypatch):
    import json

    from libsync.playlists import layout
    from libsync.spotify_compare import LEGACY_NAME, REMOTE_ID

    h, a, b = store
    monkeypatch.setenv("LIBSYNC_EXTENDED_RULES", "1")
    original = h.state()
    index = h.root / "catalog.json"
    index.write_text(
        json.dumps(
            dict(
                playlists=[
                    dict(path="Club", parts=["Club"], ids=[a]),
                    dict(path="Linked", parts=["Linked"], ids=[b]),
                ],
                playlist_mappings=[{LEGACY_NAME: "Linked", REMOTE_ID: "x" * 22}],
            )
        )
    )
    rule = dict(match="all", conditions=[dict(field="year", op="gt", value="2000")])
    adopt = dict(op="adopt", parts=["Club"], rule=rule)
    create = dict(op="smart", parts=["Fresh"], rule=rule)
    with pytest.raises(Problem, match="linked"):
        playlist(h, "refresh", [], items=[create, {**adopt, "parts": ["Linked"]}])
    assert h.state() == original
    changed = playlist(h, "refresh", [], items=[create, adopt])
    assert [p["parts"] for p in changed["layout"]["smart"]] == [["Fresh"], ["Club"]]
    assert changed["layout"]["playlists"][0]["source"] == ["Linked"]
    reverse(h)
    assert layout(h, h.state()) == layout(h, original)
    assert h.state()["tracks"] == original["tracks"]
    playlist(h, "remove", ["Club"], ids=[a])
    with pytest.raises(Problem, match="edited"):
        playlist(h, "refresh", [], items=[adopt])
