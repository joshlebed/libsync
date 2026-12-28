"""A batch of generated tones, local playlist tags and fake provider replies."""

import copy
import io
import time
from uuid import uuid4

import pytest
import requests
from mutagen.mp3 import MP3
from PIL import Image
from test_hosted import HOST, OWNER, running
from test_staging import AUTH, browser, field, media, session, tone, upload

from libsync import autofill, catalog, cover_search, suggestions
from libsync.hub import Hub, Problem
from libsync.spotify_cache import Spotify

URI = "spotify:track:" + "A" * 22
PATHS = [
    ["genre", "Collection", "house"],
    ["tags", "spoken"],
    ["setlists", "After Dark"],
    ["rating", "4 star"],
]


def library():
    return dict(revision=0, tracks={}, playlists=[dict(parts=p, ids=[]) for p in PATHS])


def cache():
    return dict(
        lists=[
            dict(parts=p, id=str(i), selected=True, fetched=543, expires=time.time() + 300)
            for i, p in enumerate(PATHS)
        ],
        rows=[
            dict(
                uri=URI,
                artist="Artist",
                title="Song",
                group="find",
                durationMs=1000,
                sources={str(i): [1] for i in range(4)},
            )
        ],
    )


def raw():
    return dict(
        id="a" * 64,
        version=1,
        state="review",
        name="01 Artist - Song.wav",
        draft=dict(
            name="01 Artist - Song.mp3",
            fields=dict(artist="Artist", title="Song"),
            playlists=[],
            art="keep",
            spotify="",
        ),
        meta=dict(source=dict(length=1)),
    )


def choices(row, sp=None):
    return suggestions.local_changes(row, sp or cache(), suggestions.label_rules(library()), set())[
        "changes"
    ]


def test_match_and_tags():
    row = raw()
    row["draft"]["fields"].update(
        labels="House, Favorite", trackNumber="02/08", isrc="us-abc-12-34567"
    )
    row["draft"]["playlists"] = [PATHS[0]]
    changes = choices(row)
    assert [c["value"] for c in changes if c["kind"] == "tag"] == ["spoken"]
    assert [c["value"] for c in changes if c["kind"] == "playlist" and c["checked"]] == [PATHS[1]]
    suggestions.merge(
        row,
        dict(changes=changes, canComment=True),
        [i for i, c in enumerate(changes) if c["checked"]],
        True,
    )
    d = row["draft"]
    assert d["name"] == "Artist - Song.mp3" and d["spotify"] == URI
    assert (
        d["fields"]["rating"] == "4"
        and d["fields"]["comments"] == "/* House / Favorite / spoken */"
    )
    assert d["fields"]["isrc"] == "USABC1234567" and d["fields"]["trackNumber"] == "2/8"
    assert d["playlists"] == PATHS[:2]
    assert not any(c["checked"] for c in choices(row))


def test_aliases_and_ambiguous_moods():
    paths = [
        ["energy", "high energy"],
        ["emotion", "sunny/soft"],
        ["genre", "dub/step"],
        ["monthly", "April"],
    ]
    data = dict(
        tracks={
            i: dict(tags=dict(labels="high, dub, step, " + ("soft" if i % 2 else "sunny")))
            for i in range(8)
        },
        playlists=[dict(parts=p, ids=list(range(8))) for p in paths],
    )
    rules = suggestions.label_rules(data)
    assert rules == {
        tuple(paths[0]): [("high", True)],
        tuple(paths[1]): [("sunny", False), ("soft", False)],
        tuple(paths[2]): [("dub", True), ("step", True)],
    }


@pytest.mark.parametrize(
    "condition",
    [
        "declined",
        "old",
        "excluded",
        "error",
        "version",
        "duration",
        "isrc",
        "duplicate",
        "ambiguous",
        "cleared",
        "hint",
        "sync",
    ],
)
def test_unsure_requires_human(condition):
    s = cache()
    r = raw()
    track = s["rows"][0]
    if condition == "declined":
        r["draft"]["spotify"] = "libsync:NOT_ON_SPOTIFY"
    if condition == "cleared":
        r["manual"] = ["spotify"]
    if condition == "version":
        r["name"] = "Artist - Song (Club Remix).wav"
    if condition == "duration":
        track["durationMs"] = 65000
    if condition == "duplicate":
        track["group"] = "owned"
    if condition == "ambiguous":
        s["rows"].append(dict(track, uri=URI.replace("A", "X")))
    if condition == "hint":
        r["spotifyHint"] = URI.replace("A", "B")
    if condition == "sync":
        s["job"] = {"running": True}
    if condition == "isrc":
        track["isrc"] = "USABC1234567"
        r["draft"]["fields"]["isrc"] = "USABC1234568"
    for p in s["lists"]:
        if condition == "old":
            p["expires"] = 1
        if condition == "excluded":
            p["selected"] = False
        if condition == "error":
            p["error"] = "stale"
    assert not any(c["kind"] in ("spotify", "playlist", "tag", "rating") for c in choices(r, s))


def provider(monkeypatch):
    def releases(artist, title, **kw):
        assert artist == "Artist" and title == "Song"
        return [
            dict(
                id=str(uuid4()),
                title=title,
                artist=artist,
                duration=1000,
                year="2020",
                album="Green",
                label="Sea",
                country="DE",
            )
        ]

    def image(_):
        data = io.BytesIO()
        Image.new("RGB", (512, 512), "green").save(data, "PNG")
        return data.getvalue()

    monkeypatch.setattr(cover_search, "releases", releases)
    monkeypatch.setattr(cover_search, "cover", image)


@media
def test_preview_atomicity_and_undo(tmp_path, monkeypatch):
    hub = Hub(tmp_path / "hub")
    server = catalog.browser_server(hub, HOST, OWNER)
    stage = server.staging
    engine = server.autofill
    sp = cache()
    monkeypatch.setattr(engine.spotify, "status", lambda: copy.deepcopy(sp))
    provider(monkeypatch)
    for i, name in enumerate(["01 Artist - Song.wav", "02 Artist - Second.wav"]):
        f = tmp_path / name
        tone(f, 300 + i * 50)
        upload(stage, f)
        assert stage.process_one()

    def preview():
        return engine.preview(stage.status()["items"], library())

    def picks(plan):
        return [
            dict(id=x["id"], keys=[i for i, c in enumerate(x["changes"]) if c["checked"]])
            for x in plan["items"]
        ]

    with running(server) as url:
        before = stage.status()
        plan = preview()
        first, second = plan["items"]
        key = second["id"]
        assert engine.enrich(plan["token"], key)["changes"][-1]["kind"] == "art"
        image = url + "/stage/proposed/" + plan["token"] + "/" + key
        assert requests.get(image).status_code == 403
        assert requests.get(image, headers=AUTH).content.startswith(b"\xff\xd8")
        assert stage.status() == before
        sp["lists"][0]["fetched"] += 1
        with pytest.raises(Problem, match="Spotify changed"):
            engine.apply(plan["token"], picks(plan))
        assert stage.status() == before
        plan = preview()
        engine.enrich(plan["token"], key)
        r = stage.row(key)
        r["draft"]["fields"]["album"] = "My edition"
        stage.save_draft(key, r["version"], r["draft"])
        with pytest.raises(Problem, match="arrival changed"):
            engine.apply(plan["token"], picks(plan))
        assert stage.row(first["id"])["version"] == first["version"]
        assert not (stage.root / key / "replacement.jpg").exists()
        r = stage.row(key)
        del r["draft"]["fields"]["album"]
        stage.save_draft(key, r["version"], r["draft"])
        plan = preview()
        enriched = engine.enrich(plan["token"], key)
        assert all(x["kind"] != "album" for x in enriched["changes"])
        done = engine.apply(plan["token"], picks(plan))
        assert stage.row(key)["draft"]["art"] == "replace" and hub.state()["revision"] == 0
        assert engine.undo(done["undo"])["count"] == 2
        assert not stage.row(key).get("replacement")
        assert stage.row(key)["draft"] == r["draft"]
        with pytest.raises(Problem):
            engine.undo(done["undo"])
        plan = preview()
        done = engine.apply(plan["token"], picks(plan))
        now = stage.row(key)
        now["draft"]["fields"]["labels"] = "Personal"
        stage.save_draft(key, now["version"], now["draft"])
        with pytest.raises(Problem):
            engine.undo(done["undo"])
        assert stage.row(key)["draft"]["fields"]["labels"] == "Personal"


@media
@browser
def test_browser_automatic_review(tmp_path, monkeypatch):
    from playwright.sync_api import expect

    provider(monkeypatch)
    monkeypatch.setattr(Spotify, "status", lambda *a, **k: cache())
    original = catalog.display_catalog

    def index(state, sidecar):
        view = original(state, sidecar)
        view["playlists"].extend(dict(parts=p, path=" / ".join(p), ids=[]) for p in PATHS)
        return view

    monkeypatch.setattr(catalog, "display_catalog", index)
    with session(tmp_path) as (p, stage, errors):
        f = tmp_path / "01 Artist - Song.wav"
        tone(f, 440)
        upload(stage, f)
        p.goto("/#staging")
        expect(p.locator("#stInspect")).to_contain_text("Metadata")
        before = stage.status()
        p.locator("#stFill").click()
        expect(p.locator("#afItems")).to_contain_text("Exact artist and title")
        link = p.get_by_role("checkbox", name="Spotify · Artist · Song")
        tag = p.get_by_role("checkbox", name="Tag · spoken")
        expect(tag).to_be_checked()
        link.uncheck()
        expect(tag).to_be_disabled()
        link.check()
        tag.uncheck()
        p.locator("#afMirror").check()
        expect(p.locator("#afItems")).to_contain_text("/* house */")
        p.locator("#afOnline").click()
        expect(p.locator("#afStatus")).to_contain_text("Release search complete")
        expect(p.locator("#afItems img")).to_be_visible()
        expect(tag).not_to_be_checked()
        assert stage.status() == before
        for width in (1200, 390, 340):
            p.set_viewport_size({"width": width, "height": 790})
            for selector in ("#autoFill", "#afItems", ".afFooter", "#afItems article"):
                assert p.locator(selector).evaluate("e=>e.scrollWidth<=e.clientWidth+1"), selector
        p.locator("#afCancel").click()
        assert stage.status() == before
        p.locator("#stFill").click()
        p.locator("#afApply").click()
        p.locator("#stAlert").get_by_role("button", name="Undo auto-fill").click()
        expect(p.locator("#stAlert")).to_contain_text("Restored")
        expect(field(p, "Libsync tags")).to_have_value("")
        p.locator("#stFill").click()
        p.locator("#afOnline").click()
        expect(p.locator("#afStatus")).to_contain_text("Release search complete")
        expect(p.get_by_role("checkbox", name="Artwork", exact=False)).to_be_enabled()
        tag.uncheck()
        p.locator("#afMirror").check()
        p.locator("#afApply").click()
        expect(field(p, "Album")).to_have_value("Green")
        expect(field(p, "Libsync tags")).to_have_value("house")
        expect(field(p, "Rekordbox comments")).to_have_value("/* house */")
        field(p, "Album").fill("My cut")
        p.locator("#stReview").click()
        expect(p.locator("#stPreview")).to_contain_text("My cut")
        assert stage.hub.state()["revision"] == 1
        p.locator("#stCommit").click()
        expect(p.locator("#stInspect")).to_contain_text("Approved on server")
        track = next(t for t in stage.hub.state()["tracks"].values() if t["tags"].get("receipt"))
        mp3 = MP3(stage.hub.blob(track["sha256"]))
        assert str(mp3["TALB"]) == "My cut" and mp3.tags.getall("APIC")
        assert track["tags"]["labels"] == "house" and track["tags"]["rating"] == "4"
        assert not errors


def test_manual_edits_and_repeated_title():
    r = raw()
    r["draft"]["fields"]["title"] = "Artist - Song"
    assert any(c["kind"] == "title" and c["value"] == "Song" for c in choices(r))
    r["manual"] = ["title", "name", "rating", "playlists", "labels"]
    assert not choices(r)
    r["draft"]["fields"]["title"] = "Song"
    assert [c["kind"] for c in choices(r) if c["checked"]] == ["spotify"]
    r["draft"]["fields"]["comments"] = "Do not overwrite"
    a = suggestions.local_changes(r, cache(), suggestions.label_rules(library()), set())
    assert not a["canComment"]
    with pytest.raises(ValueError, match="Link"):
        suggestions.merge(
            r, a, [next(i for i, c in enumerate(a["changes"]) if c["kind"] == "tag")], False
        )


def test_conservative_provider(monkeypatch):
    provider(monkeypatch)
    found = cover_search.releases("Artist", "Song")
    monkeypatch.setattr(cover_search, "releases", lambda *args, **kw: found * 2)
    row = raw()
    assert not autofill.release_changes(row)[0]
    monkeypatch.setattr(cover_search, "releases", lambda *args, **kw: found)
    row["draft"]["fields"]["album"] = "Bootleg Edition"
    assert not autofill.release_changes(row)[0]
    row["draft"]["fields"]["album"] = "Green"
    row["manual"] = ["year"]
    row["draft"]["art"] = "remove"
    changes, _, image = autofill.release_changes(row)
    assert [c["kind"] for c in changes] == ["label"] and not image


@media
def test_album_donor_and_rejected_suggestions(tmp_path, monkeypatch):
    server = catalog.browser_server(Hub(tmp_path / "hub"), HOST, OWNER)
    stage = server.staging
    try:
        monkeypatch.setattr(server.autofill.spotify, "status", cache)
        for i, s in enumerate(["01 Artist - Song.wav", "02 Artist - Other.wav"]):
            path = tmp_path / s
            tone(path, 370 + i * 100)
            upload(stage, path)
            assert stage.process_one()
        donor, row = stage.status()["items"]
        for r in (donor, row):
            r["draft"]["fields"]["album"] = "Green"
            stage.save_draft(r["id"], r["version"], r["draft"])
        data = io.BytesIO()
        Image.new("RGB", (500, 500), "blue").save(data, "JPEG")
        stage.set_art(donor["id"], stage.row(donor["id"])["version"], data.getvalue())
        rt = stage.row(row["id"])
        assert not autofill.album_cover(dict(rt, batch="other"), stage._rows(), stage.root)
        plan = server.autofill.preview([rt], library())
        choices = plan["items"][0]["changes"]
        assert any(c["kind"] == "art" and c["checked"] for c in choices)
        keys = [i for i, c in enumerate(choices) if c["checked"] and c["kind"] != "tag"]
        server.autofill.apply(plan["token"], [dict(id=row["id"], keys=keys)])
        updated = stage.row(row["id"])
        assert updated["draft"]["art"] == "replace"
        assert updated["draft"]["spotify"] == URI
        again = server.autofill.preview([updated], library())
        tags = [c for c in again["items"][0]["changes"] if c["kind"] == "tag"]
        assert len(tags) == 2 and all(not c["checked"] for c in tags)
    finally:
        server.server_close()


@media
@browser
def test_folder_art_and_offline_recovery(tmp_path, monkeypatch):
    from playwright.sync_api import expect

    def offline(*args, **kwargs):
        raise Problem(502, "MusicBrainz is unavailable.")

    monkeypatch.setattr(cover_search, "releases", offline)
    root = tmp_path / "purchase"
    one = root / "one"
    two = root / "two"
    one.mkdir(parents=True)
    two.mkdir()
    tone(one / "01 Artist - First.wav", 340)
    tone(two / "01 Artist - Second.wav", 420)
    Image.new("RGB", (420, 420), "red").save(one / "cover.jpg")
    Image.new("RGB", (420, 420), "green").save(two / "unrelated.jpg")
    with session(tmp_path) as (p, stage, errors):
        p.goto("/#staging")
        expect(p.locator("#stRows")).to_contain_text("No matching arrivals")
        p.locator("#stFolder").set_input_files(root)
        expect(p.locator("#stRows .stSuccess")).to_have_count(2)
        assert {x["name"]: x["hasArt"] for x in stage.status()["items"]} == {
            "01 Artist - First.wav": True,
            "01 Artist - Second.wav": False,
        }
        p.locator("#stAll").click()
        p.locator("#stFill").click()
        expect(p.locator("#afItems article")).to_have_count(2)
        p.locator("#afOnline").click()
        expect(p.locator("#afStatus")).to_contain_text("Lookup incomplete")
        p.locator("#afItems article").first.get_by_role("button", name="Skip track").click()
        expect(p.locator("#afTotal")).to_contain_text("1 of 2")
        p.locator("#afApply").click()
        expect(p.locator("#stAlert")).to_contain_text("Updated 1 draft")
        assert sum(r["draft"]["name"].startswith("Artist") for r in stage.status()["items"]) == 1
        assert not errors
