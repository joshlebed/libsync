"""Two clients and a disposable hub. Model native XML changes without running Rekordbox."""

import os
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import requests
from test_library_sync import running

from libsync import catalog, desk
from libsync.client import Client, initialize
from libsync.hub import Hub
from libsync.lab import tone
from libsync.native import Native
from libsync.prep import Prep
from libsync.staging import Staging

EMPTY = b"""<DJ_PLAYLISTS><PRODUCT Name="rekordbox"/><COLLECTION Entries="0"/>
<PLAYLISTS><NODE Type="0" Count="0" Name="ROOT"/></PLAYLISTS></DJ_PLAYLISTS>"""


def library(hub, folder, origin="upload"):
    wav = folder / "Artist - Title.wav"
    tone(wav, 450)
    stage = Staging(hub)
    with wav.open("rb") as f:
        stage.receive(wav.name, f, wav.stat().st_size, origin=origin)
    assert stage.process_one()
    row = stage.status()["items"][0]
    token = stage.preview([{"id": row["id"], "version": row["version"]}])["token"]
    return stage, stage.commit(token)["ids"][0]


def move(n, action, **extra):
    return n.action({**n.status(), "action": action, **extra})


def package_for(n, uid):
    n.observe(EMPTY)
    plan = move(n, "plan", ids=[uid])
    assert [item["kind"] for item in plan["changes"]] == ["download"]
    assert not any(n.client.music.iterdir())
    result = move(n, "prepare", token=plan["token"])
    folder = Path(result["directory"])
    batch = (folder / "libsync.xml").read_bytes()
    with pytest.raises(ValueError, match="native"):
        n.observe(batch)
    doc = ET.fromstring(batch)
    doc.find("PRODUCT").set("Name", "rekordbox")
    return doc


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg unavailable")
def test_deliberate_handoff(tmp_path):
    hub = Hub(tmp_path / "hub")
    stage, uid = library(hub, tmp_path)
    with running(catalog.serve(hub, "private")) as port:
        clients = []
        for device in ("one", "two"):
            path = tmp_path / device
            initialize(path, device, port)
            clients.append(Native(Client(path, "private")))
        first, second = clients
        first_scan = first.status()
        move(first, "claim")
        with pytest.raises(ValueError):
            second.action({**first_scan, "action": "claim"})
        with pytest.raises(ValueError):
            move(second, "claim")
        doc = package_for(first, uid)
        assert first.client.read()["state"] == hub.state()
        item = doc.find("COLLECTION/TRACK")
        ET.SubElement(item, "TEMPO", Inizio="0", Bpm="124.0")
        ET.SubElement(item, "TEMPO", Inizio="112", Bpm="124.1")
        ET.SubElement(item, "POSITION_MARK", Type="4", Start="1", End="3", Num="7", Name="Loop")
        live = ET.tostring(doc)
        check = first.observe(live)
        assert check["valid"] == [uid] and check["tracks"][uid]["late"] == ["H"]
        move(first, "verify", token=check["token"])
        assert first.status()["entries"][0]["verified"]
        first.observe(live)
        plan = move(first, "plan", ids=[uid])
        out = move(first, "prepare", token=plan["token"])
        assert out["new"] == [] and out["playlists"] == []
        with pytest.raises(ValueError):
            move(first, "offer")
        move(first, "offer", nativeChecked=True)
        with pytest.raises(ValueError):
            move(first, "claim")
        target = package_for(second, uid)
        assert str(second.client.music) in target.find("COLLECTION/TRACK").get("Location")
        assert len(target.findall(".//TEMPO")) == 2
        assert target.find(".//POSITION_MARK").get("Name") == "Loop"
        second_xml = ET.tostring(target)
        target.find(".//TEMPO").set("Bpm", "129.2")
        conflict = second.observe(ET.tostring(target))
        assert conflict["valid"] == []
        with pytest.raises(ValueError):
            move(second, "accept", token=conflict["token"], nativeChecked=True)
        correct = second.observe(second_xml)
        with pytest.raises(ValueError):
            move(second, "accept", token=correct["token"])
        move(second, "accept", token=correct["token"], nativeChecked=True)
        assert first.status()["active"] == "two"
        assert len(Prep(hub).status()["devices"]) == 2
        assert hub.state()["revision"] == 1
        assert (stage.root / stage.status()["items"][0]["id"] / "original").is_file()
        with pytest.raises(ValueError):
            move(first, "offer", nativeChecked=True)


def test_local_only_and_no_auto_claim(tmp_path):
    hub = Hub(tmp_path / "hub")
    with running(catalog.serve(hub, "key")) as port:
        initialize(tmp_path / "client", "local", port)
        n = Native(Client(tmp_path / "client", "key"))
        with running(desk.serve(n.client)) as ui:
            origin = f"http://127.0.0.1:{ui}"
            base = origin + "/api/rekordbox"
            headers = {"Origin": origin, "X-libsync": "1"}
            assert requests.post(base, json={"action": "status"}).status_code == 403
            assert (
                requests.post(base, headers=headers, json={"action": "status"}).json()["active"]
                == ""
            )
            assert (
                requests.post(
                    base + "/export",
                    headers={**headers, "Origin": "https://bad.invalid"},
                    data=EMPTY,
                ).status_code
                == 403
            )
            assert requests.post(base + "/export", headers=headers, data=EMPTY).status_code == 200
            assert requests.get(origin + "/rekordbox").status_code == 200
            assert not Prep(hub).status()["active"]
        assert requests.get(f"http://127.0.0.1:{port}/prep").status_code == 401
        move(n, "claim")
        move(n, "release")
        assert not n.status()["active"]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg unavailable")
@pytest.mark.parametrize(
    "mode", ["upload", "server", "changed", "still-in-library", "changed-copy", "expired", "link"]
)
def test_cleanup_requires_evidence_and_unchanged_source(tmp_path, mode):
    import time

    from libsync.cleanup import Cleanup

    hub = Hub(tmp_path / "hub")
    stage, uid = library(hub, tmp_path, "upload" if mode == "upload" else "server")
    original = tmp_path / "Artist - Title.wav"
    raw = stage.root / stage.status()["items"][0]["id"] / "original"
    cleanup = Cleanup(hub)
    with running(catalog.serve(hub, "private")) as port:
        initialize(tmp_path / "client", "one", port)
        n = Native(Client(tmp_path / "client", "private"))
        move(n, "claim")
        doc = package_for(n, uid)
        assert not cleanup.process(tmp_path)
        with pytest.raises(ValueError):
            move(n, "cleanup", uid=uid, confirmed=True)
        if mode == "still-in-library":
            collection = doc.find("COLLECTION")
            ET.SubElement(
                collection,
                "TRACK",
                Location="file://localhost/old/Artist%20-%20Title.wav",
                TrackID="450",
            )
            collection.set("Entries", "2")
        receipt = n.observe(ET.tostring(doc))
        move(n, "verify", token=receipt["token"])
        if mode == "changed-copy":
            next(n.client.music.iterdir()).write_bytes(b"changed")
        if mode in {"still-in-library", "changed-copy"}:
            with pytest.raises(ValueError):
                move(n, "cleanup", uid=uid, confirmed=True)
            assert raw.exists() and original.exists()
            return
        assert raw.exists() and original.exists()
        move(n, "cleanup", uid=uid, confirmed=True)
        if mode == "changed":
            original.write_bytes(b"changed")
        if mode == "link":
            original.rename(tmp_path / "other.wav")
            original.symlink_to(tmp_path / "other.wav")
        if mode == "expired":
            with pytest.MonkeyPatch.context() as m:
                m.setattr(time, "time", lambda: 9999999999)
                assert cleanup.process(tmp_path)
        else:
            assert cleanup.process(tmp_path)
        assert not cleanup.process(tmp_path)
        assert next(n.client.music.iterdir()).exists()
        if mode in {"changed", "link", "expired"}:
            assert raw.exists() and original.exists()
            assert cleanup.status()[uid] == "blocked"
        else:
            assert not raw.exists() and original.exists() == (mode == "upload")
            assert cleanup.status()[uid] == "removed"


@pytest.mark.skipif(
    os.getenv("LIBSYNC_BROWSER_TEST") != "1" or not shutil.which("ffmpeg"),
    reason="requires Chromium + FFmpeg",
)
def test_assisted_browser_roundtrip(tmp_path):
    from playwright.sync_api import expect, sync_playwright
    from test_sync_browser import cluster

    with cluster() as dsn:
        hub = Hub(tmp_path / "test", dsn)
        stage, uid = library(hub, tmp_path)
        with running(catalog.serve(hub, "private")) as port:
            initialize(tmp_path / "client", "one", port)
            n = Client(tmp_path / "client", "private")
            with running(desk.serve(n)) as ui, sync_playwright() as pw:
                browser = pw.chromium.launch(channel=os.getenv("LIBSYNC_BROWSER_CHANNEL"))
                page = browser.new_page(viewport={"width": 1150, "height": 780})
                page.set_default_timeout(6500)
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{ui}/rekordbox")
                page.get_by_text("Prepare on this Mac", exact=True).click()
                expect(page.locator("#owner")).to_have_text("Preparing on one")

                def inspect(raw):
                    page.locator("#xml").set_input_files(
                        {"name": "native.xml", "mimeType": "application/xml", "buffer": raw}
                    )

                inspect(EMPTY)
                page.locator("#preview").click()
                page.get_by_text("Sync & prepare import", exact=True).click()
                expect(page.locator("#plan")).to_contain_text("Assisted import")
                folder = next((n.root / "rekordbox").glob("review-*"))
                doc = ET.fromstring((folder / "libsync.xml").read_bytes())
                doc.find("PRODUCT").set("Name", "rekordbox")
                inspect(ET.tostring(doc))
                page.get_by_text("Publish verified matches", exact=True).click()
                expect(page.locator("#tracks")).to_contain_text("Verified")
                assert not Prep(hub).status()["published"][uid].get("signoff")
                filing = stage.filing(1, [dict(uid=uid, playlists=[["Night"]])])
                stage.file_batch(filing["token"])
                page.locator("#refresh").click()
                expect(page.locator("#revision")).to_contain_text("revision 2")
                page.locator("#tracks input").first.check()
                page.locator("#preview").click()
                page.get_by_text("Sync & prepare import", exact=True).click()
                expect(page.locator("#plan")).to_contain_text("Review extra membership")
                playlist = doc.find("PLAYLISTS/NODE/NODE/NODE")
                root = doc.find("PLAYLISTS/NODE")
                root.remove(root[0])
                playlist.set("Name", "Night")
                root.append(playlist)
                inspect(ET.tostring(doc))
                page.get_by_text("Publish verified matches", exact=True).click()
                page.get_by_text("Review readiness", exact=True).click()
                for check in page.locator("#tracks details input").all():
                    check.check()
                page.get_by_text("Sign off for this revision", exact=True).click()
                expect(page.locator("#revision")).to_contain_text("1 ready here")
                assert not errors
                browser.close()
