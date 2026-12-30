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


def test_protected_fields_and_history(stage, tmp_path):
    from test_library_sync import sync
    from test_native import Client, initialize, running

    from libsync import catalog
    from libsync.records import SYSTEM_TAGS

    h = stage.hub
    pick = arrival(stage)
    uid = stage.commit(stage.preview([pick])["token"])["ids"][0]
    snapshot = h.state()
    with running(catalog.serve(h, "fixture")) as port:
        initialize(tmp_path / "client", "libsync staging", port)
        c = Client(tmp_path / "client", "fixture")
        sync(c)
        for key in SYSTEM_TAGS:
            with pytest.raises(ValueError):
                c.tag(uid, key, None)
        c.tag(uid, "mood", "Warm")
        sync(c)
        assert h.state()["tracks"][uid]["tags"]["mood"] == "Warm"
        c.save(tags={uid: {"receipt": None}})
        with pytest.raises(ValueError, match="Protected"):
            sync(c)
        assert c.read()["tags"] and not c.read()["pending"]
        c.save(tags={})
        forged = h.state()
        forged["tracks"][uid]["tags"].pop("receipt")
        with pytest.raises(ValueError, match="history"):
            c.request(
                "POST",
                "/commit",
                json={**forged, "device": "libsync staging", "restore": {"revision": 1}},
            )
        c.restore(1, uid)
        assert h.state()["tracks"] == snapshot["tracks"]
        assert stage.inbox_count() == 0
        assert h.state()["revision"] == 3


def test_published_prep_blocks_history_removal(stage, tmp_path):
    from test_native import EMPTY, ET, Client, Native, initialize, move, running

    from libsync import catalog

    h = stage.hub
    ids = [stage.commit(stage.preview([arrival(stage, i)])["token"])["ids"][0] for i in (1, 2)]
    with running(catalog.serve(h, "fixture")) as port:
        initialize(tmp_path / "client", "one", port)
        c = Client(tmp_path / "client", "fixture")
        n = Native(c)
        move(n, "claim")
        n.observe(EMPTY)
        approved = move(n, "plan", ids=ids)
        out = move(n, "prepare", token=approved["token"])
        doc = ET.parse(os.path.join(out["directory"], "libsync.xml"))
        doc.find("PRODUCT").set("Name", "rekordbox")
        report = n.observe(ET.tostring(doc.getroot()))
        move(n, "verify", token=report["token"])
        with pytest.raises(ValueError, match="Track 2"):
            c.restore(1)
        with pytest.raises(ValueError, match="published"):
            c.request(
                "POST",
                "/commit",
                json={**h.state(), "device": "libsync staging", "tracks": h.state(1)["tracks"]},
            )
        assert not c.read()["pending"]
        assert h.state()["revision"] == 2 and n.status()["canOffer"]


def test_portable_is_read_only_and_incomplete_by_design(stage, tmp_path, monkeypatch):
    from pathlib import Path

    from libsync.audit import audit

    h = stage.hub
    pick = arrival(stage)
    stage.commit(stage.preview([pick])["token"])
    archive = tmp_path / "copy.gz"
    with archive.open("wb") as f:
        h.backup(f)
    for name in ("interrupted", "recovered"):
        root = tmp_path / name
        shutil.copytree(h.blobs, root / "blobs")
        target = Hub(root)
        if name == "interrupted":
            replace = os.replace

            def fail(src, dst, replace=replace):
                if Path(dst).name == "hub-id":
                    raise OSError("lost marker")
                replace(src, dst)

            with monkeypatch.context() as m:
                m.setattr(os, "replace", fail)
                with pytest.raises(OSError, match="marker"):
                    target.restore(archive)
            with pytest.raises(ValueError, match="Wrong catalog"):
                Hub(root)
        else:
            target.restore(archive)
            other = Staging(Hub(root))
            assert other.hub.state() == h.state()
            assert other.status()["items"][0]["recovery"]
            assert other.inbox_count() == 0 and not other._rows()
            with pytest.raises(Problem, match="Read-only"):
                upload(other, tmp_path / "Artist - Track 1.wav")
            with other.hub.snapshot() as db:
                assert audit(db, root, deep=True)["issues"] == [
                    dict(reason="missing receipt", id=pick["id"])
                ]


def test_interrupted_intake_and_alias(stage, tmp_path, monkeypatch):
    from libsync import intake_audio

    wav = tmp_path / "Artist - Another.wav"
    tone(wav, 450)

    def fail(*args, **kwargs):
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr(stage, "_save", fail)
        with pytest.raises(OSError):
            upload(stage, wav)
    key = upload(stage, wav)["id"]
    original = stage.root / key / "original"
    assert original.stat().st_nlink == 1 and original.read_bytes() == wav.read_bytes()
    with monkeypatch.context() as m:
        m.setattr(stage, "_save", fail)
        with pytest.raises(OSError):
            stage.process_one()
    assert reopen(stage).row(key)["state"] == "waiting"
    orig = intake_audio.prepare
    other = reopen(stage)

    def alias(*a, **kw):
        row = other.row(key)
        row["aliases"] = ["another"]
        other._save(row)
        return orig(*a, **kw)

    monkeypatch.setattr(intake_audio, "prepare", alias)
    assert stage.process_one()
    assert stage.transfer_receipts()["another"] == dict(id=key, state="review")
    assert original.stat().st_nlink == 1


def test_migration_is_transactional_and_repeatable(stage, monkeypatch):
    from libsync import schema

    pick = arrival(stage)
    h = stage.hub
    before = stage.row(pick["id"])
    with h.write() as db:
        db.execute("DROP INDEX libsync_arrivals")
        db.execute("DROP TABLE libsync_schema")
        db.execute("DROP TABLE spotify_control")
    real = schema.migrations

    def interrupted(pg):
        return (*real(pg), ("CREATE TABLE should_rollback (id TEXT)", "INVALID MIGRATION"))

    with monkeypatch.context() as m:
        m.setattr(schema, "migrations", interrupted)
        with pytest.raises(Exception, match="syntax"):
            reopen(stage)
    with h.snapshot() as db:
        tables = db.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public'"
            if h.dsn
            else "SELECT name FROM sqlite_master WHERE type='table'"
        )
        assert not {"libsync_schema", "should_rollback", "spotify_control"} & {r[0] for r in tables}
    for _ in range(2):
        restored = reopen(stage)
        assert restored.row(pick["id"]) == before
        assert restored.hub.state()["revision"] == 0
    with h.write() as db:
        future = len(real(bool(h.dsn))) + 1
        db.execute(f"INSERT INTO libsync_schema VALUES ({future},'unknown')")
    with pytest.raises(ValueError, match="version"):
        reopen(stage)
    with h.write() as db:
        db.execute(f"DELETE FROM libsync_schema WHERE version={future}")
        db.execute("UPDATE libsync_schema SET checksum='changed' WHERE version=2")
    with pytest.raises(ValueError, match="checksum"):
        reopen(stage)
    with h.write() as db:
        db.execute("ALTER TABLE libsync_intake ADD COLUMN mystery TEXT")
    with pytest.raises(ValueError, match="table shape"):
        reopen(stage)


def test_dismissed_history_is_not_loaded(stage, monkeypatch):
    from unittest.mock import Mock

    from libsync.autofill import AutoFill

    pick = arrival(stage)
    template = stage.row(pick["id"])
    h = stage.hub
    with h.write() as db:
        sql = "INSERT INTO libsync_intake VALUES (?,?,?)"
        db.cursor().executemany(
            sql.replace("?", "%s") if h.dsn else sql,
            [
                (
                    h.id,
                    f"{i:064x}",
                    json.dumps(
                        {**template, "id": f"{i:064x}", "state": "dismissed", "previous": "review"}
                    ),
                )
                for i in range(1000)
            ],
        )
    provider = Mock()
    provider.status.return_value = {"rows": [], "lists": []}
    decoded = []
    loads = json.loads

    def counting(raw, *args, **kwargs):
        value = loads(raw, *args, **kwargs)
        if isinstance(value, dict) and "batch" in value and "state" in value:
            decoded.append(value["id"])
        return value

    monkeypatch.setattr(json, "loads", counting)
    assert stage.inbox_count() == 1 and not stage.process_one() and not decoded
    assert stage.row(pick["id"]) == template
    assert decoded == [pick["id"]]
    decoded.clear()
    AutoFill(stage, provider).preview([pick], {"revision": 0, "tracks": {}, "playlists": []})
    assert decoded == [pick["id"]]


def test_write_race(stage):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    pick = arrival(stage)
    ready = Barrier(2)

    def save(s):
        row = s.row(pick["id"])
        ready.wait(timeout=10)
        try:
            s._save(row)
            return "saved"
        except Problem as exc:
            assert exc.status == 409
            return "stale"

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(save, [stage, reopen(stage)])) == ["saved", "stale"]
    assert stage.row(pick["id"])["version"] == pick["version"] + 1


def test_admission_rollback_at_batch_limit(stage, monkeypatch):
    """Exercise production publication with a single generated audio fixture."""
    import hashlib

    from libsync import intake_audio
    from libsync.exchange import digest

    first = arrival(stage)
    template = stage.row(first["id"])
    rows = []
    # One preview stands in for 100 separate source encodings of the same recording.
    with stage.hub.write() as db:
        for i in range(100):
            raw = f"fixture {i}".encode()
            key = hashlib.sha256(raw).hexdigest()
            folder = stage.root / key
            folder.mkdir()
            (folder / "original").write_bytes(raw)
            shutil.copyfile(stage.root / first["id"] / "preview.mp3", folder / "preview.mp3")
            row = {
                **template,
                "id": key,
                "draft": {**template["draft"], "name": f"Fixture {i}.mp3", "allowDuplicate": True},
            }
            stage.hub.sql(
                db, "INSERT INTO libsync_intake VALUES (?,?,?)", stage.hub.id, key, json.dumps(row)
            )
            rows.append(dict(id=key, version=row["version"]))

    def render(src, out, *args, **kw):
        shutil.copyfile(src, out)
        return digest(out)

    monkeypatch.setattr(intake_audio, "render", render)
    original = stage._save
    for stop in (0, 99):

        def fail(row, stop=stop, **kw):
            original(row, **kw)
            if row["id"] == rows[stop]["id"]:
                raise OSError("interrupted batch")

        with monkeypatch.context() as m:
            m.setattr(stage, "_save", fail)
            with pytest.raises(OSError):
                stage.commit(stage.preview(rows)["token"])
        assert reopen(stage).inbox_count() == 101 and stage.hub.state()["revision"] == 0
    assert len(stage.commit(stage.preview(rows)["token"])["ids"]) == 100
    assert reopen(stage).inbox_count() == 1


@pytest.mark.skipif(not os.getenv("LIBSYNC_PG_BIN"), reason="requires disposable postgres")
def test_full_restore_preserves_raw_store_and_portable_v2_keeps_only_catalog(tmp_path):
    import hashlib
    import io
    from pathlib import Path
    from uuid import uuid4

    import psycopg
    from test_staging import picture

    from libsync import commands
    from libsync.audit import audit
    from libsync.catalog import edit
    from libsync.hub import IMPORT_DEVICE
    from libsync.review_plans import dispatch
    from libsync.schema import BASE, COMMANDS, PLAYLISTS, RECONCILIATION
    from libsync.spotify_cache import Spotify

    def raw(dsn):
        with psycopg.connect(dsn) as db:
            db.execute("SET TRANSACTION READ ONLY")
            return {
                name: sorted(db.execute(f"SELECT * FROM {name}").fetchall())
                for name in (*BASE, *RECONCILIATION, *COMMANDS, *PLAYLISTS, "libsync_schema")
            }

    def files(root):
        return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    binary = Path(os.environ["LIBSYNC_PG_BIN"])
    full = tmp_path / "dump"
    archive = tmp_path / "portable.gz"
    with cluster() as dsn:
        h = Hub(tmp_path / "hub", dsn)
        s = Staging(h)
        Spotify(h, "test.invalid", "")
        data = b"fixture"
        sha = hashlib.sha256(data).hexdigest()
        h.upload(sha, io.BytesIO(data), len(data))
        uid = str(uuid4())
        side = dict(
            playlists=[dict(path="Warm", parts=["Warm"], ids=[uid, uid])],
            folders=[],
            source_checksums={},
            playlist_mappings=[],
        )
        song = dict(
            name="Seed.mp3",
            sha256=sha,
            tags=dict(
                playlists='["Warm"]', spotify="libsync:NOT_ON_SPOTIFY", attributes='{"Year":"1994"}'
            ),
        )
        h.commit({**h.state(), "device": IMPORT_DEVICE, "tracks": {uid: song}}, import_catalog=side)
        a, b = arrival(s, 1), arrival(s, 2)
        s.set_art(b["id"], b["version"], picture())
        s.commit(s.preview([a])["token"])
        s.remember_source(str(uuid4()), "spotify:track:" + "A" * 22)
        s.prep.apply(dict(action="claim", generation=0, device="first", revision=2, hub=h.id))
        observed = dispatch(h, dict(action="inspect", uid=uid))
        selection = dict(uid=uid, stamp=observed["stamp"], field="year", mode="keep", value=None)
        plan = dispatch(h, dict(action="preview", choices=[selection]))
        dispatch(h, dict(action="approve", id=plan["id"], digest=plan["digest"]))
        assert dispatch(h, dict(action="verify", id=plan["id"]))["status"] == "verified"
        edit(h, dict(revision=h.state()["revision"], ids=[uid], changes={"genre": "Test"}))
        assert commands.history(h)[0]["commands"]["undo"]["title"] == "Edit tags"
        with archive.open("wb") as f:
            h.backup(f)
        status = s.status()
        state = h.state()
        snapshot = raw(dsn)
        before = files(h.root)
        subprocess.run([binary / "pg_dump", "-d", dsn, "-Fc", "-f", full], check=True)
        shutil.copytree(h.root, tmp_path / "full")
        shutil.copytree(h.blobs, tmp_path / "portable" / "blobs")
    with cluster() as dsn:
        subprocess.run(
            [
                binary / "pg_restore",
                "-d",
                dsn,
                "--no-owner",
                "--no-privileges",
                "--exit-on-error",
                "--single-transaction",
                full,
            ],
            check=True,
        )
        assert raw(dsn) == snapshot and files(tmp_path / "full") == before
        restored = Hub(tmp_path / "full", dsn)
        assert Staging(restored).status() == status and raw(dsn) == snapshot
        assert commands.history(restored)[0]["commands"]["undo"]["title"] == "Edit tags"
        with restored.snapshot() as db:
            assert not audit(db, restored.root, deep=True)["issues"]
    target = Hub(tmp_path / "portable")
    target.restore(archive)
    portable = Staging(Hub(target.root))
    assert portable.hub.state() == state
    assert json.loads((target.root / "catalog.json").read_bytes()) == side
    assert not portable._rows() and not portable.prep.status()["active"]
    assert portable.status()["items"][0]["recovery"]
