"""An isolated encrypted library with a separate reader and native-style edits."""

import os
import secrets
import xml.etree.ElementTree as ET
from contextlib import contextmanager

import pytest
from test_commands import playlist, reverse
from test_desktop import installed

from libsync import rule_store
from libsync.native import Native

sql = pytest.importorskip("sqlcipher3.dbapi2")
pytest.importorskip("pyrekordbox")


def rule(artist):
    return dict(match="all", conditions=[dict(field="artist", op="is", value=artist)])


@contextmanager
def database(root):
    db = sql.connect(str(root / "master.db"))
    db.set_key((root.parent / "access").read_bytes())
    try:
        with db:
            yield db
    finally:
        db.close()


def create(root):
    from pyrekordbox.masterdb.models import Base
    from sqlalchemy import create_engine
    from sqlalchemy.schema import CreateTable

    root.mkdir(mode=0o700)
    key = root.parent / "access"
    key.write_bytes(secrets.token_hex(32).encode())
    key.chmod(0o600)
    engine = create_engine("sqlite://")
    with database(root) as db:
        for name in ("djmdPlaylist", "agentRegistry"):
            table = Base.metadata.tables[name]
            db.execute(str(CreateTable(table).compile(engine)))
        db.execute(
            "INSERT INTO agentRegistry VALUES ('localUpdateCount','','',5,0,'','','','','','','','')"
        )
        db.execute("""INSERT INTO djmdPlaylist
          (ID,Seq,Name,ParentID,ImagePath,Attribute,SmartList,UUID,rb_data_status,
           rb_local_data_status,rb_local_deleted,rb_local_synced,usn,rb_local_usn,created_at,updated_at)
          VALUES ('root',0,'root','root','',1,'','root',0,0,0,0,0,0,'','')""")
        db.execute("CREATE TABLE controls (cue TEXT, beatgrid TEXT)")
        db.execute("INSERT INTO controls VALUES ('cue','grid')")
    (root / "masterPlaylists6.xml").write_text(
        '<MASTER_PLAYLIST AutomaticSync="0" Version="3.0.0"><PRODUCT Version="6.8.8" Name="rekordbox"/><PLAYLISTS/></MASTER_PLAYLIST>'
    )


@pytest.fixture
def pair(tmp_path, monkeypatch):
    root = tmp_path / "native"
    create(root)
    monkeypatch.setenv("LIBSYNC_REKORDBOX_DIR", str(root))
    monkeypatch.setenv("LIBSYNC_REKORDBOX_KEY_FILE", str(tmp_path / "access"))
    # Fixtures have no connection to any running DJ software.
    monkeypatch.setattr(rule_store, "require_closed", lambda: None)
    return root


def inspect(root):
    with database(root) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("SELECT * FROM controls").fetchall() == [("cue", "grid")]
        rows = db.execute(
            "SELECT ID,UUID,Name,SmartList FROM djmdPlaylist WHERE Attribute=4"
        ).fetchall()
    xml = ET.parse(root / "masterPlaylists6.xml")
    assert {int(e.attrib["Id"], 16) for e in xml.findall(".//NODE")} == {int(x[0]) for x in rows}
    return {
        n: (uid, uuid, ET.fromstring(raw).find("CONDITION").attrib["ValueLeft"])
        for uid, uuid, n, raw in rows
    }


def external_edit(root, name, value, *, unsupported=False):
    with database(root) as db:
        (raw,) = db.execute("SELECT SmartList FROM djmdPlaylist WHERE Name=?", (name,)).fetchone()
        xml = ET.fromstring(raw)
        c = xml.find("CONDITION")
        c.set("ValueLeft", value)
        if unsupported:
            c.set("PropertyName", "myTag")
            c.set("Operator", "8")
        db.execute(
            "UPDATE djmdPlaylist SET SmartList=? WHERE Name=?",
            (ET.tostring(xml, encoding="unicode"), name),
        )


def preview(n):
    return n.action({**n.status(), "action": "rulePreview"})


def apply(n, p, *choices):
    return n.action(
        {**n.status(), "action": "ruleApply", "token": p["token"], "choices": list(choices)}
    )


def test_both_directions_conflict_and_guards(pair, monkeypatch):
    with installed(monkeypatch) as (hub, mac, app, url):
        n = Native(mac)
        playlist(hub, "smart", ["Live"], rule=rule("First & Last"))
        original = rule_store._hashes(pair)
        p = preview(n)
        assert p["rows"][0]["suggest"] == "push"
        assert rule_store._hashes(pair) == original
        out = apply(n, p, "push")
        assert rule_store._hashes(n.root / out["backup"]) == original
        uid, uuid, artist = inspect(pair)["Live"]
        assert artist == "First & Last"
        with pytest.raises(ValueError, match="expired"):
            apply(n, p, "push")
        assert preview(n)["rows"] == []
        external_edit(pair, "Live", "Second")
        n = Native(mac)
        p = preview(n)
        assert p["rows"][0]["suggest"] == "pull"
        assert apply(n, p, "pull")["imported"] == 1
        assert hub.state()["layout"]["smart"][0]["rule"] == rule("Second")
        assert not preview(n)["rows"]
        playlist(hub, "rules", ["Live"], rule=rule("Third"))
        external_edit(pair, "Live", "Fourth")
        p = preview(n)
        assert p["rows"][0]["suggest"] == "" and set(p["rows"][0]["choices"]) == {"pull", "push"}
        apply(n, p, "push")
        assert inspect(pair)["Live"] == (uid, uuid, "Third")
        external_edit(pair, "Live", "Fifth")
        p = preview(n)
        external_edit(pair, "Live", "Sixth")
        with pytest.raises(ValueError, match="expired"):
            apply(n, p, "pull")
        assert hub.state()["layout"]["smart"][0]["rule"] == rule("Third")
        external_edit(pair, "Live", "123", unsupported=True)
        p = preview(n)
        assert not p["rows"][0]["choices"]
        with pytest.raises(ValueError, match="Invalid"):
            apply(n, p, "push")
        assert inspect(pair)["Live"][2] == "123"


def test_native_first_import_and_undo(pair, monkeypatch):
    with installed(monkeypatch) as (hub, mac, app, url):
        n = Native(mac)
        playlist(hub, "smart", ["Other Mac"], rule=rule("Any"))
        apply(n, preview(n), "push")
        # A different libsync collection hasn't seen this native list before.
    with installed(monkeypatch) as (hub, mac, app, url):
        n = Native(mac)
        playlist(hub, "smart", ["Hub"], rule=rule("Second"))
        p = preview(n)
        assert [r["suggest"] for r in p["rows"]] == ["push", "pull"]
        result = apply(n, p, "push", "pull")
        assert result["imported"] == result["written"] == 1
        assert not preview(n)["rows"]
        assert len(inspect(pair)) == 2
        reverse(hub)
        assert not preview(n)["rows"][0]["choices"]
        assert len(inspect(pair)) == 2


def test_install_failure_recovers_both_files(pair, monkeypatch):
    with installed(monkeypatch) as (hub, mac, app, url):
        playlist(hub, "smart", ["Live"], rule=rule("One"))
        n = Native(mac)
        p = preview(n)
        original = rule_store._hashes(pair)
        real = rule_store.publish

        def fail_once(path, data, **kw):
            if path == pair / "masterPlaylists6.xml":
                monkeypatch.setattr(rule_store, "publish", real)
                raise OSError("interrupted")
            real(path, data, **kw)

        monkeypatch.setattr(rule_store, "publish", fail_once)
        with pytest.raises(OSError, match="interrupted"):
            apply(n, p, "push")
        assert rule_store._hashes(pair) == original
        assert not (n.root / "rules-interrupted").exists()
        assert not inspect(pair)


def test_closed_private_and_stable(pair, monkeypatch):
    with installed(monkeypatch) as (hub, mac, app, url):
        playlist(hub, "smart", ["Live"], rule=rule("One"))
        n = Native(mac)
        p = preview(n)
        playlist(hub, "smart", ["Newer"], rule=rule("Two"))
        with pytest.raises(ValueError, match="expired"):
            apply(n, p, "push")
        assert not inspect(pair)
        wal = pair / "master.db-wal"
        wal.touch()
        with pytest.raises(ValueError, match="busy"):
            preview(n)
        wal.unlink()
        (pair.parent / "access").chmod(0o644)
        with pytest.raises(ValueError, match="private"):
            preview(n)
        monkeypatch.delenv("LIBSYNC_REKORDBOX_KEY_FILE")
        assert not n.status()["ruleAccess"]
        with pytest.raises(ValueError, match="authorized"):
            preview(n)


@pytest.mark.skipif(os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires browser")
def test_refresh_in_desktop(pair, monkeypatch):
    from playwright.sync_api import expect, sync_playwright

    with installed(monkeypatch) as (hub, mac, app, url), sync_playwright() as pw:
        driver = pw.webkit if os.getenv("LIBSYNC_WEBKIT") else pw.chromium
        browser = driver.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.set_default_timeout(12500)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url)
        page.locator("#createList").click()
        page.get_by_role("menuitem", name="New smart playlist").click()
        dialog = page.locator("#listEdit")
        dialog.get_by_label("Name").fill("From the desk")
        dialog.get_by_label("Field", exact=True).select_option("artist")
        dialog.get_by_label("Condition value").fill("Isla Norte")
        dialog.get_by_text("Preview changes").click()
        dialog.get_by_text("Apply changes").click()
        expect(page.locator("#revision")).to_have_text("Revision 3")
        page.locator("#rekordbox").click()
        panel = page.frame_locator('iframe[title="Rekordbox"]')
        button = panel.get_by_role("button", name="Refresh Rekordbox", exact=True)
        button.click()
        decision = panel.get_by_label("Decision for From the desk")
        expect(decision).to_have_value("push")
        assert inspect(pair) == {}
        panel.locator("#ruleReview").get_by_role("button", name="Cancel").click()
        assert inspect(pair) == {}
        button.click()
        save = panel.get_by_role("button", name="Apply selected")
        save.click()
        expect(panel.locator("#ruleReview")).to_contain_text("1 written")
        assert inspect(pair)["From the desk"][2] == "Isla Norte"
        external_edit(pair, "From the desk", "A & B")
        button.click()
        expect(decision).to_have_value("pull")
        expect(panel.locator("#ruleReview")).to_contain_text("A & B")
        save.click()
        expect(panel.locator("#ruleReview")).to_contain_text("1 imported")
        expect(page.locator("#revision")).to_have_text("Revision 4")
        assert hub.state()["layout"]["smart"][0]["rule"] == rule("A & B")
        button.click()
        expect(panel.locator("#ruleReview")).to_contain_text("up to date")
        assert not errors
        browser.close()


@pytest.mark.parametrize("match", ["any", "all"])
def test_codec_keeps_every_supported_condition(match):
    from libsync import smart

    for fields, ops, value in [
        (smart.NATIVE_TEXT, ("is", "neq", "contains", "excludes", "starts", "ends"), 'Café "<&>"'),
        (smart.NATIVE_NUMBER, ("is", "neq", "gt", "lt"), "2026"),
    ]:
        for op in ops:
            sample = dict(
                match=match, conditions=[dict(field=f, op=op, value=value) for f in sorted(fields)]
            )
            raw = rule_store.encode(sample, "4052893630", 0)
            assert rule_store.decode(raw, "4052893630") == (sample, 0)
            with pytest.raises(ValueError):
                rule_store.decode(raw, "20")


def test_running_rekordbox_or_agent_blocks_refresh(monkeypatch):
    from types import SimpleNamespace

    import psutil

    for name in ("rekordbox", "rekordboxAgent"):
        monkeypatch.setattr(
            psutil, "process_iter", lambda attrs, n=name: [SimpleNamespace(info=dict(name=n))]
        )
        with pytest.raises(ValueError, match="Quit"):
            rule_store.require_closed()


def test_unknown_trigger_prevents_unrelated_writes(pair, monkeypatch):
    with installed(monkeypatch) as (hub, mac, app, url):
        with database(pair) as db:
            db.execute(
                "CREATE TRIGGER indirect AFTER INSERT ON djmdPlaylist BEGIN DELETE FROM controls; END"
            )
        playlist(hub, "smart", ["Live"], rule=rule("One"))
        n = Native(mac)
        prior = rule_store._hashes(pair)
        with pytest.raises(ValueError, match="trigger"):
            apply(n, preview(n), "push")
        assert rule_store._hashes(pair) == prior
        assert not inspect(pair)


def test_nested_creation_and_mixed_failure_can_resume(pair, monkeypatch):
    from datetime import UTC, datetime

    from pyrekordbox.masterdb.aux_files import MasterPlaylistXml

    with database(pair) as db:
        db.execute("""INSERT INTO djmdPlaylist
          (ID,Seq,Name,ParentID,ImagePath,Attribute,SmartList,UUID,rb_data_status,
           rb_local_data_status,rb_local_deleted,rb_local_synced,usn,rb_local_usn,created_at,updated_at)
          VALUES ('42',1,'Sets','root','',1,'','folder',0,0,0,0,0,1,'','')""")
    xml = MasterPlaylistXml(db_dir=pair)
    xml.add("42", "root", 1, datetime.now(UTC), lib_type=0, check_type=0)
    xml.save()
    with installed(monkeypatch) as (hub, mac, app, url):
        n = Native(mac)
        playlist(hub, "folder", ["Sets"])
        playlist(hub, "smart", ["Sets", "Morning"], rule=rule("One"))
        apply(n, preview(n), "push")
        with database(pair) as db:
            assert db.execute(
                "SELECT ParentID FROM djmdPlaylist WHERE Name='Morning'"
            ).fetchone() == ("42",)
        # A concurrent native change and an independent hub addition.
        external_edit(pair, "Morning", "Two")
        playlist(hub, "smart", ["Evening"], rule=rule("Three"))
        before = rule_store._hashes(pair)
        p = preview(n)
        assert [r["suggest"] for r in p["rows"]] == ["push", "pull"]

        def no_space(*args):
            raise OSError("disk full")

        with monkeypatch.context() as m:
            m.setattr(rule_store.RuleStore, "install", no_space)
            with pytest.raises(ValueError, match="Imports were saved"):
                apply(n, p, "push", "pull")
        assert rule_store._hashes(pair) == before
        assert hub.state()["layout"]["smart"][0]["rule"] == rule("Two")
        again = preview(n)
        assert [r["parts"] for r in again["rows"]] == [["Evening"]]
        apply(n, again, "push")
        assert not preview(n)["rows"]


def test_unfinished_install_blocks_the_next_refresh(pair, monkeypatch):
    with installed(monkeypatch) as (hub, mac, app, url):
        n = Native(mac)
        playlist(hub, "smart", ["Test"], rule=rule("One"))
        stamp = rule_store._hashes(pair)
        real = rule_store.publish

        def stop(path, data, **kwargs):
            if path == pair / "masterPlaylists6.xml":
                raise SystemExit()
            real(path, data, **kwargs)

        with monkeypatch.context() as m:
            m.setattr(rule_store, "publish", stop)
            with pytest.raises(SystemExit):
                apply(n, preview(n), "push")
        recovery = n.root / (n.root / "rules-interrupted").read_text()
        assert rule_store._hashes(recovery) == stamp
        with pytest.raises(ValueError, match="interrupted"):
            preview(n)


@pytest.mark.parametrize(("uid", "written"), [("12345", "12345"), ("4294967295", "-1")])
def test_native_id_encoding_without_using_the_encoder_as_the_source(uid, written):
    raw = (
        f'<NODE LogicalOperator="1" Id="{written}" AutomaticUpdate="0">'
        '<CONDITION PropertyName="artist" Operator="1" ValueUnit="" ValueLeft="Test" ValueRight=""/>'
        "</NODE>"
    )
    assert rule_store.decode(raw, uid) == (rule("Test"), 0)
    assert ET.fromstring(rule_store.encode(rule("Test"), uid)).get("Id") == written


def test_same_name_regular_playlist_conflict_leaves_both_sides_intact(pair, monkeypatch):
    with installed(monkeypatch) as (hub, mac, app, url):
        playlist(hub, "smart", ["Show"], rule=rule("One"))
        n = Native(mac)
        apply(n, preview(n), "push")
    with installed(monkeypatch) as (hub, mac, app, url):
        n = Native(mac)
        playlist(hub, "create", ["Show"], ids=[])
        original = hub.state()
        stamp = rule_store._hashes(pair)
        p = preview(n)
        assert p["rows"][0]["suggest"] == ""
        with pytest.raises(ValueError, match="unrecognized regular playlist Show"):
            apply(n, p, "adopt")
        assert hub.state() == original and stamp == rule_store._hashes(pair)
