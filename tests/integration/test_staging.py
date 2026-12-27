"""Exercise intake using generated tones. No music, provider credentials or live hub required."""

import io
import json
import os
import shutil
import threading
import zipfile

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
    result = stage.commit(reviewed["token"])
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
        (folder / "replacement.jpg").write_bytes(b"changed")
        with pytest.raises(ValueError, match="Cover changed"):
            server.staging.commit(planned["token"])
        assert hub.state()["revision"] == 0


@media
@pytest.mark.skipif(
    os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires Chromium + PostgreSQL"
)
def test_browser_upload_and_approval(tmp_path):
    from playwright.sync_api import expect, sync_playwright
    from test_spotify_hub import library
    from test_sync_browser import cluster

    f = tmp_path / "Artist - Song.wav"
    tone(f, 500)
    with cluster() as dsn, sync_playwright() as pw:
        hub = library(tmp_path / "test", dsn)
        server = catalog.browser_server(hub, HOST, OWNER)
        with running(server) as url:
            stop = threading.Event()
            worker = threading.Thread(target=server.staging.run, args=(stop,), daemon=True)
            worker.start()
            browser = pw.chromium.launch(channel=os.getenv("LIBSYNC_BROWSER_CHANNEL"))
            errors = []

            def route(r):
                req = r.request
                if not req.url.startswith(ORIGIN + "/"):
                    r.abort()
                    return
                headers = {
                    **IDENTITY,
                    **{
                        k: v
                        for k, v in req.headers.items()
                        if k in {"origin", "x-libsync", "content-type", "range"}
                    },
                }
                res = requests.request(
                    req.method,
                    url + req.url[len(ORIGIN) :],
                    headers=headers,
                    data=req.post_data_buffer,
                    timeout=8,
                )
                r.fulfill(
                    status=res.status_code,
                    body=res.content,
                    content_type=res.headers["Content-Type"],
                )

            try:
                page = browser.new_page(
                    viewport={"width": 1200, "height": 800}, service_workers="block"
                )
                page.set_default_timeout(8000)
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.route("**/*", route)
                page.goto(ORIGIN + "/#staging")
                expect(page.locator("#stRows")).to_contain_text("No matching arrivals")
                page.locator("#stFiles").set_input_files(str(f))
                expect(page.locator("#stInspect")).to_contain_text("Metadata")
                page.locator('#stInspect input[aria-label="Year"]').fill("2025")
                page.locator('#stInspect input[aria-label="Libsync tags"]').fill("Early")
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
            finally:
                stop.set()
                server.staging.wakeup.set()
                worker.join(3)
                browser.close()
