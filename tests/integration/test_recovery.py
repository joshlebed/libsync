"""Recovery assertions check durable rows on a new connection, independent of the UI."""

import json
import os
import shutil
import subprocess
from contextlib import nullcontext

import pytest
from test_staging import tone, upload
from test_sync_browser import cluster

from libsync.hub import Hub, Problem
from libsync.staging import Staging

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires ffmpeg")


@pytest.fixture(
    params=[
        "sqlite",
        pytest.param(
            "postgres",
            marks=pytest.mark.skipif(
                not os.getenv("LIBSYNC_PG_BIN"), reason="requires disposable postgres"
            ),
        ),
    ]
)
def stage(tmp_path, request):
    with cluster() if request.param == "postgres" else nullcontext(None) as dsn:
        yield Staging(Hub(tmp_path / "hub", dsn))


def arrival(s, i=1):
    f = s.root.parent.parent / f"Artist - Track {i}.wav"
    tone(f, 350 + 10 * i)
    key = upload(s, f)["id"]
    assert s.process_one()
    r = s.row(key)
    return dict(id=key, version=r["version"])


def reopen(s):
    return Staging(Hub(s.hub.root, s.hub.dsn))


def test_atomic_approval(stage, monkeypatch):
    picks = [arrival(stage, i) for i in (1, 2)]
    review = stage.preview(picks)
    original = stage._save

    def fail(row, **kw):
        if row["id"] == picks[1]["id"]:
            raise OSError("receipt failed")
        return original(row, **kw)

    with monkeypatch.context() as m:
        m.setattr(stage, "_save", fail)
        with pytest.raises(OSError, match="receipt failed"):
            stage.commit(review["token"])
    stage = reopen(stage)
    assert stage.hub.state()["revision"] == 0
    assert stage.inbox_count() == 2
    for pick in picks:
        assert stage.row(pick["id"], pick["version"])["state"] == "review"
    review = stage.preview(picks)
    stage.commit(review["token"])
    stage = reopen(stage)
    assert stage.inbox_count() == 0
    assert (
        stage.outcome(review["batch"], review["revision"], [p["id"] for p in picks])["revision"]
        == 1
    )
    with pytest.raises(Problem):
        stage.outcome(review["batch"], 0, [picks[0]["id"]])
    with pytest.raises(Problem):
        stage.preview(picks)
    for pick in picks:
        row = stage.row(pick["id"])
        assert row["version"] == pick["version"] + 1 and row["state"] == "admitted"
        t = stage.hub.state()["tracks"][row["uid"]]
        assert t["sha256"] == row["approvedSha"] and t["tags"]["batch"] == review["batch"]
        assert (stage.root / row["id"] / "original").exists()


def test_stale_instance_cannot_supersede_manual_edit(stage):
    pick = arrival(stage)
    stale = stage.row(pick["id"])
    other = reopen(stage)
    draft = other.row(pick["id"])["draft"]
    draft["fields"]["album"] = "My edit"
    other.save_draft(pick["id"], pick["version"], draft)
    with pytest.raises(Problem):
        stage._save(stale)
    assert stage.row(pick["id"])["draft"]["fields"]["album"] == "My edit"


@pytest.mark.parametrize("point", ["after_insert", "before_ack"])
def test_killed_approval(stage, point):
    """Kill the actual writer process either side of the database commit."""
    import sys

    picks = [arrival(stage)]
    code = """
import json
import subprocess
import os,json,sys
from pathlib import Path
from libsync.staging import Staging
from libsync.hub import Hub
path,dsn,point,picks=json.load(sys.stdin)
s=Staging(Hub(Path(path),dsn))
p=s.preview(picks)
print(p["batch"],flush=True)
def stop(*a,**kw): os._exit(76)
if point=='after_insert': s._save=stop
s.commit(p["token"])
stop()
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        input=json.dumps([str(stage.hub.root), stage.hub.dsn, point, picks]),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 76, result.stderr
    s = reopen(stage)
    key = picks[0]["id"]
    if point == "after_insert":
        assert s.hub.state()["revision"] == 0 and s.row(key)["state"] == "review"
    else:
        assert s.outcome(result.stdout.strip(), 0, [key])["ids"] == [s.row(key)["uid"]]
        assert s.inbox_count() == 0


def test_stale_after_render(stage, monkeypatch):
    from libsync import intake_audio

    pick = arrival(stage)
    plan = stage.preview([pick])
    orig = intake_audio.render

    def render(*args, **kwargs):
        other = reopen(stage)
        draft = other.row(pick["id"])["draft"]
        draft["fields"]["album"] = "A better edition"
        other.save_draft(pick["id"], pick["version"], draft)
        return orig(*args, **kwargs)

    monkeypatch.setattr(intake_audio, "render", render)
    with pytest.raises(Problem):
        stage.commit(plan["token"])
    assert stage.hub.state()["revision"] == 0
    assert stage.row(pick["id"])["draft"]["fields"]["album"] == "A better edition"


def test_cover_failure_preserves_previous(stage, monkeypatch):
    import io

    from PIL import Image
    from test_staging import picture

    from libsync.durable import replacement_path

    pick = arrival(stage)
    key = pick["id"]
    row = stage.set_art(key, pick["version"], picture())
    folder = stage.root / key
    path = replacement_path(folder, row["replacement"])
    data = path.read_bytes()
    path.rename(folder / "replacement.jpg")
    second = io.BytesIO()
    Image.new("RGB", (50, 50), "yellow").save(second, "PNG")

    def fail(*a, **kw):
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr(stage, "_save", fail)
        with pytest.raises(OSError):
            stage.set_art(key, row["version"], second.getvalue())
    s = reopen(stage)
    assert replacement_path(folder, s.row(key)["replacement"]).read_bytes() == data
    s.commit(s.preview([row])["token"])


def test_checkpoint_reopens_after_pointer_failure(tmp_path, monkeypatch):
    import test_native as native

    from libsync import catalog

    hub = Hub(tmp_path / "hub")
    s, k = native.library(hub, tmp_path)
    with native.running(catalog.serve(hub, "test")) as port:
        native.initialize(tmp_path / "client", "one", port)
        n = native.Native(native.Client(tmp_path / "client", "test"))
        native.move(n, "claim")
        doc = native.ET.tostring(native.package_for(n, k))
        report = n.observe(doc)
        replace = os.replace

        def stop(src, dest):
            if str(dest).endswith("last-verified.xml"):
                raise OSError("lost pointer")
            replace(src, dest)

        with monkeypatch.context() as m:
            m.setattr(os, "replace", stop)
            with pytest.raises(OSError):
                native.move(n, "verify", token=report["token"])
        assert k in s.prep.status()["published"]
        n = native.Native(n.client)
        assert not n.status()["entries"][0]["removable"]
        n.observe(doc)
        assert (n.root / "last-verified.xml").read_bytes() == doc


@pytest.mark.parametrize("reason", ["failure", "crash", "reused", "stale", "restart", "race"])
def test_removal_requires_current_evidence(tmp_path, reason, monkeypatch):
    from pathlib import Path

    import test_native as native

    from libsync import catalog
    from libsync.cleanup import Cleanup

    hub = Hub(tmp_path / "hub")
    s, k = native.library(hub, tmp_path, "server")
    worker = Cleanup(hub)
    inbox = tmp_path / "Artist - Title.wav"
    row = s.status()["items"][0]
    original = s.root / row["id"] / "original"
    with native.running(catalog.serve(hub, "test")) as port:
        native.initialize(tmp_path / "client", "one", port)
        n = native.Native(native.Client(tmp_path / "client", "test"))
        native.move(n, "claim")
        doc = native.ET.tostring(native.package_for(n, k))
        native.move(n, "verify", token=n.observe(doc)["token"])
        if reason == "stale":
            with hub.write() as db:
                db.execute(
                    "UPDATE libsync_intake SET payload=?", (json.dumps({**row, "state": "review"}),)
                )
            entry = n.status()["entries"][0]
            assert not entry["removable"] and entry["cleanupIssue"]
            with pytest.raises(ValueError):
                native.move(n, "cleanup", uid=k, confirmed=True)
            assert not worker.process(tmp_path)
            return
        native.move(n, "cleanup", uid=k, confirmed=True)
        if reason == "restart":
            worker.recover(tmp_path)
            assert not worker.process(tmp_path)
            assert worker.status()[k] == "blocked" and inbox.exists() and original.exists()
            return
        if reason == "race":
            from concurrent.futures import ThreadPoolExecutor

            other = Cleanup(hub)
            with ThreadPoolExecutor(2) as pool:
                assert sorted(pool.map(lambda w: w.process(tmp_path), [worker, other])) == [
                    False,
                    True,
                ]
            assert worker.status()[k] == "removed"
            return
        unlink = Path.unlink

        def stop(path, *a, **kw):
            if path == original:
                if reason == "crash":
                    raise Interrupted()
                raise OSError("fixture")
            unlink(path, *a, **kw)

        with monkeypatch.context() as m:
            m.setattr(Path, "unlink", stop)
            if reason == "crash":
                with pytest.raises(Interrupted):
                    worker.process(tmp_path)
                assert worker.status()[k] == "checking"
                worker = Cleanup(hub)
                worker.recover(tmp_path)
            else:
                assert worker.process(tmp_path)
        assert not inbox.exists() and original.exists()
        assert not worker.process(tmp_path)
        entry = n.status()["entries"][0]
        assert entry["cleanup"] == "partial" and entry["removable"]
        with pytest.raises(ValueError):
            native.move(n, "cleanup", uid=k, confirmed=True)
        if reason == "reused":
            shutil.copyfile(original, inbox)
        native.move(n, "cleanup", uid=k, confirmed=True, retry=entry["cleanupDetail"]["retry"])
        assert worker.process(tmp_path)
        if reason == "reused":
            assert original.exists() and inbox.exists() and worker.status()[k] == "review"
        else:
            assert not original.exists() and worker.status()[k] == "removed"
        assert hub.blob(row["approvedSha"]).is_file()


class Interrupted(BaseException):
    pass
