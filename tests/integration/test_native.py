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
        initial = second.observe(EMPTY)["tracks"][uid]
        assert initial["issues"] == ["sync first"] and not initial["changed"]
        target = package_for(second, uid)
        assert str(second.client.music) in target.find("COLLECTION/TRACK").get("Location")
        assert len(target.findall(".//TEMPO")) == 2
        assert target.find(".//POSITION_MARK").get("Name") == "Loop"
        # Without audio properties the native importer can reanalyze and lose all marks.
        attrs = target.find("COLLECTION/TRACK").attrib
        assert attrs["AverageBpm"] == "124.0"
        assert attrs["Kind"] == "MP3 File" and attrs["BitRate"] == "320"
        assert int(attrs["Size"]) == next(second.client.music.iterdir()).stat().st_size
        assert int(attrs["TotalTime"]) > 0 and int(attrs["SampleRate"]) > 0
        second_xml = ET.tostring(target)
        target.find(".//TEMPO").set("Bpm", "129.2")
        conflict = second.observe(ET.tostring(target))
        assert conflict["valid"] == [] and conflict["outstanding"] == [uid]
        assert conflict["tracks"][uid]["issues"] == ["cue or grid conflict"]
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
    from test_hosted import HOST, IDENTITY, ORIGIN, OWNER
    from test_hosted import running as hosted
    from test_sync_browser import cluster

    with cluster() as dsn:
        hub = Hub(tmp_path / "test", dsn)
        stage, uid = library(hub, tmp_path)
        with running(catalog.serve(hub, "private")) as port:
            initialize(tmp_path / "client", "one", port)
            n = Client(tmp_path / "client", "private")
            with (
                running(desk.serve(n, web_origin=ORIGIN)) as ui,
                hosted(catalog.browser_server(hub, HOST, OWNER)) as url,
                sync_playwright() as pw,
            ):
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

                page.locator("#clear").click()
                inspect(EMPTY)
                expect(page.locator("#report")).to_contain_text("1 to sync")
                expect(page.locator("#count")).to_contain_text("0 of 1")
                expect(page.locator("#preview")).to_be_disabled()
                page.locator("#needed").click()
                page.locator("#preview").click()
                page.get_by_text("Sync & prepare import", exact=True).click()
                expect(page.locator("#plan")).to_contain_text("Assisted import")
                expect(page.locator("#preview")).to_be_disabled()
                expect(page.locator("#next")).to_contain_text("Finish importing")
                page.locator("#refresh").click()
                expect(page.locator("#lastBatch")).to_contain_text("Show in Finder")
                folder = next((n.root / "rekordbox").glob("review-*"))
                doc = ET.fromstring((folder / "libsync.xml").read_bytes())
                doc.find("PRODUCT").set("Name", "rekordbox")
                page.locator("#fullScan").check()
                inspect(ET.tostring(doc))
                expect(page.locator("#report")).to_contain_text("Library State refreshed")
                expect(page.locator("#report")).to_contain_text("no additions needed")
                page.locator("#fullScan").uncheck()
                page.get_by_text("Publish verified matches", exact=True).click()
                expect(page.locator("#tracks")).to_contain_text("Verified")
                receipt = hub.state()["tracks"][uid]["tags"]["receipt"]
                link = page.get_by_text("File in Staging ↗", exact=True)
                expect(link).to_have_attribute("href", f"{ORIGIN}/#staging/{receipt}")

                def hosted_page(route):
                    req = route.request
                    assert req.method == "GET"
                    res = requests.get(url + req.url[len(ORIGIN) :], headers=IDENTITY, timeout=5)
                    route.fulfill(
                        status=res.status_code,
                        body=res.content,
                        content_type=res.headers["Content-Type"],
                    )

                page.context.route(ORIGIN + "/**", hosted_page)
                with page.context.expect_page(timeout=5000) as opened:
                    link.click()
                review = opened.value
                expect(review.locator("#stInspect")).to_contain_text("Artist - Title.wav")
                expect(review.locator("#stInspect")).to_contain_text("import / new batch")
                review.close()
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
                page.get_by_text("Preview USB playlist", exact=True).click()
                expect(page.locator("#setReview")).to_contain_text("No grid exported")
                page.get_by_text("Offline and USB checks", exact=False).first.click()
                page.once("dialog", lambda dialog: dialog.accept())
                page.get_by_text("Record Offline playback", exact=True).click()
                expect(page.locator("#tracks")).to_contain_text("Offline playback checked")
                ET.SubElement(doc.find("COLLECTION/TRACK"), "TEMPO", Inizio="0", Bpm="120.1")
                inspect(ET.tostring(doc))
                expect(page.locator("#revision")).to_contain_text("0 ready here")
                expect(page.locator("#tracks")).to_contain_text("Cue or grid edits detected")
                expect(page.get_by_text("Review readiness", exact=True)).to_have_count(0)
                assert Prep(hub).status()["published"][uid]["signoff"]
                page.set_viewport_size({"width": 375, "height": 800})
                assert page.evaluate("document.body.scrollWidth<=window.innerWidth")
                assert not errors
                browser.close()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg unavailable")
def test_signoff_follows_one_track_and_the_latest_native_export(tmp_path):
    hub = Hub(tmp_path / "hub")
    stage, uid = library(hub, tmp_path)
    stage.file_batch(stage.filing(1, [dict(uid=uid, playlists=[["Night"]])])["token"])
    checks = dict.fromkeys(("metadata", "spotify", "grid", "marks", "listen", "players"), True)
    with running(catalog.serve(hub, "private")) as port:
        initialize(tmp_path / "client", "one", port)
        n = Native(Client(tmp_path / "client", "private"))
        move(n, "claim")
        doc = package_for(n, uid)
        track = doc.find("COLLECTION/TRACK")
        segment = ET.SubElement(track, "TEMPO", Inizio="0", Bpm="124.0")
        raw = ET.tostring(doc)
        move(n, "verify", token=n.observe(raw)["token"])
        move(n, "check", uid=uid, checks=checks)
        receipt = Prep(hub).status()["published"][uid]
        assert receipt["signoff"]
        assert n.status()["entries"][0]["ready"]

        # A new arrival should never force rechecking a previously reviewed set.
        wav = tmp_path / "Another - Record.wav"
        tone(wav, 800)
        with wav.open("rb") as f:
            key = stage.receive(wav.name, f, wav.stat().st_size)["id"]
        assert stage.process_one()
        row = stage.row(key)
        plan = stage.preview([{"id": key, "version": row["version"]}])
        added = stage.commit(plan["token"])["ids"][0]
        assert not n.status()["synced"]
        assert next(x for x in n.status()["entries"] if x["uid"] == uid)["ready"]
        assert next(x for x in stage.status()["items"] if x.get("uid") == uid)["devices"][0][
            "ready"
        ]
        with pytest.raises(ValueError):
            move(n, "offer", nativeChecked=True)
        preview = move(n, "plan", ids=[added])
        move(n, "prepare", token=preview["token"])
        assert n.status()["package"] and not n.status()["baseline"]
        with pytest.raises(ValueError, match="fresh"):
            move(n, "plan", ids=[added])
        move(n, "verify", token=n.observe(raw)["token"])
        assert Prep(hub).status()["published"][uid]["signoff"] == receipt["signoff"]

        def record():
            return next(x for x in n.status()["entries"] if x["uid"] == uid)

        assert record()["ready"]
        assert n.observe(EMPTY)["tracks"][uid]["issues"] == ["missing"]
        assert not record()["ready"] and not record()["canCheck"]
        with pytest.raises(ValueError, match="latest"):
            move(n, "check", uid=uid, checks=checks)
        segment.set("Bpm", "124.2")
        changed = n.observe(ET.tostring(doc))
        assert changed["tracks"][uid]["changed"] and not record()["ready"]
        move(n, "verify", token=changed["token"])
        assert record()["canCheck"] and not record()["ready"]
        move(n, "check", uid=uid, checks=checks)
        assert record()["ready"]
        stage.file_batch(
            stage.filing(3, [dict(uid=uid, playlists=[["Night"]], labels="peak")])["token"]
        )
        assert not record()["ready"]
        assert not next(x for x in stage.status()["items"] if x.get("uid") == uid)["devices"][0][
            "ready"
        ]
        with pytest.raises(ValueError, match="current native export"):
            Prep(hub).apply(
                dict(
                    action="check",
                    hub=hub.id,
                    device="one",
                    generation=n.status()["generation"],
                    revision=4,
                    uid=uid,
                    checks=checks,
                )
            )


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg unavailable")
def test_interrupted_package_resume_and_integrity(tmp_path, monkeypatch):
    from libsync import import_jobs

    hub = Hub(tmp_path / "hub")
    _, uid = library(hub, tmp_path)
    with running(catalog.serve(hub, "private")) as port:
        initialize(tmp_path / "client", "one", port)
        n = Native(Client(tmp_path / "client", "private"))
        move(n, "claim")
        n.observe(EMPTY)
        plan = move(n, "plan", ids=[uid])

        def interrupt(*args, **kwargs):
            raise OSError("interrupted")

        with monkeypatch.context() as m:
            m.setattr(import_jobs, "package", interrupt)
            with pytest.raises(OSError):
                move(n, "prepare", token=plan["token"])
        n = Native(Client(tmp_path / "client", "private"))
        resume = n.status()["recovery"]
        assert resume["count"] == 1
        before = n.client.read()
        with pytest.raises(ValueError):
            move(n, "resumeImport", key="wrong")
        out = move(n, "resumeImport", key=resume["key"])
        path = Path(out["directory"])
        assert n.client.read() == before and uid in out["new"]
        n = Native(n.client)
        assert n.status()["package"] == path.name
        assert move(n, "resumeImport", key=resume["key"]) == out
        assert list(n.root.glob("review-*")) == [path]
        (path / "libsync.xml").write_text("changed")
        assert not n.status()["package"] and n.status()["importWarning"]
        with pytest.raises(ValueError):
            move(n, "resumeImport", key=resume["key"])


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg unavailable")
def test_hardware_evidence_belongs_to_signed_version_and_device(tmp_path):
    hub = Hub(tmp_path / "hub")
    stage, uid = library(hub, tmp_path)
    stage.file_batch(stage.filing(1, [dict(uid=uid, playlists=[["Night"]])])["token"])
    checks = dict.fromkeys(("metadata", "spotify", "grid", "marks", "listen", "players"), True)
    with running(catalog.serve(hub, "private")) as port:
        for name in ("one", "two"):
            initialize(tmp_path / name, name, port)
        n, b = [Native(Client(tmp_path / name, "private")) for name in ("one", "two")]
        move(n, "claim")
        doc = package_for(n, uid)
        track = doc.find("COLLECTION/TRACK")
        ET.SubElement(track, "TEMPO", Inizio="0", Bpm="122")
        cue = ET.SubElement(track, "POSITION_MARK", Type="0", Start="3", Num="0")

        def publish_test():
            observation = n.observe(ET.tostring(doc))
            move(n, "verify", token=observation["token"])

        def test(target, confirmed=True):
            move(
                n,
                "trial",
                uid=uid,
                test=target,
                confirmed=confirmed,
                usb="Test set",
                firmware="unknown",
            )

        def status():
            return n.status()["entries"][0]["trials"]

        publish_test()
        with pytest.raises(ValueError):
            test("Offline playback")
        move(n, "check", uid=uid, checks=checks)
        with pytest.raises(ValueError):
            test("CDJ-2000NXS")
        with pytest.raises(ValueError):
            test("Offline playback", False)
        test("Offline playback")
        preview = move(n, "preflight", playlist=["Night"])
        assert len(preview["rows"]) == 1 and not preview["rows"][0]["issues"]
        with pytest.raises(ValueError):
            test("CDJ-3000")
        test("USB export")
        with pytest.raises(ValueError):
            move(
                n,
                "trial",
                uid=uid,
                test="CDJ-3000",
                confirmed=True,
                usb="different",
                firmware="test",
            )
        for model in ("CDJ-2000NXS", "CDJ-3000"):
            test(model)
        assert len(status()["checks"]) == 4
        with pytest.raises(ValueError):
            test("USB cue return")
        cue.set("Start", "6")
        publish_test()
        assert not status()["checks"] and status()["canReturn"]
        test("USB cue return")
        assert status()["returned"] and not status()["canReturn"]
        assert not n.status()["entries"][0]["ready"]
        move(n, "check", uid=uid, checks=checks)
        test("Offline playback")
        file = next(n.client.music.iterdir())
        original = file.read_bytes()
        file.write_bytes(b"local edit")
        with pytest.raises(ValueError, match="audio"):
            test("CDJ-3000")
        with pytest.raises(ValueError, match="audio"):
            move(n, "offer", nativeChecked=True)
        file.write_bytes(original)
        move(n, "offer", nativeChecked=True)
        incoming = package_for(b, uid)
        claim = b.observe(ET.tostring(incoming))
        move(b, "accept", token=claim["token"], nativeChecked=True)
        received = b.status()["entries"][0]
        assert not received["ready"] and not received["trials"]["checks"]
        assert not received["trials"]["returned"]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg unavailable")
def test_reviewed_playlist_order_and_desktop_export(tmp_path):
    from test_library_sync import sync

    from libsync import viewer
    from libsync.catalog import edit

    hub = Hub(tmp_path / "hub")
    for index in range(2):
        folder = tmp_path / str(index)
        folder.mkdir()
        wav = folder / f"Test - Pulse {index}.wav"
        tone(wav, 300 + index * 90)
        stage = Staging(hub)
        with wav.open("rb") as f:
            stage.receive(wav.name, f, wav.stat().st_size, origin="upload")
        assert stage.process_one()
        row = next(r for r in stage.status()["items"] if r["state"] == "review")
        stage.commit(stage.preview([row])["token"])
    with running(catalog.serve(hub, "local")) as port:
        root = tmp_path / "mac"
        initialize(root, "mac", port)
        client = Client(root, "local")
        device = Native(client)
        move(device, "claim")
        sync(client)
        ids = list(hub.state()["tracks"])
        cmd = dict(
            revision=2,
            playlist=dict(parts=["import", "new batch"], op="move", ids=[ids[1]], position=1),
        )
        edit(hub, {**cmd, "confirm": edit(hub, cmd)["token"]})
        sync(client, "server")
        device.observe(EMPTY)
        batch = move(device, "prepare", token=move(device, "plan", ids=ids)["token"])
        doc = ET.parse(Path(batch["directory"]) / "libsync.xml")
        doc.find("PRODUCT").set("Name", "rekordbox")
        assert batch["playlists"][0]["ids"] == ids[::-1]
        assert set(device.observe(ET.tostring(doc.getroot()))["valid"]) == set(ids)
        playlist = doc.find(".//NODE[@Type='1']")
        playlist[:] = list(playlist)[::-1]
        assert not device.observe(ET.tostring(doc.getroot()))["valid"]
        with running(viewer.desktop(client, "https://fixture.invalid:8788")) as port:
            url = f"http://127.0.0.1:{port}"
            headers = {"Origin": url, "X-libsync": "1"}

            def export():
                return requests.post(
                    url + "/api/playlist",
                    headers=headers,
                    json={"parts": cmd["playlist"]["parts"], "revision": 3},
                )

            paths = export().json()["paths"]
            assert paths == [
                str(client.music / hub.state()["tracks"][uid]["name"]) for uid in ids[::-1]
            ]
            Path(paths[0]).unlink()
            assert export().status_code == 409


def test_intelligent_results_compare_native_ids_without_database_access(monkeypatch):
    from test_commands import playlist
    from test_desktop import installed

    monkeypatch.delenv("LIBSYNC_REKORDBOX_KEY_FILE", raising=False)
    with installed(monkeypatch) as (hub, mac, app, url):
        definition = dict(match="all", conditions=[dict(field="artist", op="is", value="Isla")])
        playlist(hub, "smart", ["Live"], rule=definition)
        n = Native(mac)
        assert not n.status()["ruleAccess"]
        assert n.observe(EMPTY)["ruleResults"] == [dict(parts=["Live"], status="missing")]
        doc = ET.fromstring(EMPTY)
        tracks = doc.find("COLLECTION")
        tracks.set("Entries", "2")
        for uid, artist in [("1", "Isla"), ("2", "Other")]:
            ET.SubElement(
                tracks,
                "TRACK",
                TrackID=uid,
                Artist=artist,
                Location=f"file://localhost/test/{uid}.mp3",
            )
        tree = doc.find("PLAYLISTS/NODE")
        tree.set("Count", "1")
        group = ET.SubElement(tree, "NODE", Name="Live", Type="1", Entries="1")
        entry = ET.SubElement(group, "TRACK", Key="1")
        row = n.observe(ET.tostring(doc))["ruleResults"][0]
        assert row["status"] == "match" and row["count"] == 1
        entry.set("Key", "2")
        group.set("Entries", "2")
        ET.SubElement(group, "TRACK", Key="2")
        row = n.observe(ET.tostring(doc))["ruleResults"][0]
        assert row["status"] == "different" and row["duplicates"] == 1
        assert row["missingIds"] == ["1"] and row["extraIds"] == ["2"]
