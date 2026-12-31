"""File approved tracks in an isolated encrypted library shaped like Rekordbox 6.8.8."""

import os
import shutil

import pytest
from test_library_sync import running
from test_native import EMPTY, library, move
from test_rule_refresh import create, database

from libsync import catalog, desk, native_filing, rule_store
from libsync.client import Client, initialize
from libsync.hub import Hub
from libsync.lab import tone
from libsync.native import Native

pytest.importorskip("sqlcipher3.dbapi2")
pytest.importorskip("pyrekordbox")
pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg unavailable")

AT = "2026-01-01 00:00:00.000 +00:00"
NODE = '<NODE Id="{:X}" ParentId="{}" Attribute="{}" Timestamp="0" Lib_Type="0" CheckType="0"/>'


def member(db, row, playlist, content, number):
    db.execute(
        "INSERT INTO djmdSongPlaylist (ID,PlaylistID,ContentID,TrackNo,UUID,rb_local_deleted,"
        "rb_local_usn,created_at,updated_at) VALUES (?,?,?,?,?,0,1,?,?)",
        (row, playlist, content, number, "u" + row, AT, AT),
    )


def node(db, uid, parent, name, kind, seq=1):
    db.execute(
        "INSERT INTO djmdPlaylist (ID,Seq,Name,Attribute,ParentID,UUID,rb_local_deleted,"
        "rb_local_usn,created_at,updated_at) VALUES (?,?,?,?,?,?,0,1,?,?)",
        (uid, seq, name, kind, parent, "u" + uid, AT, AT),
    )


@pytest.fixture
def filed(tmp_path, monkeypatch):
    """Two approved, synced tracks that Rekordbox imported into its staging playlist."""
    hub = Hub(tmp_path / "hub")
    stage, first = library(hub, tmp_path)
    wav = tmp_path / "Artist - Second.wav"
    tone(wav, 800)
    with wav.open("rb") as f:
        key = stage.receive(wav.name, f, wav.stat().st_size)["id"]
    assert stage.process_one()
    plan = stage.preview([{"id": key, "version": stage.row(key)["version"]}])
    second = stage.commit(plan["token"])["ids"][0]
    filed = [dict(uid=uid, playlists=[["Sets", "Night"]]) for uid in (second, first)]
    stage.file_batch(stage.filing(hub.state()["revision"], filed)["token"])
    root = tmp_path / "native"
    create(root)
    monkeypatch.setenv("LIBSYNC_REKORDBOX_DIR", str(root))
    monkeypatch.setenv("LIBSYNC_REKORDBOX_KEY_FILE", str(tmp_path / "access"))
    monkeypatch.setattr(rule_store, "require_closed", lambda: None)
    with running(catalog.serve(hub, "private")) as port:
        initialize(tmp_path / "client", "one", port)
        n = Native(Client(tmp_path / "client", "private"))
        move(n, "claim")
        n.observe(EMPTY)
        move(n, "prepare", token=move(n, "plan", ids=[first, second])["token"])
        tracks = hub.state()["tracks"]
        with database(root) as db:
            for content, uid in (("11", first), ("12", second)):
                path = n.client.music / tracks[uid]["name"]
                db.execute(
                    "INSERT INTO djmdContent (ID,FolderPath,Title,rb_local_deleted,rb_local_usn,"
                    "created_at,updated_at) VALUES (?,?,?,0,1,?,?)",
                    (content, str(path), path.stem, AT, AT),
                )
            db.execute(
                "INSERT INTO djmdArtist (ID,Name,rb_local_deleted,created_at,updated_at) VALUES ('7','Other',0,?,?)",
                (AT, AT),
            )
            db.execute(
                "INSERT INTO djmdContent (ID,FolderPath,Title,ArtistID,rb_local_deleted,created_at,"
                "updated_at) VALUES ('10','/elsewhere/Control.mp3','Control','7',0,?,?)",
                (AT, AT),
            )
            db.execute(
                "INSERT INTO djmdCue (ID,ContentID,InMsec,created_at,updated_at) VALUES ('c','11',5,?,?)",
                (AT, AT),
            )
            node(db, "100", "root", "import", 1)
            node(db, "101", "100", "new batch", 0)
            for number, content in enumerate(("11", "10", "12"), 1):
                member(db, f"m{number}", "101", content, number)
        (root / "masterPlaylists6.xml").write_text(
            '<MASTER_PLAYLIST AutomaticSync="0" Version="3.0.0"><PRODUCT Version="6.8.8" '
            'Name="rekordbox"/><PLAYLISTS>'
            + NODE.format(100, "0", 1)
            + NODE.format(101, "64", 0)
            + "</PLAYLISTS></MASTER_PLAYLIST>"
        )
        yield n, root, first, second


def native(root):
    with database(root) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("SELECT InMsec FROM djmdCue").fetchall() == [(5,)]
        tracks = dict(
            (uid, (title, artist))
            for uid, title, artist in db.execute(
                "SELECT c.ID,c.Title,a.Name FROM djmdContent c LEFT JOIN djmdArtist a ON a.ID=c.ArtistID"
            )
        )
        lists = {}
        for name, content, number in db.execute(
            "SELECT p.Name,s.ContentID,s.TrackNo FROM djmdSongPlaylist s JOIN djmdPlaylist p "
            "ON p.ID=s.PlaylistID ORDER BY p.Name,s.TrackNo"
        ):
            lists.setdefault(name, []).append((number, content))
        return tracks, lists


def preview(n):
    return n.action({**n.status(), "action": "filePreview"})


def apply(n, p, *choices):
    body = {**n.status(), "action": "fileApply", "token": p["token"], "choices": list(choices)}
    return n.action(body)


def test_fields_playlists_and_staging(filed):
    n, root, first, second = filed
    original = rule_store._hashes(root)
    p = preview(n)
    assert rule_store._hashes(root) == original and p["waiting"] == 0
    rows = {row["uid"]: row for row in p["rows"]}
    assert rows[first]["add"] == [["Sets", "Night"]] and rows[first]["leave"]
    assert {f["field"]: f["new"] for f in rows[first]["fields"]} == dict(
        artist="Artist", title="Title"
    )
    with pytest.raises(ValueError, match="at least one"):
        apply(n, p, False, False)
    p = preview(n)
    out = apply(n, p, True, True)
    assert out["tracks"] == 2 and out["playlists"] == 1
    assert rule_store._hashes(n.root / out["backup"]) == original
    tracks, lists = native(root)
    assert tracks == {
        "10": ("Control", "Other"),
        "11": ("Title", "Artist"),
        "12": ("Second", "Artist"),
    }
    # Members follow libsync's order, not the review order. Staging closes its gap.
    assert [row["uid"] for row in p["rows"]] == [second, first]
    assert lists == {"Night": [(1, "11"), (2, "12")], "new batch": [(1, "10")]}
    with database(root) as db:
        assert db.execute("SELECT COUNT(*) FROM djmdArtist").fetchone() == (2,)
        tree = db.execute("SELECT Name,Attribute,Seq,ParentID FROM djmdPlaylist").fetchall()
        (folder,) = [
            uid for uid, name in db.execute("SELECT ID,Name FROM djmdPlaylist") if name == "Sets"
        ]
        assert set(tree[2:]) == {("Sets", 1, 2, "root"), ("Night", 0, 1, folder)}
        counter = db.execute("SELECT int_1 FROM agentRegistry").fetchone()[0]
        assert counter == db.execute("SELECT MAX(rb_local_usn) FROM djmdSongPlaylist").fetchone()[0]
    with pytest.raises(ValueError, match="expired"):
        apply(n, p, True, True)
    assert preview(n)["rows"] == []


def test_one_track_and_unsupported_tree(filed):
    n, root, first, second = filed
    p = preview(n)
    choices = [row["uid"] == first for row in p["rows"]]
    apply(n, p, *choices)
    tracks, lists = native(root)
    assert tracks["12"] == ("Artist - Second", None)
    assert lists == {"Night": [(1, "11")], "new batch": [(1, "10"), (2, "12")]}
    with database(root) as db:
        db.execute("UPDATE djmdPlaylist SET Name='SETS' WHERE Name='Sets'")
    before = rule_store._hashes(root)
    p = preview(n)
    assert all("Rekordbox uses Sets / Night" in row["reason"] for row in p["rows"])
    with pytest.raises(ValueError, match="Invalid"):
        apply(n, p, True, True)
    assert rule_store._hashes(root) == before


def test_stale_preview_and_unreviewed_change(filed, monkeypatch):
    n, root, first, second = filed
    p = preview(n)
    with database(root) as db:
        db.execute("UPDATE djmdContent SET Title='Edited in Rekordbox' WHERE ID='12'")
    before = rule_store._hashes(root)
    with pytest.raises(ValueError, match="expired"):
        apply(n, p, True, True)
    assert rule_store._hashes(root) == before
    real = native_filing._snapshot
    calls = []

    def drift(db):
        calls.append(1)
        if len(calls) == 2:
            db.execute("UPDATE djmdCue SET InMsec=6")
        return real(db)

    monkeypatch.setattr(native_filing, "_snapshot", drift)
    with pytest.raises(ValueError, match="Unexpected change in djmdCue"):
        apply(n, preview(n), True, True)
    assert rule_store._hashes(root) == before and len(calls) == 2
    assert not (n.root / "rules-interrupted").exists()
    (root / "master.db-wal").touch()
    with pytest.raises(ValueError, match="busy"):
        preview(n)


@pytest.mark.skipif(os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires browser")
def test_review_in_desktop(filed):
    from playwright.sync_api import expect, sync_playwright

    n, root, first, second = filed
    with running(desk.serve(n.client)) as port, sync_playwright() as pw:
        driver = pw.webkit if os.getenv("LIBSYNC_WEBKIT") else pw.chromium
        browser = driver.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.set_default_timeout(12500)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"http://127.0.0.1:{port}/rekordbox")
        page.get_by_role("button", name="Review direct filing").click()
        review = page.locator("#fileReview")
        expect(review).to_contain_text("title · “Artist - Title” → “Title”")
        expect(review).to_contain_text("Add to Sets / Night")
        review.get_by_role("button", name="Cancel").click()
        assert native(root)[1] == {"new batch": [(1, "11"), (2, "10"), (3, "12")]}
        page.get_by_role("button", name="Review direct filing").click()
        review.get_by_label("Artist - Second.mp3").uncheck()
        expect(review).to_contain_text("1 of 2 selected")
        review.get_by_role("button", name="Write to Rekordbox").click()
        expect(review).to_contain_text("1 track filed")
        assert native(root)[1] == {"Night": [(1, "11")], "new batch": [(1, "10"), (2, "12")]}
        assert not errors
        browser.close()
