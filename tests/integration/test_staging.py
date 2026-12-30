"""Exercise intake using generated tones. No music, provider credentials or live hub required."""

import io
import json
import os
import shutil
import ssl
import subprocess
import threading
import zipfile
from contextlib import contextmanager

import pytest
import requests
from mutagen.mp3 import MP3
from PIL import Image
from test_hosted import HOST, IDENTITY, ORIGIN, OWNER, running

from libsync import catalog, cover_search
from libsync.exchange import INBOX
from libsync.hub import Hub, Problem, backup_states
from libsync.intake_audio import ffmpeg
from libsync.lab import tone
from libsync.staging import Staging

media = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg unavailable")
AUTH = {**IDENTITY, "Origin": ORIGIN, "X-libsync": "1"}


def picture():
    png = io.BytesIO()
    Image.new("RGB", (64, 64), "navy").save(png, "PNG")
    return png.getvalue()


def upload(stage, path, batch="test"):
    with path.open("rb") as f:
        return stage.upload(path.name, f, path.stat().st_size, batch)[0]


def preview(stage):
    return stage.preview([dict(id=r["id"], version=r["version"]) for r in stage.status()["items"]])


@media
def test_batch_rejects_playlist_folder_collisions_before_render(tmp_path):
    stage = Staging(Hub(tmp_path / "hub"))
    wav = tmp_path / "Artist - New.wav"
    tone(wav, 230)
    upload(stage, wav)
    assert stage.process_one()
    (row,) = stage.status()["items"]
    draft = row["draft"]
    draft["playlists"] = [["Sets"], ["Sets", "Night"]]
    stage.save_draft(row["id"], row["version"], draft)
    with pytest.raises(ValueError, match="New.*regular playlist"):
        preview(stage)
    assert stage.hub.state()["revision"] == 0
    assert not list(stage.hub.blobs.iterdir())


@media
def test_archive_and_review(tmp_path):
    stage = Staging(Hub(tmp_path / "hub"))
    wav = tmp_path / "one.wav"
    flac = tmp_path / "two.flac"
    tone(wav, 230)
    ffmpeg(wav, "-c:a", "flac", str(flac))
    tone(wav, 460)
    album = tmp_path / "album.zip"
    with zipfile.ZipFile(album, "w") as z:
        z.write(wav, "album/01 Artist - First.wav")
        z.write(flac, "album/Artist - Second.flac")
        z.writestr("album/cover.png", picture())
        z.writestr("__MACOSX/._track.mp3", b"junk")
    assert not upload(stage, album)["duplicate"]
    assert upload(stage, album)["duplicate"]
    assert stage.process_one() and stage.process_one() and not stage.process_one()
    stage = Staging(stage.hub)
    rows = stage.status()["items"]
    assert len(rows) == 2 and all(r.get("hasArt") for r in rows)
    key = rows[0]["id"]
    stale = preview(stage)
    other = rows[1]
    broken = json.loads(json.dumps(other["draft"]))
    broken["fields"]["year"] = "20"
    stage.save_draft(other["id"], other["version"], broken)
    with pytest.raises(ValueError, match="Use a four-digit year") as error:
        preview(stage)
    assert other["name"] in str(error.value)
    stage.save_draft(other["id"], stage.row(other["id"])["version"], other["draft"])
    assert stage.hub.state()["revision"] == 0
    row = stage.row(key)
    d = row["draft"]
    d["fields"].update(year="2026", genre="House", label="Local", labels="Warm")
    d["playlists"] = [["Sets", "Night"]]
    d["spotify"] = "spotify:track:" + "x" * 22
    stage.save_draft(key, row["version"], d)
    with pytest.raises(Problem):
        stage.save_draft(key, row["version"], d)
    with pytest.raises(Problem):
        stage.commit(stale["token"])
    reviewed = preview(stage)
    assert reviewed["changes"][0]["deleteSource"]
    assert reviewed["changes"][0]["playlists"] == [INBOX, ["Sets", "Night"]]
    interrupted = stage.row(key)
    assert stage.inbox_count() == 2
    result = stage.commit(reviewed["token"])
    assert stage.inbox_count() == 0
    # Simulate a crash after catalog admission but before marking the intake row.
    admitted = stage.row(key)

    def replace(row):
        with stage.hub.write() as db:
            db.execute("UPDATE libsync_intake SET payload=? WHERE id=?", (json.dumps(row), key))

    replace(interrupted)
    assert stage.inbox_count() == 0
    with pytest.raises(Problem):
        stage.save_draft(key, interrupted["version"], interrupted["draft"])
    replace(admitted)
    with pytest.raises(Problem):
        stage.commit(reviewed["token"])
    state = stage.hub.state()
    assert state["revision"] == 1 and len(state["tracks"]) == 2
    uid = result["ids"][0]
    track = state["tracks"][uid]
    assert track["tags"]["spotify"] == d["spotify"]
    mp3 = MP3(stage.hub.blob(track["sha256"]))
    assert round(mp3.info.bitrate / 1000) == 320
    assert str(mp3.tags["TDRC"]) == "2026" and mp3.tags.getall("APIC")[0].mime == "image/jpeg"
    assert (stage.root / key / "original").is_file() and flac.is_file()
    plans = stage.filing(1, [dict(uid=uid, playlists=[["Sets", "Night"]], labels="Peak")])
    assert plans["changes"][0]["before"] == [INBOX, ["Sets", "Night"]]
    assert stage.hub.state() == state
    assert stage.file_batch(plans["token"]) == {"revision": 2}
    with pytest.raises(Problem):
        stage.file_batch(plans["token"])
    backup = tmp_path / "save"
    with backup.open("wb") as f:
        stage.hub.backup(f)
    saved = list(backup_states(backup))[-1]
    assert saved["tracks"][uid]["tags"]["prep"] == "filed"
    lists = catalog.display_catalog(saved, {})["playlists"]
    assert [p["parts"] for p in lists if uid in p["ids"]] == [["Sets", "Night"]]


@media
def test_final_only_and_duplicate_detection(tmp_path):
    src = tmp_path / "Artist - Title.wav"
    tone(src, 800)
    mp3 = src.with_suffix(".mp3")
    ffmpeg(src, "-map_metadata", "-1", "-c:a", "libmp3lame", "-b:a", "320k", "-ac", "2", str(mp3))
    size = src.stat().st_size
    record = dict(
        name=src.name, id="ok", state="Completed, Succeeded", bytes=size, size=size, finished=True
    )

    class Worker:
        def transfers(self):
            return [
                {**record, "id": "x", "finished": False},
                {**record, "id": "y", "bytes": 5},
                {**record, "id": "z", "state": "Cancelled"},
                record,
            ]

    stage = Staging(Hub(tmp_path / "hub"))
    assert stage.discover(Worker(), tmp_path) == 1 and stage.discover(Worker(), tmp_path) == 0
    stage.process_one()
    row = stage.status()["items"][0]
    assert row["meta"]["reused"]
    upload(stage, mp3)
    stage.process_one()
    with pytest.raises(ValueError, match="unique filename"):
        preview(stage)
    d = row["draft"]
    d["name"] = "Alternate.mp3"
    stage.save_draft(row["id"], row["version"], d)
    with pytest.raises(ValueError, match="matches"):
        preview(stage)
    assert stage.hub.state()["revision"] == 0


def test_reject_archive_and_damage(tmp_path):
    stage = Staging(Hub(tmp_path / "hub"))
    for name in ("../escape.mp3", "/audio.mp3", "dir/../../x.mp3", r"a\b.mp3"):
        p = tmp_path / "album.zip"
        with zipfile.ZipFile(p, "w") as z:
            z.writestr(name, b"bad")
        with pytest.raises(ValueError):
            upload(stage, p)
    key = stage.receive("bad.mp3", io.BytesIO(b"bad"), 3)["id"]
    assert stage.process_one()
    row = stage.row(key)
    assert row["state"] == "error"
    assert stage.action(key, row["version"], "dismiss")["state"] == "dismissed"
    with pytest.raises(Problem):
        stage.action(key, row["version"], "retry")
    assert stage.action(key, stage.row(key)["version"], "restore")["state"] == "error"


@media
def test_routes(tmp_path, monkeypatch):
    hub = Hub(tmp_path / "hub")
    f = tmp_path / "Artist - Name.wav"
    tone(f, 300)
    server = catalog.browser_server(hub, HOST, OWNER)
    with running(server) as url:
        base = url + "/stage/"
        endpoint = base + "upload?name=Artist%20-%20Name.wav&batch=demo"
        data = f.read_bytes()
        for headers in [
            IDENTITY,
            {**AUTH, "X-libsync": "0"},
            {**AUTH, "Origin": "https://example.invalid"},
        ]:
            assert requests.post(endpoint, headers=headers, data=data).status_code == 403
        assert requests.post(endpoint, headers=AUTH, data=data).status_code == 202
        assert server.staging.process_one()
        assert requests.get(base + "count").status_code == 403
        assert requests.get(base + "count", headers=AUTH).json() == {"count": 1}
        assert requests.get(base + "status").status_code == 403
        row = requests.get(base + "status", headers=AUTH).json()["items"][0]
        key = row["id"]
        audio = requests.get(base + "play/" + key, headers={**AUTH, "Range": "bytes=0-29"})
        assert audio.status_code == 206 and len(audio.content) == 30
        assert requests.get(base + "original/" + key, headers=AUTH).status_code == 404
        assert requests.post(base + "draft", headers=AUTH, json={}).status_code == 400
        assert requests.post(
            base + "art",
            headers=AUTH,
            params={"id": key, "version": row["version"]},
            data=picture(),
        ).ok
        assert requests.get(base + "replacement/" + key, headers=AUTH).content.startswith(
            b"\xff\xd8"
        )
        with pytest.raises(ValueError):
            cover_search.cover("file:///private")
        monkeypatch.setattr(
            cover_search, "_read", lambda url, n: json.dumps({"recordings": []}).encode()
        )
        assert (
            requests.post(base + "lookup", headers=AUTH, json={"artist": "A", "title": "T"}).json()
            == []
        )
        planned = preview(server.staging)
        folder = server.staging.root / key
        (folder / (server.staging.row(key)["replacement"] + ".jpg")).write_bytes(b"changed")
        with pytest.raises(ValueError, match="Cover changed"):
            server.staging.commit(planned["token"])
        assert hub.state()["revision"] == 0


browser = pytest.mark.skipif(
    os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires Chromium + PostgreSQL"
)
GUARDED = "() => !window.dispatchEvent(new Event('beforeunload', {cancelable: true}))"


@contextmanager
def session(tmp_path):
    """A real TLS origin so WebKit and Chromium can upload binary request bodies."""
    from playwright.sync_api import sync_playwright
    from test_spotify_hub import library
    from test_sync_browser import cluster

    key, cert = tmp_path / "key", tmp_path / "cert"
    subprocess.run(
        [
            "openssl",
            "req",
            "-new",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            key,
            "-out",
            cert,
            "-days",
            "1",
            "-subj",
            "/CN=localhost",
        ],
        check=True,
        stderr=subprocess.PIPE,
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    with cluster() as dsn, sync_playwright() as pw:
        hub = library(tmp_path / "test", dsn)
        server = catalog.browser_server(hub, HOST, OWNER)
        server.host = f"127.0.0.1:{server.server_port}"
        server.socket = context.wrap_socket(server.socket, server_side=True)
        with running(server):
            stop = threading.Event()
            worker = threading.Thread(target=server.staging.run, args=(stop,), daemon=True)
            worker.start()
            errors = []
            try:
                browser = (
                    pw.webkit.launch()
                    if os.getenv("LIBSYNC_WEBKIT")
                    else pw.chromium.launch(channel=os.getenv("LIBSYNC_BROWSER_CHANNEL"))
                )
                page = browser.new_page(
                    viewport={"width": 1200, "height": 800},
                    base_url="https://" + server.host,
                    ignore_https_errors=True,
                    service_workers="block",
                    extra_http_headers={"Tailscale-User-Login": OWNER},
                )
                page.set_default_timeout(8000)
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                yield page, server.staging, errors
                browser.close()
            finally:
                stop.set()
                server.staging.wakeup.set()
                worker.join(3)


def field(page, name):
    return page.locator(f'#stInspect input[aria-label="{name}"]')


@media
@browser
def test_browser_upload_and_approval(tmp_path):
    from playwright.sync_api import expect

    f = tmp_path / "Artist - Song.wav"
    tone(f, 500)
    with session(tmp_path) as (page, stage, errors):
        hub = stage.hub
        page.goto("/#staging")
        expect(page.locator("#stRows")).to_contain_text("No matching arrivals")
        page.locator("#stFiles").set_input_files(str(f))
        expect(page.locator("#stInspect")).to_contain_text("Metadata")
        field(page, "Year").fill("2025")
        field(page, "Libsync tags").fill("Early")
        page.locator('#stInspect select[aria-label="Add playlist"]').select_option(index=1)
        page.locator("#stSave").click()
        expect(page.locator("#stAlert")).to_contain_text("Draft saved")
        page.locator("#stAll").click()
        page.locator("#stReview").click()
        expect(page.locator("#stPreview")).to_contain_text("2025")
        expect(page.locator("#stPreview")).to_contain_text("Crates / Morning")
        assert hub.state()["revision"] == 1
        page.locator("#stCommit").click()
        expect(page.locator("#stInspect")).to_contain_text("Approved on server")
        assert hub.state()["revision"] == 2
        page.locator("#stInspect").get_by_text("import / new batch ×", exact=True).click()
        page.locator("#stReview").click()
        expect(page.locator("#stPreview")).to_contain_text("After · Crates / Morning")
        page.locator("#stCommit").click()
        expect(page.locator("#stAlert")).to_contain_text("Saved revision 3")
        page.set_viewport_size({"width": 390, "height": 820})
        for selector in ["#intake", "#stInspect", "#stActions"]:
            assert page.locator(selector).evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        page.locator("#stClose").click()
        page.locator("#intakeMobile").click()
        expect(page.locator("#intake")).to_be_visible()
        assert not errors


@media
@browser
def test_folder_drop_cancel_and_audition(tmp_path):
    from playwright.sync_api import expect

    folder = tmp_path / "music"
    folder.mkdir()
    tone(folder / "A - One.wav", 440)
    tone(folder / "A - Two.wav", 520)
    (folder / "notes.txt").write_text("skip this")
    with session(tmp_path) as (page, stage, errors):
        page.goto("/#staging")
        expect(page.locator("#stRows")).to_contain_text("No matching arrivals")
        page.evaluate("""() => {
          const picker = document.createElement('input');
          picker.type = 'file'; picker.multiple = true; picker.id = 'testFolder';
          document.body.append(picker);
        }""")
        page.locator("#testFolder").set_input_files(sorted(folder.iterdir()))
        # Model a browser returning directory entries in pages, then cancel between files.
        page.evaluate("""() => {
          const original = window.fetch;
          let sent = false;
          window.fetch = async (...args) => {
            if (sent && args[0] === '/stage/status') {
              window.fetch = original;
              document.getElementById('stStop').click();
            }
            const res = await original(...args);
            if (args[0].startsWith('/stage/upload?')) sent = true;
            return res;
          };
          const pages = Array.from(document.getElementById('testFolder').files,
            f => [{isFile:true, file:ok=>ok(f)}]);
          const dir = {isDirectory:true, createReader:()=>({readEntries:ok=>ok(pages.shift()||[])})};
          const ev = new Event('drop', {bubbles:true, cancelable:true});
          Object.defineProperty(ev, 'dataTransfer', {value:{files:[],items:[{webkitGetAsEntry:()=>dir}]}});
          document.getElementById('stDrop').dispatchEvent(ev);
        }""")
        expect(page.locator("#stAlert")).to_contain_text("1 staged · 1 cancelled")
        assert [r["name"] for r in stage.status()["items"]] == ["A - One.wav"]
        page.locator("#stFolder").set_input_files(folder)
        expect(page.locator("#stAlert")).to_contain_text("1 staged · 1 previously received")
        expect(page.locator("#stRows .stSuccess")).to_have_count(2)
        # Loop a muted, generated tone. Refresh redraws the inspector for the same receipt.
        player = page.locator("#stInspect audio")
        player.evaluate("e=>{window.sample=e; e.muted=true; e.loop=true; return e.play()}")
        page.locator("#stRefresh").click()
        expect(page.locator("#stRefresh")).to_be_enabled()
        assert player.evaluate("e=>e===window.sample && !e.paused")
        page.locator("#stRows > div:not(.current) button").click()
        assert player.evaluate("e=>e!==window.sample && window.sample.paused")
        assert stage.hub.state()["revision"] == 1 and not errors


@media
@browser
def test_browser_keeps_drafts(tmp_path):
    from playwright.sync_api import expect

    f = tmp_path / "Artist - Song.wav"
    tone(f, 500)
    with session(tmp_path) as (page, stage, errors):

        def saved():
            expect(page.locator("#stSave")).to_have_text("Saved")
            return stage.status()["items"][0]["draft"]

        def edit_elsewhere(genre):
            row = stage.row(key)
            row["draft"]["fields"]["genre"] = genre
            stage.save_draft(key, row["version"], row["draft"])

        page.goto("/#staging")
        page.locator("#stFiles").set_input_files(str(f))
        expect(page.locator("#stInspect")).to_contain_text("Metadata")
        key = stage.status()["items"][0]["id"]
        # Typing is saved without a click, and leaving early is guarded until it lands.
        field(page, "Year").fill("2025")
        assert page.evaluate(GUARDED)
        assert saved()["fields"]["year"] == "2025"
        assert not page.evaluate(GUARDED)
        # Edits made after an earlier save must reach the hub too.
        field(page, "Year").fill("2024")
        field(page, "Genre").fill("House")
        assert saved()["fields"] | {"year": "2024", "genre": "House"} == saved()["fields"]
        # A version moved by the hub alone is not a conflict.
        with stage.lock:
            stage._save(stage.row(key))
        field(page, "Album").fill("Night Tools")
        assert saved()["fields"]["album"] == "Night Tools"
        expect(page.locator("#stInspect")).not_to_contain_text("Another device")
        # A real conflict overwrites neither side until the reviewer chooses.
        edit_elsewhere("Techno")
        field(page, "Year").fill("2022")
        expect(page.locator("#stInspect")).to_contain_text("Another device also changed this draft")
        expect(page.locator("#stInspect .stBatch")).to_contain_text("Genre")
        assert (
            stage.row(key)["draft"]["fields"] | {"genre": "Techno", "year": "2024"}
            == (stage.row(key)["draft"]["fields"])
        )
        expect(field(page, "Year")).to_have_value("2022")
        page.get_by_role("button", name="Keep my edits").click()
        expect(page.locator("#stAlert")).to_contain_text("Draft saved")
        assert saved()["fields"] | {"genre": "House", "year": "2022"} == saved()["fields"]
        # The button is gone after the redraw. Focus stays on this track for the keyboard.
        expect(page.locator("#stRows .current button")).to_be_focused()
        edit_elsewhere("Disco")
        field(page, "Year").fill("2021")
        # Reject artwork chosen before the final save uncovers a conflict.
        page.locator("#stInspect input[type=file]").set_input_files(
            {"name": "cover.png", "mimeType": "image/png", "buffer": picture()}
        )
        page.get_by_role("button", name="Use the other version").click()
        assert not stage.row(key).get("replacement")
        expect(field(page, "Genre")).to_have_value("Disco")
        expect(field(page, "Year")).to_have_value("2022")
        assert saved()["fields"]["genre"] == "Disco"
        # A draft the hub cannot accept yet never traps the reviewer or loses the edit.
        field(page, "MP3 filename").fill("")
        expect(page.locator("#stRows")).to_contain_text("Enter a valid working filename")
        page.locator("#stClose").click()
        expect(page.locator("#intake")).to_be_hidden()
        expect(page.locator("#notice")).to_contain_text("1 staging draft not saved")
        assert page.evaluate(GUARDED)
        page.locator("#intakeOpen").click()
        expect(field(page, "MP3 filename")).to_have_value("")
        page.get_by_role("button", name="Use artist and title").click()
        expect(field(page, "MP3 filename")).to_have_value("Artist - Song.mp3")
        assert saved()["name"] == "Artist - Song.mp3"
        # A dropped connection keeps the edit and says so.
        page.route("**/stage/draft", lambda r: r.abort())
        field(page, "Label").fill("Local")
        expect(page.locator("#stRows")).to_contain_text("Not saved")
        page.unroute("**/stage/draft")
        page.locator("#stSave").click()
        expect(page.locator("#stAlert")).to_contain_text("Draft saved")
        assert saved()["fields"]["label"] == "Local"
        # An invalid draft needs an explicit discard. Failed requests preserve the edit.
        field(page, "MP3 filename").fill("")
        aside = page.locator("#stInspect").get_by_role("button", name="Set aside")
        aside.click()
        discard = page.get_by_role("button", name="Discard unsaved edits and set aside")
        expect(discard).to_be_visible()
        assert stage.row(key)["state"] == "review"
        page.route("**/stage/action", lambda r: r.abort())
        discard.click()
        expect(page.locator("#stAlert")).to_contain_text("unreachable")
        expect(field(page, "MP3 filename")).to_have_value("")
        page.unroute("**/stage/action")
        aside.click()
        discard.click()
        expect(page.locator("#stAlert")).to_contain_text("Nothing was deleted")
        expect(page.locator("#stHidden")).to_have_text("Set aside · 1")
        page.locator("#stAlert").get_by_role("button", name="Undo").click()
        expect(page.locator("#stInspect")).to_contain_text("Metadata")
        expect(field(page, "Label")).to_have_value("Local")
        assert stage.hub.state()["revision"] == 1
        # Closed, the sidebar count still follows the hub, and a new page starts with it.
        page.locator("#stClose").click()
        expect(page.locator("#intakeCount")).to_have_text("1")
        stage.action(key, stage.row(key)["version"], "dismiss")
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(page.locator("#intakeCount")).to_have_text("0")
        expect(page.locator("#intakeMobile")).to_have_attribute(
            "aria-label", "Staging · 0 in inbox"
        )
        stage.action(key, stage.row(key)["version"], "restore")
        page.goto("/")
        expect(page.locator("#intakeCount")).to_have_text("1")
        expect(page.locator("#intakeMobile")).to_have_attribute(
            "aria-label", "Staging · 1 in inbox"
        )
        expect(page.locator("#intake")).to_be_hidden()
        assert not errors


@media
@browser
def test_browser_batch_review_and_filing(tmp_path):
    from playwright.sync_api import expect

    one, two = tmp_path / "Artist - One.wav", tmp_path / "Artist - Two.wav"
    tone(one, 330)
    tone(two, 550)
    broken = tmp_path / "broken.zip"
    broken.write_bytes(b"not an archive")
    with session(tmp_path) as (page, stage, errors):
        hub = stage.hub
        preview = page.locator("#stPreview")

        def drafts():
            return {r["name"]: r["draft"]["fields"] for r in stage.status()["items"]}

        page.goto("/#staging")
        expect(page.locator("#stRows")).to_contain_text("No matching arrivals")
        expect(page.locator("#stAll")).to_be_disabled()
        # One bad file is named and the rest of the batch still arrives.
        page.locator("#stFiles").set_input_files([str(broken), str(one), str(two)])
        expect(page.locator("#stAlert")).to_contain_text("2 staged · 1 failed · broken.zip")
        expect(page.locator("#stRows .stSuccess")).to_have_count(2)
        expect(page.locator("#stInbox")).to_have_text("Inbox · 2")
        expect(page.locator("#stInspect h2")).to_have_text("Artist - One.wav")
        page.set_viewport_size({"width": 390, "height": 820})
        expect(page.locator("#stNext")).to_be_disabled()
        page.locator("#stPrev").click()
        expect(page.locator("#stInspect h2")).to_have_text("Artist - Two.wav")
        expect(page.locator("#stPrev")).to_be_disabled()
        page.locator("#stNext").click()
        expect(page.locator("#stInspect h2")).to_have_text("Artist - One.wav")
        page.locator("#stSearch").fill("Two")
        expect(page.locator("#stPrev")).to_be_disabled()
        page.locator("#stNext").click()
        expect(page.locator("#stInspect h2")).to_have_text("Artist - Two.wav")
        expect(page.locator("#stNext")).to_be_disabled()
        page.locator("#stSearch").fill("")
        page.locator("#stNext").click()
        assert page.locator("#stLeft .stBar").evaluate("e=>e.scrollWidth<=e.clientWidth")
        page.set_viewport_size({"width": 1200, "height": 800})
        # One arrival needs no checkbox, and still gets a preview first.
        expect(page.locator("#stReview")).to_have_text("Review this track")
        # WebKit can leave the dialog itself focused when a pointer activates a button.
        page.locator("#intake").evaluate("d=>{ d.focus(); d.querySelector('#stReview').click() }")
        expect(preview.locator("h2")).to_contain_text("1 track ·")
        # Focus lands on the preview to read it, never on the approve button.
        expect(preview).to_be_focused()
        page.locator("#intake").evaluate("d=>{ d.focus(); d.querySelector('#stReturn').click() }")
        expect(page.locator("#stRows .current button")).to_be_focused()
        # A draft that would fail review is named before anything is sent.
        field(page, "Artist").fill("")
        expect(page.locator("#stInspect")).to_contain_text("Before review · Add artist and title")
        page.locator("#stAll").click()
        expect(page.locator("#stSelection")).to_have_text("2 selected")
        page.locator("#stReview").click()
        expect(page.locator("#stAlert")).to_contain_text(
            "1 of 2 selected need attention. One · Add artist and title."
        )
        expect(preview).to_be_hidden()
        page.locator("#stAlert").get_by_role("button", name="Review the 1 ready").click()
        expect(preview.locator("h2")).to_contain_text("1 track ·")
        expect(preview).to_contain_text("Artist - Two.mp3")
        page.locator("#stReturn").click()
        # Step between drafts from the keyboard without leaving the field.
        field(page, "Artist").fill("Artist")
        field(page, "Album").fill("Night Tools")
        field(page, "Libsync tags").fill("Warm")
        field(page, "Year").fill("2026")
        page.keyboard.press("Alt+ArrowUp")
        expect(page.locator("#stInspect h2")).to_have_text("Artist - Two.wav")
        expect(field(page, "Year")).to_be_focused()
        field(page, "Year").fill("2019")
        page.keyboard.press("Alt+ArrowDown")
        expect(page.locator("#stInspect h2")).to_have_text("Artist - One.wav")
        # A click on plain text leaves no control focused. The shortcuts still work.
        page.locator("#stInspect h2").click()
        page.keyboard.press("Alt+ArrowUp")
        expect(page.locator("#stInspect h2")).to_have_text("Artist - Two.wav")
        page.keyboard.press("Alt+ArrowDown")
        expect(page.locator("#stInspect h2")).to_have_text("Artist - One.wav")
        # Shared release details copy to the selection without replacing a manual value.
        page.locator("#stAll").click()
        page.locator("#stInspect summary").click()
        for label in ("Album", "Year", "Libsync tags"):
            page.locator("#stInspect .stBatch label", has_text=label + " · ").locator(
                "input"
            ).check()
        page.get_by_role("button", name="Apply to 1 draft").click()
        expect(page.locator("#stAlert")).to_contain_text("Updated 1 draft · kept 1 existing value")
        assert (
            drafts()["Artist - Two.wav"]
            | {
                "album": "Night Tools",
                "labels": "Warm",
                "year": "2019",
            }
            == (drafts()["Artist - Two.wav"])
        )
        assert drafts()["Artist - One.wav"]["year"] == "2026"
        # The selection survives a look at another tab.
        page.locator("#stHidden").click()
        page.locator("#stInbox").click()
        expect(page.locator("#stSelection")).to_have_text("2 selected")
        # Drop one track from the preview, then approve the whole batch.
        page.keyboard.press("Control+Enter")
        expect(preview.locator("h2")).to_contain_text("2 tracks ·")
        expect(preview).to_contain_text("Removal requested for 2 lossless sources")
        preview.locator("article", has_text="Artist - Two.mp3").get_by_role(
            "button", name="Remove from batch"
        ).click()
        expect(preview.locator("h2")).to_contain_text("1 track ·")
        page.locator("#stReturn").click()
        page.locator("#stAll").click()
        page.locator("#stReview").click()
        expect(preview.locator("h2")).to_contain_text("2 tracks ·")
        assert hub.state()["revision"] == 1
        page.locator("#stCommit").click()
        expect(page.locator("#stInspect")).to_contain_text("Approved on server")
        expect(page.locator("#stAdmitted")).to_have_text("Rekordbox prep · 2")
        # File the batch together. Nothing changes until the filing is approved.
        page.locator("#stAll").click()
        batch = page.locator("#stInspect .stBatch")
        expect(batch).to_contain_text("2 selected tracks")
        expect(batch).to_contain_text("no current verified Rekordbox export")
        batch.get_by_role("button", name="Remove import / new batch from 2").click()
        expect(page.locator("#stHelp")).not_to_contain_text("Save")
        # Leaving a track in no playlist is allowed, and the preview says so.
        page.locator("#stReview").click()
        expect(preview).to_contain_text("2 tracks will be in no playlist after this filing.")
        page.locator("#stReturn").click()
        page.locator(
            '#stInspect select[aria-label="Add a playlist to selected tracks"]'
        ).select_option(label="Crates / Morning")
        expect(page.locator("#stRows .stWarn")).to_have_count(2)
        # Filing edits outlive a refresh, a newer revision and a reload.
        page.locator("#stRefresh").click()
        expect(page.locator("#stRows .stWarn")).to_have_count(2)
        state = hub.state()
        uid = next(k for k, t in state["tracks"].items() if t["name"] == "file0.mp3")
        state["tracks"][uid]["tags"]["genre"] = "Changed elsewhere"
        hub.commit({**state, "device": "another device"})
        page.locator("#stReview").click()
        expect(preview.locator("h2")).to_have_text("2 tracks · revision 3")
        expect(preview).to_contain_text("After · Crates / Morning")
        expect(preview).not_to_contain_text("no playlist after this filing")
        page.locator("#stReturn").click()
        assert page.evaluate(GUARDED)
        page.once("dialog", lambda dialog: dialog.accept())
        page.reload()
        expect(page.locator("#stRows")).to_contain_text("No matching arrivals")
        page.locator("#stAdmitted").click()
        expect(page.locator("#stRows .stWarn")).to_have_count(2)
        expect(page.locator("#stSelection")).to_have_text("2 selected")
        assert hub.state()["revision"] == 3
        page.locator("#stReview").click()
        page.locator("#stCommit").click()
        expect(page.locator("#stAlert")).to_contain_text("Saved revision 4 · 2 tracks filed.")
        filed = [t["tags"] for t in hub.state()["tracks"].values() if t["tags"].get("receipt")]
        assert [t["prep"] for t in filed] == ["filed", "filed"]
        assert all(json.loads(t["filing"]) == [["Crates", "Morning"]] for t in filed)
        expect(page.locator("#stRows .stWarn")).to_have_count(0)
        assert page.evaluate("sessionStorage.getItem('libsync.staging.filing')") is None
        assert not page.evaluate(GUARDED)
        # A receipt link opens its arrival whether or not Staging is already open.
        first, second = (r["id"] for r in stage.status()["items"])
        page.evaluate("id => { location.hash = '#staging/' + id }", second)
        expect(page.locator("#stRows .current")).to_have_attribute("data-id", second)
        page.locator("#stClose").click()
        page.evaluate("id => { location.hash = '#staging/' + id }", first)
        expect(page.locator("#stRows .current")).to_have_attribute("data-id", first)
        expect(page.locator("#stAdmitted")).to_have_attribute("aria-pressed", "true")
        page.evaluate("location.hash = '#staging/' + '0'.repeat(64)")
        expect(page.locator("#stAlert")).to_contain_text("That arrival is unavailable")
        assert not errors


@media
@browser
def test_stale_approval_never_switches_to_the_next_arrival(tmp_path):
    from playwright.sync_api import expect

    with session(tmp_path) as (page, stage, errors):
        # Keep a second draft in the inbox when another device approves the first.
        for name, frequency in (("One", 440), ("Two", 660)):
            path = tmp_path / f"Artist - {name}.wav"
            tone(path, frequency)
            upload(stage, path)
        page.goto("/#staging")
        expect(page.locator("#stRows input")).to_have_count(2)
        first, second = stage.status()["items"]
        page.locator("#stReview").click()
        expect(page.locator("#stPreview")).to_contain_text(first["name"])
        other = stage.preview([dict(id=first["id"], version=first["version"])])
        stage.commit(other["token"])
        page.locator("#stCommit").click()
        expect(page.locator("#stAlert")).to_contain_text("Check your selection")
        expect(page.locator("#stPreview")).to_be_hidden()
        expect(page.locator("#stInspect")).to_contain_text(second["name"])
        assert stage.row(second["id"])["state"] == "review"
        assert stage.hub.state()["revision"] == 2
        assert not errors
