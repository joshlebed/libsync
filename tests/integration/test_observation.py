"""Check explicit snapshots against generated audio, a local client and both hub interfaces."""

import hashlib
import io
import json
import shutil
import xml.etree.ElementTree as ET
from uuid import uuid4

import pytest
import requests
from mutagen.id3 import APIC, ID3, TDRC
from test_hosted import HOST, IDENTITY, ORIGIN, OWNER, running
from test_library_sync import sync
from test_native import library
from test_staging import browser, session

from libsync import catalog, desk, observation_store
from libsync.client import Client, initialize
from libsync.hub import Hub, Problem
from libsync.library_state import dashboard
from libsync.observation import capture, project_xml
from libsync.prep import Prep


def xml(folder, name, year="1999"):
    root = ET.fromstring(
        '<DJ_PLAYLISTS><PRODUCT Name="rekordbox"/><COLLECTION Entries="1"/>'
        '<PLAYLISTS><NODE Type="0" Count="1"><NODE Type="1" Name="Night" Entries="1">'
        '<TRACK Key="81"/></NODE></NODE></PLAYLISTS></DJ_PLAYLISTS>'
    )
    ET.SubElement(
        root.find("COLLECTION"), "TRACK", TrackID="81", Location=(folder / name).as_uri(), Year=year
    )
    return ET.tostring(root)


def client_for(path, server):
    initialize(path, path.name, server.server_port)
    client = Client(path, "secret")
    sync(client)
    return client


def test_original_collection_and_permissions(tmp_path):
    hub = Hub(tmp_path / "hub")
    sha = hashlib.sha256(b"fixture").hexdigest()
    hub.upload(sha, io.BytesIO(b"fixture"), 7)
    uid = str(uuid4())
    name = "test.mp3"
    tags = dict(
        rekordbox_id="17",
        attributes=json.dumps({"Year": "2001", "Location": "privatepath"}),
        cues="[]",
        tempo="[]",
    )
    hub.commit(
        {**hub.state(), "device": "lab", "tracks": {uid: dict(sha256=sha, name=name, tags=tags)}}
    )
    server = catalog.serve(hub, "secret")
    with running(server), running(catalog.browser_server(hub, HOST, OWNER)) as site:
        client = client_for(tmp_path / "alpha", server)
        state = hub.state()
        baseline = client.read()
        ledger = Prep(hub).status()
        token = client.preview()["token"]
        before = dashboard(hub)
        assert before["tracks"][0]["source"] == "Original import" and not before["devices"]
        capture(client, xml(client.music, name))
        after = dashboard(hub)
        t = after["tracks"][0]
        assert t["differences"] == ["year"] and t["fields"]["year"] == "2001"
        assert t["issues"] == ["metadata", "playlists", "unreadable", "unverified"]
        assert t["copies"][0]["native"]["id"] == "81"
        assert not t["published"] and not t["signed"]
        assert t["copies"][0]["registration"] == "present"
        assert requests.get(site + "/observations").status_code == 403
        assert requests.get(site + "/library-state").status_code == 403
        assert (
            requests.post(
                site + "/observations", headers={**IDENTITY, "Origin": ORIGIN}, json={}
            ).status_code
            == 404
        )
        result = requests.get(site + "/observations", headers=IDENTITY)
        assert result.json() == after
        assert "privatepath" not in result.text and str(tmp_path) not in result.text
        assert requests.get(site + "/library-state", headers=IDENTITY).status_code == 200
        desk_server = desk.serve(client)
        with running(desk_server) as base:
            assert (
                requests.post(base + "/api/observations", headers={"X-libsync": "1"}).status_code
                == 403
            )
            assert (
                requests.post(
                    base + "/api/observations",
                    headers={"X-libsync": "1", "Origin": base},
                    data=b"bad",
                ).status_code
                == 409
            )
        assert dashboard(hub) == after
        assert client._preview[0] == token and hub.state() == state
        assert Prep(hub).status() == ledger and client.read() == baseline
        assert (client.music / name).read_bytes() == b"fixture"
        catalog.edit(hub, dict(revision=1, ids=[uid], changes={"rating": "3"}))
        assert dashboard(hub)["devices"][0]["stale"]
        capture(client)
        new = dashboard(hub)["devices"][0]
        assert new["xml"] == after["devices"][0]["xml"]
        assert new["checkpoint"] == 1 and new["revision"] == 2 and not new["stale"]
        assert new["changes"] == [
            dict(name=name, kind="tags", decision=False, direction="server", field="tag:rating")
        ]
        client.save(pending={"test": True})
        with pytest.raises(ValueError, match="Interrupted"):
            capture(client)
        assert dashboard(hub)["devices"][0] == new
        # Reusing a path must not associate stale XML or file scans with a new UUID.
        hub.commit(
            {**hub.state(), "device": "fixture", "tracks": {str(uuid4()): state["tracks"][uid]}}
        )
        copy = dashboard(hub)["tracks"][0]["copies"][0]
        assert copy["file"] == copy["registration"] == "unknown" and copy["native"] is None


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires generated MP3s")
def test_distinguishes_device_edits_from_sync_and_verification(tmp_path):
    hub = Hub(tmp_path / "hub")
    stage, uid = library(hub, tmp_path)
    server = catalog.serve(hub, "secret")
    with running(server):
        first, second = (client_for(tmp_path / n, server) for n in ("first", "second"))
        filename = hub.state()["tracks"][uid]["name"]
        track = second.music / filename
        tags = ID3(track)
        tags.add(TDRC(encoding=3, text=["2001"]))
        tags.add(APIC(mime="image/jpeg", type=3, data=b"fixture-cover"))
        tags.save(track)
        capture(first)
        capture(second, xml(second.music, filename))
        data = dashboard(hub)
        t = data["tracks"][0]
        assert t["source"] == "Staging" and set(t["differences"]) == {"art", "year"}
        a, b = t["copies"]
        assert t["across"] == ["MP3 availability or bytes"]
        assert a["file"] == "matches" and a["registration"] == "unknown"
        assert b["file"] == "changed" and b["tags"]["fields"]["year"] == "2001"
        assert data["devices"][1]["changes"] == [
            dict(name=filename, kind="replace", decision=True, direction="", field="sha256")
        ]
        assert stage.status()["items"][0]["devices"] == []
        assert second.read()["pending"] is None
        assert b"fixture-cover" in track.read_bytes()
        assert "fixture-cover" not in json.dumps(data)
        assert hub.state()["revision"] == 1
        changed = ET.fromstring(xml(first.music, filename, "2001"))
        ET.SubElement(changed.find("COLLECTION/TRACK"), "TEMPO", Bpm="128")
        changed.find("PLAYLISTS/NODE/NODE").set("Name", "Day")
        capture(first, ET.tostring(changed))
        compared = dashboard(hub)["tracks"][0]
        assert compared["across"] == [
            "MP3 availability or bytes",
            "playlist positions or membership",
            "XML metadata",
            "cues or grid",
        ]
        assert {"devices", "playlists", "metadata", "prep", "art"} <= set(compared["issues"])
        assert not Prep(hub).status()["published"]


def test_ambiguous_paths_and_unrelated_exports(tmp_path):
    with pytest.raises(ValueError, match="No XML locations"):
        project_xml(xml(tmp_path / "other", "name.mp3"), tmp_path, ["name.mp3"])
    doc = ET.fromstring(xml(tmp_path, "name.mp3"))
    entries = doc.find("COLLECTION")
    entries.set("Entries", "2")
    entries.append(ET.Element("TRACK", {**entries[0].attrib, "TrackID": "2"}))
    report = project_xml(ET.tostring(doc), tmp_path, ["name.mp3"])
    assert report["tracks"] == {"name.mp3": None}
    doc.find("PRODUCT").set("Name", "libsync")
    with pytest.raises(ValueError, match="collection export"):
        project_xml(ET.tostring(doc), tmp_path, ["name.mp3"])


def test_invalid_or_stale_report_never_replaces_last_scan(tmp_path):
    hub = Hub(tmp_path)
    record = dict(
        version=1,
        hub=hub.id,
        device="alpha",
        revision=0,
        checkpoint=None,
        lastSync=None,
        changes=[],
        files={},
        xml=None,
    )
    observation_store.save(hub, record)
    before = observation_store.load(hub)
    for bad in (
        dict(device="../folder"),
        dict(xml={}),
        dict(raw="secret"),
        dict(files={"/Users/example": {}}),
    ):
        with pytest.raises(ValueError):
            observation_store.save(hub, {**record, **bad})
    with pytest.raises(Problem):
        observation_store.save(hub, dict(record, revision=1))
    assert observation_store.load(hub) == before


@browser
def test_browser_scan_and_hosted_state(tmp_path):
    from playwright.sync_api import expect

    with session(tmp_path) as (page, stage, errors):
        server = catalog.serve(stage.hub, "secret")
        with running(server):
            client = client_for(tmp_path / "alpha", server)
            track = next(iter(stage.hub.state()["tracks"].values()))
            name = track["name"]
            with running(desk.serve(client)) as url:
                page.goto(url + "/library-state")
                expect(page.locator("#detail")).to_contain_text("No published prep")
                page.locator("#scan").click()
                expect(page.locator("#result")).to_contain_text("files checked")
                page.locator("#xml").set_input_files(
                    {
                        "name": "library.xml",
                        "mimeType": "text/xml",
                        "buffer": xml(client.music, name),
                    }
                )
                page.locator("#scan").click()
                expect(page.locator("#result")).to_contain_text("XML inspected")
                expect(page.locator("#devices")).to_contain_text("alpha")
            page.goto("/library-state")
            expect(page.locator("#scanBox")).to_be_hidden()
            expect(page.locator("#devices")).to_contain_text("alpha")
            page.locator('#overview button[data-key="devices"]').click()
            expect(page.locator("#list")).to_contain_text("No tracks match")
            page.locator('#overview button[data-key="all"]').click()
            page.locator("#query").fill(name)
            expect(page.locator("#detail")).to_contain_text("ID 81")
            page.locator("#filter").select_option("unverified")
            expect(page.locator("#detail")).to_contain_text(name)
            for width in (1200, 390):
                page.set_viewport_size(dict(width=width, height=840))
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            assert not errors


@browser
def test_saved_review_browser(tmp_path):
    from playwright.sync_api import expect

    with session(tmp_path) as (page, stage, errors):
        page.goto("/library-state")
        page.get_by_role("button", name="Reconcile fields").click()
        page.get_by_label("Field", exact=True).select_option("labels")
        page.get_by_label("Target", exact=True).select_option("catalog")
        page.get_by_label("Intended value").fill("Warm-up")
        page.get_by_role("button", name="Add to batch").click()
        page.locator("#queue").click()
        page.get_by_role("button", name="Save preview").click()
        expect(page.locator("#reviewHeading")).to_contain_text("preview")
        before = stage.hub.state()
        page.reload()
        page.locator("#plans").click()
        page.locator("#reviewBody button").first.click()
        page.get_by_role("button", name="Approve this plan").click()
        expect(page.locator("#reviewHeading")).to_contain_text("waiting")
        page.get_by_role("button", name="Confirm verified values").click()
        expect(page.locator("#reviewHeading")).to_contain_text("verified")
        assert stage.hub.state()["revision"] == before["revision"] + 1
        page.set_viewport_size(dict(width=390, height=820))
        assert page.locator("#review").evaluate("el=>el.scrollWidth<=el.clientWidth")
        assert not errors
