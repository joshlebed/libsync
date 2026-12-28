"""Catalog wire conformance. Private fixtures are never needed to exercise these shapes."""

import hashlib
import io
import json
from copy import deepcopy
from uuid import uuid4

import pytest

from libsync.catalog import display_catalog
from libsync.exchange import playlist_key
from libsync.hub import IMPORT_DEVICE, Hub
from libsync.prep import track_digest
from libsync.records import SpotifyChoice, check_transition


def test_shared_identities_preserve_exact_wire_shapes(tmp_path):
    h = Hub(tmp_path)
    body = b"synthetic shared bytes"
    sha = hashlib.sha256(body).hexdigest()
    h.upload(sha, io.BytesIO(body), len(body))
    uid, second, pending, converted = [str(uuid4()) for _ in range(4)]
    path = ["House / Disco", "Café"]
    label = " / ".join(path)
    raw = '{"Comments": "/* Hi */", "Future": "a/b"}'
    record = {
        "attributes": raw,
        "playlists": json.dumps([label]),
        "spotify": "spotify:track:" + "X" * 22,
        "custom": "",
        "mapping": "{ }",
    }
    tracks = {
        uid: dict(name="First.mp3", sha256=sha, tags={**record, "rekordbox_id": "1"}),
        second: dict(name="Second.mp3", sha256=sha, tags={**record, "rekordbox_id": "2"}),
        pending: dict(name="Third.mp3", sha256=sha, tags={"review": "pending", "playlists": "[]"}),
        converted: dict(
            name="Fourth.mp3",
            sha256=sha,
            tags={
                "review": "pending",
                "playlists": "[]",
                "source_name": "Fourth.wav",
                "source_sha256": "a" * 64,
            },
        ),
    }
    imported = dict(
        playlists=[dict(parts=path, path=label, ids=[uid, second, uid])],
        folders=[],
        source_checksums={},
        playlist_mappings=[],
    )
    expected = deepcopy(tracks)
    h.commit({**h.state(), "device": IMPORT_DEVICE, "tracks": tracks}, import_catalog=imported)
    state = Hub(tmp_path).state()
    view = display_catalog(state, imported)
    assert view["playlists"] == imported["playlists"]
    assert state["tracks"] == expected
    assert h.sync({**state, "device": "other"})["revision"] == 1
    assert track_digest(state["tracks"][uid]) == track_digest(expected[uid])
    assert playlist_key(path) == playlist_key(["house / disco", "CAFE\u0301"])
    assert playlist_key(path) != playlist_key(["House", "Disco", "Café"])
    assert h.blob(sha).read_bytes() == body


@pytest.mark.parametrize(
    ("tags", "state"),
    [
        ({}, "unset"),
        ({"spotify": ""}, "cleared"),
        ({"spotify": "libsync:NOT_ON_SPOTIFY"}, "negative"),
        ({"spotify": "uri", "mapping": "broken"}, "uncertain"),
        ({"spotify": "uri", "mapping": '{"Retry auto match (input)":"x"}'}, "uncertain"),
        ({"spotify": "uri"}, "linked"),
    ],
)
def test_spotify_choice_keeps_raw_value(tags, state):
    choice = SpotifyChoice.read(tags)
    assert choice.state == state and choice.value == tags.get("spotify", "")


def test_only_publication_can_bind_a_receipt():
    row = {"state": "review"}
    forged = {"state": "admitted", "uid": "x", "approvedSha": "x"}
    for old, new in ((None, row), (row, forged), (row, {**row, "uid": "forged"}), (forged, row)):
        with pytest.raises(ValueError):
            check_transition(old, new, publishing=False)
