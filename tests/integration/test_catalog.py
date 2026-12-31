"""Browser gateway + real API over loopback. All stores are disposable."""

import hashlib
import io
import json
import os
import threading
from uuid import uuid4

import pytest
import requests

from libsync import catalog, viewer
from libsync.hub import IMPORT_DEVICE, Hub


@pytest.fixture()
def library(tmp_path):
    hub = Hub(tmp_path)
    data = b"test media"
    digest = hashlib.sha256(data).hexdigest()
    hub.upload(digest, io.BytesIO(data), len(data))
    tracks = {
        str(uuid4()): dict(name=name + ".mp3", sha256=digest, tags={"title": name, **tags})
        for name, tags in [("First", {}), ("Second", {}), ("Pending", {"review": "pending"})]
    }
    hub.commit({**hub.state(), "tracks": tracks, "device": "test"})
    with catalog.serve(hub, "secret") as api, viewer.serve(api.server_port, "secret") as web:
        for server in (api, web):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield hub, f"http://127.0.0.1:{web.server_port}", f"http://127.0.0.1:{api.server_port}"
        finally:
            web.shutdown()
            api.shutdown()


def test_gateway(library):
    hub, url, api = library
    assert requests.get(api + "/catalog").status_code == 401
    assert requests.get(url + "/state").status_code == 404
    assert requests.get(url + "/catalog", headers={"Host": "other"}).status_code == 403
    a, b, c = requests.get(url + "/catalog").json()["tracks"]
    r = requests.get(url + "/play/" + a, headers={"Range": "bytes=0-3"})
    assert (
        r.status_code == 206 and r.content == b"test" and r.headers["Content-Type"] == "audio/mpeg"
    )
    assert requests.get(url + "/cover/" + b).status_code == 204
    payload = {"revision": 1, "ids": [a, b], "changes": {"labels": "slow"}}
    headers = {"X-libsync": "1"}
    assert requests.post(url + "/edit", json=payload).status_code == 400
    assert (
        requests.post(
            url + "/edit", json=payload, headers={**headers, "Origin": "https://other.invalid"}
        ).status_code
        == 403
    )

    def post(**options):
        return requests.post(url + "/edit", headers=headers, json={**payload, **options})

    assert post(changes={"spotify": "wrong"}).status_code == 400
    assert post(changes={"review": "dismissed"}).status_code == 400
    assert post().json() == {"revision": 2}
    assert post().status_code == 409
    assert post(revision=2, ids=[c], changes={"review": "approved"}).json() == {"revision": 3}
    assert "labels" not in hub.state(1)["tracks"][a]["tags"]
    assert requests.get(url + "/catalog").json()["tracks"][b]["tags"]["labels"] == "slow"
    assert requests.get(url + "/history").json()[0]["revision"] == 3


@pytest.mark.skipif(os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires browser")
def test_gateway_browser(library):
    from playwright.sync_api import expect, sync_playwright

    hub, url, _ = library
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.getenv("LIBSYNC_BROWSER_CHANNEL"))
        page = browser.new_page()
        page.goto(url)
        rows = page.locator(".track")
        expect(rows).to_have_count(2)
        rows.first.focus()
        page.keyboard.press("Shift+ArrowDown")
        page.keyboard.press("e")
        page.locator('[name="labels"]').fill("new label", timeout=3000)
        page.keyboard.press("Control+Enter")
        expect(page.locator("#revision")).to_have_text("Revision 2")
        assert (
            sum(t["tags"].get("labels") == "new label" for t in hub.state()["tracks"].values()) == 2
        )
        browser.close()


def test_cached_playback_after_disconnect(library, tmp_path):
    hub, _, api = library
    uid, track = next(iter(hub.state()["tracks"].items()))
    with viewer.serve(int(api.rsplit(":", 1)[1]), "secret", cache=tmp_path / "blobs") as web:
        threading.Thread(target=web.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{web.server_port}"
        try:
            assert requests.get(url + "/catalog").json()["tracks"][uid]["sha256"] == track["sha256"]
            web.base = "http://127.0.0.1:0"
            r = requests.get(url + "/play/" + uid, headers={"Range": "bytes=5-"})
            assert r.status_code == 206 and r.content == b"media"
            assert r.headers["Content-Range"] == "bytes 5-9/10"
            assert (
                requests.get(url + "/play/" + uid, headers={"Range": "bytes=100-"}).status_code
                == 416
            )
            assert requests.get(url + "/cover/" + uid).status_code == 204
            assert requests.get(url + "/play/" + str(uuid4())).status_code == 502
        finally:
            web.shutdown()


def test_imported_labels_are_independent_and_bulk_edits_preserve_differences(library):
    hub, url, _ = library
    state = hub.state()
    a, b, _ = state["tracks"]
    original = " /* disco / House */"
    state["tracks"][a]["tags"]["comments"] = original
    state["tracks"][b]["tags"]["labels"] = "deep"
    hub.commit({**state, "device": "fixture"})
    assert requests.get(url + "/catalog").json()["tracks"][a]["tags"]["labels"] == "disco, House"

    def change(**values):
        return requests.post(
            url + "/edit",
            headers={"X-libsync": "1"},
            json={"ids": [a, b], "revision": hub.state()["revision"], "changes": values},
        )

    assert change(add_labels="house, pop").json()["labels"] == {
        a: "disco, House, pop",
        b: "deep, house, pop",
    }
    assert change(remove_labels="POP").json()["labels"] == {a: "disco, House", b: "deep, house"}
    assert hub.state()["tracks"][a]["tags"]["comments"] == original
    assert change(labels="duplicate", add_labels="bad").status_code == 400


def test_offline_snapshot_never_posts_to_hub(library, tmp_path):
    hub, _, api = library
    (tmp_path / "backups").mkdir()
    with (tmp_path / "backups" / "catalog.json.gz").open("wb") as stream:
        hub.backup(stream)
    with viewer.serve(int(api.rsplit(":", 1)[1]), "secret", cache=tmp_path / "blobs") as web:
        viewer.open_snapshot(web, tmp_path)
        threading.Thread(target=web.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{web.server_port}"
        try:
            data = requests.get(url + "/catalog").json()
            assert data["offline"] and data["revision"] == 1
            uid = next(iter(data["tracks"]))
            assert requests.get(url + "/play/" + uid).content == b"test media"
            assert requests.get(url + "/history").json()[0]["revision"] == 1
            r = requests.post(
                url + "/edit",
                headers={"X-libsync": "1"},
                json={"ids": [uid], "revision": 1, "changes": {"rating": "4"}},
            )
            assert r.status_code == 403 and hub.state()["revision"] == 1
        finally:
            web.shutdown()


def test_viewer_assets_are_allowlisted(library, tmp_path, monkeypatch):
    _, url, _ = library
    csp = requests.get(url + "/").headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "style-src 'self'" in csp
    monkeypatch.setattr(viewer, "__file__", str(tmp_path / "viewer.py"))
    for name in ("tree", "filters", "table", "studio", "spotify"):
        for ext in ("css", "js"):
            asset = f"{name}.{ext}"
            (tmp_path / asset).write_text(asset)
            r = requests.get(url + "/" + asset)
            assert r.status_code == 200 and r.text == asset
            assert r.headers["Content-Type"].startswith(
                "text/css" if ext == "css" else "text/javascript"
            )
            assert r.headers["X-Content-Type-Options"] == "nosniff"
    (tmp_path / "secret.js").write_text("private")
    for path in ("/secret.js", "/tree.js.bak", "/viewer.py", "/tree%2fsecret.js"):
        assert requests.get(url + path).status_code == 404
    assert (
        requests.get(url + "/tree.js", headers={"Origin": "https://other.invalid"}).status_code
        == 403
    )
    assert requests.post(url + "/tree.js").status_code == 400


def test_snapshot_reloads_after_sync_and_preserves_newer_live_media(library, tmp_path):
    hub, _, api = library
    backups = tmp_path / "backups"
    backups.mkdir()
    archive = backups / "catalog.json.gz"
    with viewer.serve(int(api.rsplit(":", 1)[1]), "secret", cache=tmp_path / "blobs") as web:
        threading.Thread(target=web.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{web.server_port}"
        try:
            assert requests.get(url + "/snapshot").status_code == 404
            archive.write_bytes(b"broken")
            assert requests.get(url + "/snapshot").status_code == 404
            with archive.open("wb") as stream:
                hub.backup(stream)
            original = requests.get(url + "/snapshot").json()
            assert original["offline"] and original["revision"] == 1
            uid = next(iter(original["tracks"]))
            assert requests.get(url + "/play/" + uid).content == b"test media"
            new = b"replacement"
            sha = hashlib.sha256(new).hexdigest()
            hub.upload(sha, io.BytesIO(new), len(new))
            state = hub.state()
            state["tracks"][uid]["sha256"] = sha
            hub.commit({**state, "device": "test"})
            assert requests.get(url + "/catalog").json()["revision"] == 2
            web.base = "http://127.0.0.1:0"
            # Force a cold read of an older snapshot after a live response.
            with (backups / "new").open("wb") as stream:
                hub.backup(stream, revision=1)
            (backups / "new").replace(archive)
            assert requests.get(url + "/snapshot").json() == original
            assert requests.get(url + "/play/" + uid).content == new
            with (backups / "new").open("wb") as stream:
                hub.backup(stream)
            (backups / "new").replace(archive)
            assert requests.get(url + "/snapshot").json()["revision"] == 2
        finally:
            web.shutdown()


def test_catalog_import_fields_and_tree_match_offline(tmp_path):
    hub = Hub(tmp_path)
    data = b"placeholder"
    digest = hashlib.sha256(data).hexdigest()
    hub.upload(digest, io.BytesIO(data), len(data))
    uid = str(uuid4())
    path = "Folder / A / B"
    tags = {
        "album": "current",
        "playlists": json.dumps([path]),
        "attributes": json.dumps(
            {
                "Location": "private",
                "Album": "previous",
                "TotalTime": "361",
                "DateAdded": "2025-01-31",
                "Year": "2024",
                "PlayCount": "0",
                "BitRate": "320",
                "TrackNumber": "7",
                "Composer": "Composer",
                "Colour": "blue",
                "Label": "Sample",
                "Mix": "Dub",
                "SampleRate": "44100",
            }
        ),
    }
    tracks = {uid: dict(name="test.mp3", sha256=digest, tags=tags)}
    folders = [["Folder"], ["Folder", "Empty"]]
    playlists = [dict(parts=["Folder", "A / B"], path=path, ids=[uid, uid])]
    sidecar = dict(playlists=playlists, folders=folders, source_checksums={}, playlist_mappings=[])
    hub.commit({**hub.state(), "device": IMPORT_DEVICE, "tracks": tracks}, import_catalog=sidecar)
    (tmp_path / "backups").mkdir()
    with (tmp_path / "backups" / "catalog.json.gz").open("wb") as stream:
        hub.backup(stream)
    with (
        catalog.serve(hub, "test") as api,
        viewer.serve(api.server_port, "test", cache=hub.blobs) as web,
    ):
        for server in (api, web):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{web.server_port}"
        try:
            live = requests.get(url + "/catalog").json()
            assert live["folders"] == folders and live["playlists"] == playlists
            assert live["tracks"][uid]["tags"] == {
                "album": "current",
                "duration": "361",
                "added": "2025-01-31",
                "year": "2024",
                "plays": "0",
                "bitrate": "320",
                "trackNumber": "7",
                "composer": "Composer",
                "color": "blue",
                "label": "Sample",
                "mix": "Dub",
                "sampleRate": "44100",
                "labels": "",
            }
            assert requests.get(url + "/snapshot").json() == {**live, "offline": True}
            viewer.open_snapshot(web, tmp_path)
            assert requests.get(url + "/catalog").json() == {**live, "offline": True}
        finally:
            web.shutdown()
            api.shutdown()


@pytest.mark.skipif(os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires browser")
def test_bulk_picker_browser(library):
    """Mark two tracks, browse shared and partial tags, and commit only explicit saves."""
    from playwright.sync_api import expect, sync_playwright

    hub, url, _ = library
    state = hub.state()
    by_title = {item["tags"]["title"]: item["tags"] for item in state["tracks"].values()}
    by_title["First"].update(labels="warm, deep", genre="House")
    by_title["Second"].update(labels="warm")
    hub.commit({**state, "device": "test"})
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.getenv("LIBSYNC_BROWSER_CHANNEL"))
        page = browser.new_page(viewport={"width": 390, "height": 745})
        page.set_default_timeout(3500)
        page.goto(url)
        page.locator(".track").first.focus()
        press = page.keyboard.press
        press("Shift+ArrowDown")
        press("t")
        search = page.locator("#tagSearch")
        draft = page.locator('input[name="labels"]')
        expect(search).to_be_focused()
        expect(page.locator("#detail")).to_have_text("First · Second")
        expect(page.locator("#tagList span")).to_have_text(["all", "1/2"])
        expect(page.locator("#genres option")).to_have_attribute("value", "House")
        press("ArrowDown")
        press("ArrowDown")
        press("Enter")
        expect(draft).to_have_value("deep")
        search.fill("dee")
        press("Enter")
        expect(draft).to_have_value("")
        search.fill("dee")
        press("Enter")
        expect(draft).to_have_value("deep")
        search.fill("bright")
        press("Enter")
        expect(draft).to_have_value("deep, bright")
        search.fill("bri")
        press("Control+Enter")
        expect(page.locator("#failure")).to_contain_text("Choose a tag")
        assert hub.state()["revision"] == 2
        press("Escape")
        expect(search).to_have_value("")
        press("Control+Enter")
        expect(page.locator("#revision")).to_have_text("Revision 3")
        press("e")
        page.locator("#modeLabel label").filter(has_text="Remove").click()
        search.fill("war")
        press("Enter")
        expect(draft).to_have_value("warm")
        press("Control+Enter")
        expect(page.locator("#revision")).to_have_text("Revision 4")
        saved = {item["tags"]["title"]: item["tags"] for item in hub.state()["tracks"].values()}
        assert saved["First"]["labels"] == saved["Second"]["labels"] == "deep, bright"
        assert "labels" not in saved["Pending"]
        browser.close()


def test_session_rejects_stale_or_unsafe_patches(library):
    hub, url, _ = library
    initial = hub.state()
    first, second, _ = initial["tracks"]

    def save(patches, revision=1):
        return requests.post(
            url + "/edit",
            headers={"X-libsync": "1"},
            json={"revision": revision, "patches": patches},
        )

    for bad in [
        {"rating": "6"},
        {"labels": 1},
        {"review": "approved"},
        {"spotify": "x"},
        {"genre": "a" * 4097},
        {},
    ]:
        assert save({first: {"genre": "House"}, second: bad}).status_code == 400
        assert hub.state() == initial
    assert save({first: {"rating": "5"}, second: {"labels": "warm"}}).json() == {"revision": 2}
    assert save({first: {"rating": "1"}}).status_code == 409
    assert hub.state()["tracks"][first]["tags"]["rating"] == "5"
    assert hub.state(1) == initial


@pytest.mark.skipif(os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires browser")
@pytest.mark.parametrize("width", [1440, 390])
def test_studio_session(library, width):
    from playwright.sync_api import expect, sync_playwright

    hub, url, _ = library
    state = hub.state()
    ids = {v["tags"]["title"]: k for k, v in state["tracks"].items()}
    state["tracks"][ids["First"]]["tags"].update(comments="/* warm / house */", spotify="keep")
    state["tracks"][ids["Second"]]["tags"].update(labels="deep")
    hub.commit({**state, "device": "lab"})
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("LIBSYNC_BROWSER_CHANNEL"))
        p = browser.new_page(viewport={"width": width, "height": 800})
        errors = []
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.set_default_timeout(3000)
        p.goto(url)
        key = p.keyboard.press
        p.locator(".track").first.focus()
        key("Shift+ArrowDown")
        key("b")
        tag = p.locator('[data-tag-key="warm"].applyTag')
        expect(tag).to_have_attribute("aria-pressed", "mixed")
        tag.click()
        expect(tag).to_have_attribute("aria-pressed", "true")
        p.locator("#draftUndo").click()
        expect(tag).to_have_attribute("aria-pressed", "mixed")
        p.locator("#draftRedo").click()
        p.locator("#genreDraft").fill("Disco")
        p.locator("#setGenre").click()
        p.locator("#clearMarks").click()
        p.locator("#priorTarget").click()
        p.locator('[aria-label="Pin deep"]').click()
        key("Shift+1")
        key("5")
        expect(p.locator("#inspect")).to_have_text("Review 2")
        assert hub.state()["revision"] == 2
        p.locator("#inspect").click()
        expect(p.locator(".diff")).to_have_count(2)
        p.locator("#commitDraft").click()
        expect(p.locator("#draftReview")).not_to_be_visible()
        assert hub.state()["revision"] == 3
        saved = hub.state()["tracks"]
        a = saved[ids["First"]]["tags"]
        b = saved[ids["Second"]]["tags"]
        assert a["labels"] == "warm, house, deep" and a["rating"] == "5"
        assert a["comments"] == "/* warm / house */" and a["spotify"] == "keep"
        assert b["labels"] == "deep, warm" and "rating" not in b
        assert a["genre"] == b["genre"] == "Disco"
        assert saved[ids["Pending"]] == state["tracks"][ids["Pending"]]
        assert not errors
        browser.close()


@pytest.mark.skipif(os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires browser")
def test_draft_conflicts_and_saved_filter(library):
    from playwright.sync_api import expect, sync_playwright

    hub, url, _ = library
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("LIBSYNC_BROWSER_CHANNEL"))
        p = browser.new_page()
        p.set_default_timeout(3500)
        p.goto(url)
        p.locator(".track").first.focus()
        key = p.keyboard.press
        key("f")
        p.locator("#needs").select_option("rating")
        p.locator("#savedFilters").click()
        p.locator("#presetName").fill("Rate these")
        p.locator("#storePreset").click()
        p.reload()
        p.locator("#filterToggle").click()
        p.locator("#savedFilters").click()
        p.get_by_role("button", name="Rate these", exact=True).click()
        expect(p.locator("#needs")).to_have_value("rating")
        key("b")
        key("4")
        key("ArrowDown")
        key("5")
        key("Control+Enter")
        state = hub.state()
        first, second = sorted(
            [t["tags"] for t in state["tracks"].values() if "review" not in t["tags"]],
            key=lambda t: t["title"],
        )
        first["rating"] = "2"
        second["genre"] = "New"
        hub.commit({**state, "device": "other"})
        p.locator("#commitDraft").click()
        expect(p.locator("#draftError")).to_contain_text("Conflicting")
        expect(p.locator("#commitDraft")).to_be_disabled()
        p.get_by_role("button", name="Revert First").click()
        p.locator("#commitDraft").click()
        expect(p.locator("#draftReview")).not_to_be_visible()
        tags = {v["tags"]["title"]: v["tags"] for v in hub.state()["tracks"].values()}
        assert tags["First"]["rating"] == "2"
        assert tags["Second"]["genre"] == "New" and tags["Second"]["rating"] == "5"
        assert hub.state()["revision"] == 3
        browser.close()


@pytest.mark.skipif(os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires browser")
def test_reuse_tag_set_rate_and_discard(library):
    from playwright.sync_api import expect, sync_playwright

    hub, url, _ = library
    state = hub.state()
    first, second = sorted(
        [t["tags"] for t in state["tracks"].values() if "review" not in t["tags"]],
        key=lambda t: t["title"],
    )
    first["labels"] = "warm, deep"
    second["labels"] = "Deep, bright"
    hub.commit({**state, "device": "lab"})
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("LIBSYNC_BROWSER_CHANNEL"))
        p = browser.new_page()
        p.goto(url)
        p.locator("#studioToggle").click()
        p.locator("#openSets").click()
        p.locator("#setName").fill("Late")
        p.locator("#saveSet").click()
        p.locator("#closeSets").click()
        p.reload()
        p.locator("#studioToggle").click()
        p.locator("#rateNext").check()
        p.keyboard.press("4")
        expect(p.locator("#targetName")).to_have_text("Second")
        p.locator("#openSets").click()
        p.locator(".useSet").click()
        p.locator("#inspect").click()
        expect(p.locator(".diffLine ins")).to_have_text(["4", "Deep, bright, warm"])
        p.locator("#discardDraft").click()
        expect(p.locator("#draftReview")).to_be_visible()
        p.locator("#discardDraft").click()
        expect(p.locator("#inspect")).to_be_disabled()
        assert hub.state()["revision"] == 2
        browser.close()


@pytest.mark.skipif(os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires browser")
@pytest.mark.parametrize("width", [1320, 390])
def test_command_palette_and_saved_history(library, width):
    from playwright.sync_api import expect, sync_playwright

    hub, url, _ = library
    errors = []
    with sync_playwright() as pw:
        browser = (
            pw.webkit.launch()
            if os.getenv("LIBSYNC_WEBKIT")
            else pw.chromium.launch(channel=os.getenv("LIBSYNC_BROWSER_CHANNEL"))
        )
        p = browser.new_page(viewport={"width": width, "height": 820})
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.set_default_timeout(4000)
        p.goto(url)
        press = p.keyboard.press
        p.locator(".track").first.click()
        press("Control+Shift+k")
        expect(p.locator("#commandSearch")).to_be_focused()
        p.locator("#commandSearch").fill("edit comments")
        press("Enter")
        expect(p.locator("#editor")).to_be_visible()
        p.locator('[name="comments"]').fill("A new comment")
        press("Control+Enter")
        expect(p.locator("#editor")).to_be_hidden()
        assert hub.state()["revision"] == 2
        p.locator("#search").fill("look")
        press("Control+z")
        expect(p.locator("#log")).to_be_hidden()
        p.locator("#search").fill("")
        p.locator(".track").first.focus()
        press("Control+z")
        expect(p.locator("#reverseFields")).to_contain_text("A new comment")
        expect(p.locator("#reverseCancel")).to_be_focused()
        press("Escape")
        assert hub.state()["revision"] == 2
        p.reload()
        p.locator("#history").click()
        p.locator("#savedUndo").click()
        p.locator("#reverseConfirm").click()
        expect(p.locator("#reverse")).to_be_hidden()
        assert hub.state()["tracks"] == hub.state(1)["tracks"]
        p.locator(".track").first.focus()
        press("Control+Shift+z")
        expect(p.locator("#reverseConfirm")).to_have_text("Confirm redo")
        p.locator("#reverseConfirm").click()
        expect(p.locator("#reverse")).to_be_hidden()
        assert hub.state()["tracks"] == hub.state(2)["tracks"]
        p.locator(".track").first.focus()
        press("b")
        press("4")
        press("Control+z")
        expect(p.locator("#draftRedo")).to_be_enabled()
        expect(p.locator("#log")).to_be_hidden()
        press("Control+Shift+z")
        expect(p.locator("#draftUndo")).to_be_enabled()
        p.locator("#history").click()
        expect(p.locator("#historyHint")).to_contain_text("tagging draft")
        expect(p.locator("#savedUndo")).to_be_hidden()
        assert hub.state()["revision"] == 4
        p.locator("#closeHistory").click()
        p.locator("#commands").click()
        p.locator("#commandSearch").fill("tagging draft")
        expect(p.locator("#commandList")).to_contain_text("Undo")
        press("Escape")
        assert not errors
        browser.close()


@pytest.mark.skipif(os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires browser")
def test_command_rejects_stale_preview(library):
    from playwright.sync_api import expect, sync_playwright

    hub, url, _ = library
    uid = next(iter(hub.state()["tracks"]))
    catalog.edit(hub, dict(revision=1, ids=[uid], changes={"genre": "House"}))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("LIBSYNC_BROWSER_CHANNEL"))
        p = browser.new_page()
        p.goto(url)
        p.locator(".track").first.focus()
        p.keyboard.press("Meta+z")
        expect(p.locator("#reverse")).to_be_visible()
        catalog.edit(hub, dict(revision=2, ids=[uid], changes={"genre": "Dub"}))
        p.locator("#reverseConfirm").click()
        expect(p.locator("#reverseError")).to_contain_text("Library changed")
        expect(p.locator("#reverseConfirm")).to_be_disabled()
        assert hub.state()["tracks"][uid]["tags"]["genre"] == "Dub"
        browser.close()


@pytest.mark.skipif(os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires browser")
def test_playlist_interactions(library, monkeypatch):
    monkeypatch.delenv("LIBSYNC_EXTENDED_RULES", raising=False)
    from playwright.sync_api import expect, sync_playwright

    hub, url, _ = library
    errors = []
    with sync_playwright() as pw:
        webkit = os.getenv("LIBSYNC_WEBKIT")
        browser = pw.webkit.launch() if webkit else pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1250, "height": 780})
        page.set_default_timeout(4000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url)
        row = page.locator("#rows .track")
        dialog = page.locator("#listEdit")
        press = page.keyboard.press

        def action(label):
            page.get_by_role("menuitem", name=label).click()

        def apply(rev, preview=True):
            if preview:
                dialog.get_by_text("Preview changes").click()
            expect(page.locator("#listDiff")).to_be_visible()
            assert hub.state()["revision"] == rev - 1
            dialog.get_by_text("Apply changes").click()
            expect(page.locator("#revision")).to_have_text("Revision " + str(rev))

        row.first.click()
        press("Shift+l")
        dialog.get_by_label("Name").fill("Night")
        apply(2)
        expect(page.locator("#title")).to_have_text("Night")
        page.locator("#views button").first.click()
        tree = page.get_by_role("treeitem", name="Night", exact=True)
        expect(row).to_have_count(2)
        if webkit:
            row.first.click()
            press("l")
            apply(3)
        else:
            row.first.drag_to(tree)
            apply(3, False)
        row.last.click(button="right")
        action("Add to playlist")
        apply(4)
        tree.click()
        expect(row).to_have_count(2)
        if webkit:
            row.last.click()
            press("Shift+r")
            apply(5)
        else:
            row.last.drag_to(row.first, target_position={"x": 65, "y": 3})
            apply(5, False)
        expect(row.first).to_contain_text("Second")
        row.first.focus()
        press("Shift+F10")
        action("Remove from playlist")
        dialog.get_by_text("Preview changes").click()
        expect(page.locator("#listDiff")).to_contain_text("Second")
        expect(page.locator("#listDiff")).to_be_visible()
        press("Escape")
        assert hub.state()["revision"] == 5
        row.first.focus()
        press("Shift+Backspace")
        apply(6)
        expect(row).to_have_count(1)
        press("Control+z")
        page.locator("#reverseConfirm").click()
        expect(row).to_have_count(2)
        tree.click(button="right")
        expect(page.get_by_role("menuitem", name="Rename or move")).to_be_visible()
        page.mouse.click(1, 1)
        expect(page.locator("#listMenu")).to_be_hidden()
        page.locator("#views button").first.click()
        tree.focus()
        press("F2")
        expect(dialog.get_by_label("Name")).to_have_value("Night")
        dialog.get_by_label("Name").fill("Club / early")
        apply(8)
        page.locator("#createList").click()
        action("New smart playlist")
        dialog.get_by_label("Name").fill("New favorites")
        dialog.get_by_label("Field", exact=True).select_option("year")
        expect(dialog.get_by_label("Comparison").locator("option")).to_have_text(["is"])
        dialog.get_by_label("Field", exact=True).select_option("title")
        expect(dialog.get_by_label("Comparison").locator("option")).to_have_text(
            ["is", "contains", "excludes"]
        )
        dialog.get_by_label("Condition value").fill("First")
        apply(9)
        expect(row).to_have_count(1)
        expect(row.first).to_contain_text("First")
        page.reload()
        page.get_by_role("treeitem", name="New favorites").click()
        expect(row).to_have_count(1)
        page.set_viewport_size({"width": 390, "height": 820})
        page.locator("#playlistMenu").click()
        action("Edit smart rules")
        dialog.get_by_label("Condition value").fill("Second")
        assert dialog.evaluate("el=>el.scrollWidth<=el.clientWidth")
        # The next revision rebuilds the server's cached catalog with the flag on.
        monkeypatch.setenv("LIBSYNC_EXTENDED_RULES", "1")
        apply(10)
        expect(row.first).to_contain_text("Second")
        page.set_viewport_size({"width": 1250, "height": 780})
        page.reload()
        page.locator("#createList").click()
        action("New smart playlist")
        dialog.get_by_label("Field", exact=True).select_option("year")
        expect(dialog.get_by_label("Comparison").locator("option")).to_have_text(
            ["is", "is not", "greater than", "less than"]
        )
        assert not errors
        browser.close()
