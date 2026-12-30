"""Synthetic XML from two libraries on different filesystems."""

import hashlib
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from uuid import uuid4

import pytest

from libsync.exchange import INBOX, inspect, library_index, observation_diff, package, parse_export
from libsync.hub import Hub, backup_states


def selection(tmp_path):
    tracks = {}
    music = tmp_path / "DJ #1"
    music.mkdir()
    for n in range(2):
        uid = str(uuid4())
        name = f"01 – Café & % {n}.mp3"
        b = bytes([n + 1]) * 50
        (music / name).write_bytes(b)
        tracks[uid] = {
            "name": name,
            "sha256": hashlib.sha256(b).hexdigest(),
            "tags": {
                "title": f"Track {n}",
                "filing": json.dumps([INBOX, ["sets", "night"]]),
                "admitted": str(n),
            },
        }
    return dict(hub=str(uuid4()), revision=2, tracks=tracks), music


def test_idempotent_batch_and_native_work(tmp_path):
    state, music = selection(tmp_path)
    ids = list(state["tracks"])

    def build(src=None):
        return package(state, music, ids, tmp_path / "batches", baseline=src)

    a = build()
    p = Path(a["directory"])
    xml = (p / "libsync.xml").read_bytes()
    assert b"%23" in xml and b"%25" in xml
    parsed = parse_export(xml)
    assert len(parsed["paths"]) == 2
    assert (p / "batch-01.m3u8").read_text().splitlines()[1:] == [
        str(music / v["name"]) for v in state["tracks"].values()
    ]
    assert build(xml)["playlists"] == []
    assert build(xml)["new"] == []
    tree = ET.fromstring(xml)
    player = tree.find(".//COLLECTION/TRACK")
    ET.SubElement(player, "POSITION_MARK", Type="4", Num="7", Start="23.5", End="25.5")
    ET.SubElement(player, "TEMPO", Inizio="0", Bpm="120")
    native = ET.tostring(tree)
    r = inspect(state, music, ids, native)
    assert r["tracks"][ids[0]]["late"] == ["H"]
    assert r["tracks"][ids[0]]["loops"] == 1
    assert observation_diff(parsed, parse_export(native))["changed"] == [
        {"id": "1", "fields": ["tempo", "cues"]}
    ]
    state["tracks"][ids[0]]["tags"]["filing"] = json.dumps([["sets", "night"]])
    assert build(native)["manual_removal_review"] == [{"track": ids[0], "playlist": INBOX}]
    (music / state["tracks"][ids[0]]["name"]).write_bytes(b"changed")
    review = inspect(state, music, ids, native)["tracks"]
    assert "changed MP3" in review[ids[0]]["state"]
    assert review[ids[1]]["state"] == "present"
    with pytest.raises(ValueError, match="changed audio"):
        build()


def test_receipts_survive_catalog_restore(tmp_path):
    state, music = selection(tmp_path)
    hub = Hub(tmp_path / "hub")
    for t in state["tracks"].values():
        path = music / t["name"]
        with path.open("rb") as stream:
            hub.upload(t["sha256"], stream, path.stat().st_size)
    live = hub.commit({**hub.state(), "tracks": state["tracks"], "device": "stage"})
    path = tmp_path / "backup"
    with path.open("wb") as f:
        hub.backup(f)
    saved = list(backup_states(path))[-1]
    assert library_index(live, {}) == library_index(saved, {})
    assert library_index(saved, {})["playlists"][0]["ids"] == list(state["tracks"])


def test_reject_invalid_exports(tmp_path):
    state, music = selection(tmp_path)
    p = package(state, music, list(state["tracks"]), tmp_path / "out")
    xml = (Path(p["directory"]) / "libsync.xml").read_bytes()
    for invalid in (
        b"<!DOCTYPE ROOT>" + xml,
        xml[:-100],
        xml.replace(b'Key="1"', b'Key="99"'),
        xml.replace(b'TrackID="2"', b'TrackID="1"'),
    ):
        with pytest.raises(ValueError):
            parse_export(invalid)


def test_local_playlist_checks_full_order_and_bytes(tmp_path):
    from libsync.exchange import local_playlist

    state, music = selection(tmp_path)
    a, b = state["tracks"]
    state.update(playlists=[], smart=[dict(parts=["Live"], ids=[b, a, b])])
    paths = local_playlist(state, music, ["Live"])["paths"]
    assert [Path(p).name for p in paths] == [state["tracks"][k]["name"] for k in [b, a, b]]
    Path(paths[0]).write_bytes(b"changed")
    with pytest.raises(ValueError, match="Sync"):
        local_playlist(state, music, ["Live"])
