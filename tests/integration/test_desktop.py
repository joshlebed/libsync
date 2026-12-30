"""Exercise the installed one-window app with real local decisions and an isolated hub."""

import http.client
import os
import shutil
from contextlib import contextmanager
from urllib.parse import urlsplit

import pytest
import requests
from test_hosted import HOST, IDENTITY, ORIGIN, OWNER, running

from libsync import catalog, gateway, viewer
from libsync.lab import laboratory


@contextmanager
def installed(monkeypatch, dsn=None):
    with laboratory(dsn) as (hub, clients, _):
        mac = clients[0]
        api = catalog.serve(hub, mac.token)
        mac.port = api.server_port
        browser = catalog.browser_server(hub, HOST, OWNER)
        with running(api), running(browser) as site:
            # Stand in for the authenticated tailnet proxy. No external requests.
            class PrivateConnection(http.client.HTTPConnection):
                def __init__(self, host, **kw):
                    assert host == HOST
                    super().__init__(urlsplit(site).netloc, **kw)

                def request(self, method, path, body, headers):
                    assert "Cookie" not in headers and "Authorization" not in headers
                    assert headers["Origin"] == ORIGIN
                    return super().request(method, path, body=body, headers={**headers, **IDENTITY})

            monkeypatch.setattr(gateway.http.client, "HTTPSConnection", PrivateConnection)
            app = viewer.desktop(mac, ORIGIN)
            app.fixture_stage = browser.staging
            with running(app) as url:
                yield hub, mac, app, url


def test_installed_trust_boundary(monkeypatch):
    with installed(monkeypatch) as (hub, mac, app, url):
        (mac.root / "ui.html").write_text("untrusted cached page")
        page = requests.get(url)
        assert page.status_code == 200 and b"untrusted cached page" not in page.content
        assert b"data-desktop" in page.content and mac.token.encode() not in page.content
        assert "frame-ancestors 'none'" in page.headers["Content-Security-Policy"]
        headers = {"Origin": url, "X-libsync": "1"}
        for path in [
            "/api/preview",
            "/api/apply",
            "/api/rekordbox",
            "/api/observations",
            "/edit",
            "/stage/file",
            "/spotify/sync",
            "/soulseek/download",
        ]:
            for h in [
                headers | {"Origin": ORIGIN},
                headers | {"Origin": "https://other.invalid"},
                {"Origin": url},
                {"X-libsync": "1"},
                headers | {"Sec-Fetch-Site": "cross-site"},
            ]:
                assert requests.post(url + path, json={}, headers=h).status_code == 403
        for path in [
            "/api/status",
            "/api/device",
            "/sync",
            "/library-state",
            "/rekordbox",
            "/stage/status",
        ]:
            assert requests.get(url + path, headers={"Origin": ORIGIN}).status_code == 404
        assert requests.get(url + "/snapshot", headers={"Origin": ORIGIN}).json()["offline"]
        for path in ["/state", "/commit", "/ui", "/spotify/callback?code=no", "/stage/other"]:
            assert requests.get(url + path).status_code == 404
        assert requests.post(url + "/spotify/connect", headers=headers, json={}).status_code == 404
        assert requests.get(url + "/stage/count", headers={"Cookie": "ignored"}).json() == {
            "count": 0
        }
        assert requests.get(url + "/spotify/status").status_code == 200
        assert requests.get(url + "/api/device").json() == dict(
            device="Test · Jade", online=True, revision=1, pending=False, checkFiles=True
        )
        assert requests.post(url + "/api/preview", json={}, headers=headers).json()["items"]
        app.connected.clear()
        assert requests.get(url + "/api/device").json()["online"] is False
        for path in [
            "/api/preview",
            "/api/apply",
            "/api/rekordbox",
            "/api/observations",
            "/edit",
            "/spotify/sync",
        ]:
            assert requests.post(url + path, headers=headers, json={}).status_code == 503
        assert requests.get(url + "/snapshot").json()["revision"] == 1
        assert hub.state()["revision"] == 2
        saved = requests.get(url + "/snapshot").json()
        uid, track = next(iter(saved["tracks"].items()))
        path = url + "/play/" + uid + "/"
        result = requests.get(path + track["sha256"], headers={"Range": "bytes=1-10"})
        assert result.status_code == 206 and len(result.content) == 10
        assert requests.get(path + "0" * 64).status_code == 404


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires ffmpeg")
def test_upload_and_audition(monkeypatch, tmp_path):
    from libsync.lab import tone

    wav = tmp_path / "test.wav"
    tone(wav, 300)
    with installed(monkeypatch) as (hub, mac, app, url):
        auth = {"Origin": url, "X-libsync": "1", "Content-Type": "application/octet-stream"}
        upload = requests.post(
            url + "/stage/upload?name=test.wav&batch=demo", headers=auth, data=wav.read_bytes()
        )
        assert upload.status_code == 202
        assert app.fixture_stage.process_one()
        item = requests.get(url + "/stage/status").json()["items"][0]
        audio = requests.get(url + "/stage/play/" + item["id"], headers={"Range": "bytes=0-29"})
        assert audio.status_code == 206 and len(audio.content) == 30
        assert hub.state()["revision"] == 2


@pytest.mark.skipif(
    os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires browser and PostgreSQL"
)
def test_workspace_roundtrip(monkeypatch):
    from playwright.sync_api import expect, sync_playwright
    from test_sync_browser import cluster

    with (
        cluster() as dsn,
        installed(monkeypatch, dsn) as (hub, mac, app, url),
        sync_playwright() as pw,
    ):
        browser = (
            pw.webkit.launch()
            if os.getenv("LIBSYNC_WEBKIT")
            else pw.chromium.launch(channel=os.getenv("LIBSYNC_BROWSER_CHANNEL"))
        )
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(7500)
        page.goto(url)
        expect(page.locator("#revision")).to_have_text("Revision 2")
        expect(page.locator("#deviceName")).to_have_text("Test · Jade")
        page.locator("#search").fill("Drift")
        page.locator(".track").first.focus()
        page.keyboard.press("Enter")
        expect(page.locator("#now")).to_contain_text("Drift")
        page.locator("#syncDesk").click()
        sync = page.frame_locator('iframe[title="Sync"]')
        expect(sync.locator("#emptyTitle")).to_have_text("Ready to compare")
        expect(page.locator("#now")).to_contain_text("Drift")
        page.locator("#commands").click()
        page.locator("#commandSearch").fill("check for changes")
        page.keyboard.press("Enter")
        expect(sync.locator(".choices")).to_have_count(2)
        sync.locator(".choices").first.get_by_role("button", name="Use laptop").click()
        sync.locator(".listen").first.click()
        expect(page.locator("#now")).to_contain_text("Sync preview")
        page.keyboard.press("Control+Shift+k")
        expect(page.locator("#commandPanel")).to_be_visible()
        page.locator("#commandSearch").fill("rekordbox")
        page.keyboard.press("Enter")
        prep = page.frame_locator('iframe[title="Rekordbox"]')
        expect(prep.locator("#refresh")).to_be_visible()
        expect(prep.locator("#device")).to_contain_text("Jade")
        page.locator("#libraryState").click()
        state = page.frame_locator('iframe[title="Library State"]')
        expect(state.locator("#scan")).to_be_enabled()
        page.locator("#toLibrary").click()
        expect(page.locator("#search")).to_have_value("Drift")
        page.locator("#trackState").click()
        expect(state.locator("#detail")).to_contain_text("Drift")
        page.locator("#syncDesk").click()
        expect(
            sync.locator(".choices").first.get_by_role("button", name="Use laptop")
        ).to_have_attribute("aria-pressed", "true")
        sync.locator(".choices").last.get_by_role("button", name="Use laptop").click()
        sync.locator("#confirm").click()
        expect(sync.locator("#approval")).to_be_visible()
        assert hub.state()["revision"] == 2
        sync.locator("#apply").click()
        expect(sync.locator("#emptyTitle")).to_have_text("Sync complete")
        expect(page.locator("#revision")).to_have_text("Revision 3")
        page.locator("#history").click()
        page.locator("#deviceHistory").click()
        expect(sync.locator("#sessions")).to_contain_text("Revision 3")
        assert len(page.context.pages) == 1
        assert not errors
        (mac.music / "Café Azul.wav").unlink()
        page.reload()
        expect(page.locator("#syncBadge")).to_have_text("1 missing")
        page.locator("#syncDesk").click()
        expect(sync.locator("#emptyTitle")).to_have_text("1 file missing on this laptop")
        sync.locator("#scan").click()
        expect(sync.locator("#confirm")).to_be_disabled()
        sync.locator("#filter-delete").click()
        row = sync.locator("#rows .track")
        expect(row).to_have_count(1)
        row.get_by_role("button", name="Delete from library").click()
        sync.locator("#confirm").click()
        expect(sync.locator("#removals")).to_contain_text("Café Azul.wav")
        expect(sync.locator("#back")).to_be_focused()
        assert hub.state()["revision"] == 3
        sync.locator("#back").click()
        row.get_by_role("button", name="Restore to laptop").click()
        sync.locator("#confirm").click()
        expect(sync.locator("#removals")).to_be_empty()
        sync.locator("#apply").click()
        expect(sync.locator("#emptyTitle")).to_have_text("Sync complete")
        assert (mac.music / "Café Azul.wav").is_file()
        assert hub.state()["revision"] == 3
        assert not errors
        app.connected.clear()
        page.reload()
        expect(page.locator("#connection")).to_have_text("Saved copy")
        expect(page.locator("#edit")).not_to_be_visible()
        page.locator(".track").first.focus()
        page.keyboard.press("Enter")
        expect(page.locator("#seek")).to_be_enabled()
        page.locator("#syncDesk").click()
        expect(page.locator("#why")).to_contain_text("saved copy")
        app.connected.set()
        page.locator("#retryMac").click()
        expect(sync.locator("#scan")).to_be_enabled()
        page.set_viewport_size({"width": 390, "height": 810})
        page.locator("#menu").click()
        page.locator("#rekordbox").click()
        expect(prep.locator("#device")).to_contain_text("Jade")
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        assert not errors
        browser.close()


@pytest.mark.skipif(os.getenv("LIBSYNC_BROWSER_TEST") != "1", reason="requires browser")
def test_web_without_helper(monkeypatch):
    from playwright.sync_api import expect, sync_playwright

    with (
        installed(monkeypatch) as (hub, mac, app, url),
        running(catalog.browser_server(hub, HOST, OWNER)) as site,
        sync_playwright() as pw,
    ):
        browser = pw.chromium.launch(channel=os.getenv("LIBSYNC_BROWSER_CHANNEL"))
        page = browser.new_page(service_workers="block")
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(6000)

        def web(route):
            req = route.request
            if not req.url.startswith(ORIGIN + "/"):
                route.abort()
                return
            assert req.method == "GET"
            res = requests.get(site + req.url[len(ORIGIN) :], headers=IDENTITY, timeout=5)
            headers = {
                k: v
                for k, v in res.headers.items()
                if k.lower() in {"content-security-policy", "content-type"}
            }
            route.fulfill(status=res.status_code, headers=headers, body=res.content)

        page.route("**/*", web)
        page.goto(ORIGIN)
        expect(page.locator("#connection")).to_have_text("Streaming")
        page.locator("#syncDesk").click()
        expect(page.locator("#why")).to_contain_text("Run dj")
        expect(page.locator("iframe")).to_have_count(0)
        page.locator("#libraryState").click()
        state = page.frame_locator('iframe[title="Library State"]')
        expect(state.locator("#detail")).to_contain_text("Hub")
        expect(state.locator("#scan")).to_be_hidden()
        page.locator("#toLibrary").click()
        expect(page.locator(".track")).to_have_count(4)
        assert not errors and len(page.context.pages) == 1
        browser.close()
