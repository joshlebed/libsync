import shutil

import pytest
import requests
from test_hosted import HOST, IDENTITY, ORIGIN, OWNER, running
from test_native import library
from test_observation import client_for, xml

from libsync import catalog, review_plans
from libsync.hub import Hub, Problem
from libsync.observation import capture, read_tags
from libsync.prep import Prep
from libsync.staging import Staging

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires generated MP3s")


def run(hub, action, **kw):
    return review_plans.dispatch(hub, dict(action=action, **kw))


def choice(t, mode="catalog", field="year", value="1997"):
    return dict(uid=t["uid"], stamp=t["stamp"], field=field, value=value, mode=mode)


def approve(hub, p):
    return run(hub, "approve", id=p["id"], digest=p["digest"])


def test_restart_retag_both_macs_and_confirm(tmp_path, monkeypatch):
    h = Hub(tmp_path / "hub")
    stage, uid = library(h, tmp_path)
    original = h.state()
    track = original["tracks"][uid]
    name = track["name"]
    original_audio = h.blob(track["sha256"]).read_bytes()
    port = catalog.serve(h, "secret")
    with running(port):
        a, b = [client_for(tmp_path / k, port) for k in ("alpha", "beta")]
        for c in (a, b):
            capture(c)
        t = run(h, "inspect", uid=uid)
        p = run(h, "preview", choices=[choice(t, "mp3"), choice(t, field="labels", value="Set")])
        assert h.state() == original
        with pytest.raises(Problem):
            run(h, "approve", id=p["id"], digest="wrong")
        original_save = review_plans._save

        def crash(*args):
            raise RuntimeError

        with monkeypatch.context() as m:
            m.setattr(review_plans, "_save", crash)
            with pytest.raises(RuntimeError):
                approve(h, p)
        assert review_plans._save == original_save and h.state() == original
        h = Hub(h.root)
        saved = approve(h, p)
        assert approve(Hub(h.root), p) == saved
        assert saved["revisionAfter"] == 2
        assert run(h, "list")["plans"][0]["status"] == "waiting"
        new = h.state()["tracks"][uid]
        assert new["sha256"] != track["sha256"] and new["tags"]["labels"] == "Set"
        assert h.blob(track["sha256"]).read_bytes() == original_audio
        assert not Staging(h).status()["items"][0].get("recovery")
        assert not Prep(h).status()["active"]
        with h.blob(new["sha256"]).open("rb") as f:
            assert read_tags(f)["fields"]["year"] == "1997"
        assert run(h, "verify", id=p["id"])["status"] == "waiting"
        for c in (a, b):
            preview = c.preview()
            c.apply(preview["token"], {i["id"]: "server" for i in preview["items"]})
            assert (c.music / name).read_bytes() == h.blob(new["sha256"]).read_bytes()
            capture(c)
            if c == a:
                partial = run(h, "recheck", id=p["id"])
                assert any("beta" in x for x in partial["steps"][uid])
                assert run(Hub(h.root), "open", id=p["id"])["lastCheck"] == partial["lastCheck"]
        assert run(h, "verify", id=p["id"])["status"] == "verified"
        assert run(h, "inspect", uid=uid)["fields"]["year"]["kind"] == "unchanged"
        catalog.edit(h, dict(revision=2, ids=[uid], changes={"labels": ""}))
        r = run(h, "inspect", uid=uid)["fields"]
        assert r["labels"]["kind"] == "one-sided" and r["labels"]["proposal"] == ""
        assert r["year"]["kind"] == "incomplete"
        assert stage.status()["items"][0]["state"] == "admitted"


def test_stale_and_native_review(tmp_path):
    h = Hub(tmp_path / "hub")
    _, uid = library(h, tmp_path)
    port = catalog.serve(h, "secret")
    with running(port):
        a = client_for(tmp_path / "alpha", port)
        name = h.state()["tracks"][uid]["name"]
        capture(a, xml(a.music, name))
        t = run(h, "inspect", uid=uid)
        p = run(h, "preview", choices=[choice(t)])
        capture(a)
        with pytest.raises(Problem):
            approve(h, p)
        assert run(h, "close", id=p["id"], status="preview")["status"] == "closed"
        with pytest.raises(Problem):
            approve(h, p)
        t = run(h, "inspect", uid=uid)
        with pytest.raises(ValueError):
            run(h, "preview", choices=[choice(t), choice(t)])
        p = run(h, "preview", choices=[choice(t, "native")])
        approve(h, p)
        assert run(h, "verify", id=p["id"])["steps"][uid]
        capture(a, xml(a.music, name, "1997"))
        assert run(h, "verify", id=p["id"])["status"] == "verified"
        assert h.state()["revision"] == 1
        capture(a, xml(a.music, name, "2003"))
        field = run(h, "inspect", uid=uid)["fields"]["year"]
        assert field["proposal"] == "2003"
        assert field["changed"] == ["XML · alpha"]
        p = run(h, "preview", choices=[choice(run(h, "inspect", uid=uid), "keep", value=None)])
        approve(h, p)
        assert run(h, "verify", id=p["id"])["status"] == "verified"


def test_endpoint(tmp_path):
    h = Hub(tmp_path / "hub")
    with running(catalog.browser_server(h, HOST, OWNER)) as site:
        url = site + "/reconcile"
        headers = {**IDENTITY, "Origin": ORIGIN, "X-libsync": "1"}
        for key in ("Origin", "X-libsync", "Tailscale-User-Login"):
            assert (
                requests.post(
                    url,
                    headers={k: v for k, v in headers.items() if k != key},
                    json={"action": "list"},
                ).status_code
                == 403
            )
        assert requests.post(url, headers=headers, json={"action": "list"}).json() == {"plans": []}


def test_all_targets_and_omitted_xml(tmp_path):
    import xml.etree.ElementTree as ET

    from libsync.library_state import dashboard

    h = Hub(tmp_path / "hub")
    _, uid = library(h, tmp_path)
    server = catalog.serve(h, "secret")
    with running(server):
        client = client_for(tmp_path / "alpha", server)
        name = h.state()["tracks"][uid]["name"]
        capture(client, xml(client.music, name))
        p = run(h, "preview", choices=[choice(run(h, "inspect", uid=uid), "all")])
        approve(h, p)
        preview = client.preview()
        client.apply(preview["token"], {i["id"]: "server" for i in preview["items"]})
        capture(client)
        assert run(h, "verify", id=p["id"])["status"] == "waiting"
        capture(client, xml(client.music, name, "1997"))
        result = run(h, "verify", id=p["id"])
        assert result["status"] == "verified"
        assert {x["value"] for x in result["confirmed"][uid]["year"].values()} == {"1997"}
        p = run(h, "preview", choices=[choice(run(h, "inspect", uid=uid), "native", value="")])
        approve(h, p)
        doc = ET.fromstring(xml(client.music, name))
        del doc.find("COLLECTION/TRACK").attrib["Year"]
        capture(client, ET.tostring(doc))
        assert "cannot confirm clearing" in run(h, "verify", id=p["id"])["steps"][uid][0]
        assert dashboard(h)["tracks"][0]["decisions"]["year"] == "possible removal"
        capture(client, xml(client.music, name, ""))
        assert run(h, "verify", id=p["id"])["status"] == "verified"
        assert dashboard(h)["tracks"][0]["decisions"]["year"] == "unchanged"


def test_changed_batch_or_missing_track_cannot_be_confirmed(tmp_path):
    h = Hub(tmp_path / "hub")
    _, uid = library(h, tmp_path)
    t = run(h, "inspect", uid=uid)
    p = run(h, "preview", choices=[choice(t)])
    second = run(h, "preview", choices=[choice(t)])
    approve(h, p)
    with pytest.raises(Problem):
        approve(h, second)
    h.commit({**h.state(), "device": "other", "tracks": {}})
    assert run(h, "verify", id=p["id"])["status"] == "waiting"
    assert run(h, "close", id=p["id"], status="waiting")["status"] == "closed"
