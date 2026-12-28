"""Durable intake and explicit, revision-bound admission of reviewed MP3s."""

import hashlib
import json
import logging
import os
import re
import secrets
import stat
import tempfile
import threading
import time
import unicodedata
import zipfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from uuid import UUID, uuid4

from libsync import intake_audio as audio
from libsync.durable import publish, replacement_path
from libsync.exchange import INBOX, digest, library_index, normalized, playlist_key
from libsync.hub import CHUNK, DIGEST, Problem, _sync_dir
from libsync.prep import Prep, receipt_current

LOG = logging.getLogger(__name__)
HINT_TTL = 30 * 86400
MAX_BATCH = 100
MAX_ZIP = 2 * 1024**3
CLEANUP = {".wav", ".wave", ".flac"}


def _time():
    return datetime.now(UTC).isoformat()


def _name(value):
    if (
        not isinstance(value, str)
        or value.startswith(".")
        or not value.strip()
        or value in (".", "..")
        or len(value.encode()) > 255
        or any(ord(c) < 32 or c in "/\\" for c in value)
    ):
        raise ValueError("Unsafe filename")
    return unicodedata.normalize("NFC", value)


def _json(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _copy(stream, out, size):
    sha = hashlib.sha256()
    while size:
        chunk = stream.read(min(CHUNK, size))
        if not chunk:
            raise ValueError("Incomplete file")
        out.write(chunk)
        sha.update(chunk)
        size -= len(chunk)
    out.flush()
    os.fsync(out.fileno())
    return sha.hexdigest()


def _path(raw):
    path = PurePosixPath(raw)
    if path.is_absolute() or ".." in path.parts or "\\" in raw or len(path.parts) > 15:
        raise ValueError("Unsafe ZIP member")
    return path


def _archive(src):
    entries = src.infolist()
    if len(entries) > 500 or sum(e.file_size for e in entries) > MAX_ZIP:
        raise ValueError("ZIP expands beyond limits")
    songs = []
    images = {}
    for e in entries:
        p = _path(e.filename)
        if e.flag_bits & 1 or stat.S_ISLNK(e.external_attr >> 16):
            raise ValueError("Encrypted or linked ZIP members")
        if e.is_dir() or any(x.startswith(".") or x == "__MACOSX" for x in p.parts):
            continue
        _name(p.name)
        if p.suffix.lower() in audio.FORMATS:
            if not 0 < e.file_size <= audio.MAX_AUDIO:
                raise ValueError("Invalid track size")
            songs.append((p, e))
        elif p.suffix.lower() in audio.IMAGE_TYPES and e.file_size <= audio.MAX_IMAGE:
            if p.stem.casefold() in ("cover", "front", "folder", "album"):
                images[p.parent] = e
    if not 0 < len(songs) <= MAX_BATCH:
        raise ValueError("Select a ZIP with 1–100 tracks")
    return songs, images


def _validate_draft(d):
    if (
        not isinstance(d, dict)
        or not {"name", "fields"} <= d.keys()
        or not isinstance(d.get("spotify", ""), str)
        or set(d)
        - {
            "fields",
            "name",
            "playlists",
            "spotify",
            "art",
            "deleteSource",
            "allowDuplicate",
        }
    ):
        raise ValueError("Unknown draft fields")
    fields = d.get("fields", {})
    if not isinstance(fields, dict) or fields.keys() - set(audio.FRAMES) - {
        "labels",
        "rating",
        "comments",
    }:
        raise ValueError("Invalid fields")
    if any(
        not isinstance(v, str) or len(v) > 512 or re.search(r"[\x00-\x1f]", v)
        for v in fields.values()
    ):
        raise ValueError("Invalid field value")
    if not re.fullmatch(
        r"(?:spotify:track:[a-zA-Z0-9]{22}|libsync:NOT_ON_SPOTIFY)?", d.get("spotify", "")
    ):
        raise ValueError("Choose a Spotify track or skip")
    if d.get("art", "keep") not in ("keep", "replace", "remove", "normalize"):
        raise ValueError("Invalid artwork choice")
    lists = d.get("playlists", [])
    if (
        not isinstance(lists, list)
        or len(lists) > 300
        or len(set(map(playlist_key, lists))) != len(lists)
    ):
        raise ValueError("Choose each playlist once")
    for field in ("deleteSource", "allowDuplicate"):
        if field in d and not isinstance(d[field], bool):
            raise ValueError
    if "name" in d:
        _name(d["name"])


def _fields(d):
    fields = {k: v.strip() for k, v in d["fields"].items()}
    if not all(fields.get(k) for k in ("artist", "title")):
        raise ValueError("Artist and title are required")
    if fields.get("year") and not re.fullmatch(r"[12][0-9]{3}", fields["year"]):
        raise ValueError("Use a four-digit year")
    if fields.get("rating") and fields["rating"] not in list("012345"):
        raise ValueError("Use a rating from 0–5")
    if fields.get("isrc") and not re.fullmatch(r"[A-Za-z]{2}[A-Za-z0-9]{3}\d{7}", fields["isrc"]):
        raise ValueError("Check the ISRC")
    return fields


class Staging:
    def __init__(self, hub):
        self.hub = hub
        self.prep = Prep(hub)
        self.root = hub.root / "intake"
        self.root.mkdir(mode=0o700, exist_ok=True)
        if self.root.is_symlink():
            raise ValueError
        self.lock = threading.RLock()
        self.busy = threading.Lock()
        self.wakeup = threading.Event()
        self.reviews = {}
        self.filings = {}
        self.last_error = ""
        self.inbox = None
        with hub._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS libsync_intake
            (hub TEXT NOT NULL, id TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(hub,id))""")

            db.execute("""CREATE TABLE IF NOT EXISTS libsync_transfer_hints (
                hub TEXT NOT NULL, transfer TEXT NOT NULL, spotify TEXT NOT NULL,
                created BIGINT NOT NULL, PRIMARY KEY(hub,transfer))""")

    def remember_source(self, transfer, uri):
        """A hint belongs to a worker receipt, never to a filename or a peer."""
        if not isinstance(transfer, str):
            return False
        try:
            if str(UUID(transfer)) != transfer:
                return False
        except ValueError:
            return False
        now = int(time.time())
        insert = """INSERT INTO libsync_transfer_hints VALUES(?,?,?,?)
                    ON CONFLICT(hub,transfer) DO NOTHING"""
        prune = "DELETE FROM libsync_transfer_hints WHERE hub=? AND created<?"
        try:
            with self.hub._db() as db:
                db.execute(
                    prune.replace("?", "%s") if self.hub.dsn else prune,
                    (self.hub.id, now - HINT_TTL),
                )
                row = db.execute(
                    insert.replace("?", "%s") if self.hub.dsn else insert,
                    (self.hub.id, transfer, uri, now),
                )
                return row.rowcount == 1
        except Exception:
            # Never report a failed transfer after the worker accepted it.
            LOG.exception("Could not save the Spotify suggestion")
            return False

    def _hints(self):
        query = "SELECT transfer,spotify FROM libsync_transfer_hints WHERE hub=? AND created>=?"
        with self.hub._db() as db:
            return dict(
                db.execute(
                    query.replace("?", "%s") if self.hub.dsn else query,
                    (self.hub.id, int(time.time()) - HINT_TTL),
                )
            )

    def _rows(self, ids=None, *, db=None, lock=False):
        if db is None:
            with self.hub._db() as conn:
                return self._rows(ids, db=conn)
        query = "SELECT id,payload FROM libsync_intake WHERE hub=?"
        args = [self.hub.id]
        if ids is not None:
            if not ids:
                return {}
            if any(not isinstance(k, str) or not DIGEST.fullmatch(k) for k in ids):
                raise ValueError("Invalid receipt ID")
            query += " AND id IN (" + ",".join("?" for _ in ids) + ")"
            args.extend(ids)
        if lock and self.hub.dsn:
            query += " ORDER BY id FOR UPDATE"
        rows = db.execute(query.replace("?", "%s") if self.hub.dsn else query, tuple(args))
        return {k: json.loads(raw) for k, raw in rows}

    def _save(self, row, *, db=None):
        if db is None:
            with self.hub.write() as conn:
                return self._save(row, db=conn)
        key = row["id"]
        version = row.get("version", 0)
        old = self._rows([key], db=db, lock=True).get(key)
        if (old is None and version != 0) or (old is not None and old["version"] != version):
            raise Problem(409, "This item changed on another device. Refresh staging.")
        if row["state"] != "admitted" and key in self._admissions(db):
            raise Problem(409, "This source has already been published. Review its receipt.")
        updated = {**row, "version": version + 1}
        if old is None:
            sql = "INSERT INTO libsync_intake (payload,hub,id) VALUES(?,?,?) ON CONFLICT DO NOTHING"
        else:
            sql = "UPDATE libsync_intake SET payload=? WHERE hub=? AND id=?"
        if (
            db.execute(
                sql.replace("?", "%s") if self.hub.dsn else sql, (_json(updated), self.hub.id, key)
            ).rowcount
            != 1
        ):
            raise Problem(409, "Intake changed. Refresh staging.")
        row.update(updated)

    def _admissions(self, db):
        revision = db.execute("SELECT MAX(revision) FROM libsync_revisions").fetchone()[0]
        cached = getattr(self, "_published", None)
        if cached is None or cached[0] != revision:
            cached = (revision, self._managed(self.hub._state(db, revision)))
            self._published = cached
        return cached[1]

    def row(self, key, version=None):
        if not isinstance(key, str) or not DIGEST.fullmatch(key):
            raise ValueError
        row = self._rows([key]).get(key)
        if not row:
            raise Problem(404, "Staging item unavailable")
        if version is not None and (type(version) is not int or row["version"] != version):
            raise Problem(409, "This item changed on another device. Refresh staging.")
        return row

    def receive(
        self,
        name,
        stream,
        size,
        *,
        origin="upload",
        batch=None,
        transfer=None,
        picture=None,
        source_stat=None,
    ):
        name = _name(name)
        ext = Path(name).suffix.lower()
        if ext not in audio.FORMATS or not 0 < size <= audio.MAX_AUDIO:
            raise ValueError("Expected audio up to 1 GB")
        with tempfile.NamedTemporaryFile(dir=self.root) as temp:
            key = _copy(stream, temp, size)
            if source_stat:
                final = os.fstat(stream.fileno())
                if (
                    not os.path.samestat(source_stat, final)
                    or source_stat.st_size != final.st_size
                    or source_stat.st_mtime_ns != final.st_mtime_ns
                ):
                    raise ValueError("File changed during transfer")
            with self.lock:
                prior = self._rows([key]).get(key)
                if prior:
                    return {"id": key, "duplicate": True, "name": prior["name"]}
                folder = self.root / key
                folder.mkdir(mode=0o700, exist_ok=True)
                if folder.is_symlink():
                    raise ValueError
                target = folder / "original"
                if target.exists():
                    if target.is_symlink() or digest(target) != key:
                        raise ValueError("Invalid source")
                else:
                    os.link(temp.name, target)
                if picture:
                    publish(folder / "sibling.jpg", picture)
                _sync_dir(folder)
                _sync_dir(self.root)
                self._save(
                    dict(
                        id=key,
                        name=name,
                        origin=origin,
                        size=size,
                        at=_time(),
                        transfer=transfer,
                        batch=batch or str(uuid4()),
                        state="waiting",
                    )
                )
        self.wakeup.set()
        return {"id": key, "duplicate": False, "name": name}

    def upload(self, name, stream, size, batch, *, picture=None):
        name = _name(name)
        if not isinstance(batch, str) or not re.fullmatch(r"[\w-]{1,64}", batch):
            raise ValueError("Invalid batch")
        if not name.lower().endswith(".zip"):
            return [self.receive(name, stream, size, batch=batch, picture=picture)]
        if not 0 < size <= MAX_ZIP:
            raise ValueError("ZIP too large")
        with tempfile.TemporaryFile(dir=self.root) as temp:
            _copy(stream, temp, size)
            try:
                with zipfile.ZipFile(temp) as archive:
                    songs, images = _archive(archive)
                    result = []
                    covers = {}
                    for p, entry in songs:
                        if p.parent in images and p.parent not in covers:
                            try:
                                covers[p.parent] = audio.artwork(archive.read(images[p.parent]))
                            except ValueError:
                                covers[p.parent] = None
                        with archive.open(entry) as member:
                            result.append(
                                self.receive(
                                    p.name,
                                    member,
                                    entry.file_size,
                                    origin="zip",
                                    batch=batch,
                                    picture=covers.get(p.parent),
                                )
                            )
                    return result
            except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError) as exc:
                raise ValueError("Invalid ZIP. Retry individual files.") from exc

    def transfer_receipts(self):
        """Map worker transfer IDs to the exact intake record, including byte duplicates."""
        return {
            transfer: {"id": row["id"], "state": row["state"]}
            for row in self._rows().values()
            for transfer in (row.get("transfer"), *row.get("aliases", []))
            if transfer
        }

    def discover(self, worker, folder):
        """Use only final names from successful transfers in the flat, read-only inbox."""
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError("Inbox not mounted")
        self.inbox = folder
        known = self.transfer_receipts()
        total = 0
        for file in worker.transfers():
            if (
                file["state"] != "Completed, Succeeded"
                or not file["finished"]
                or file["id"] in known
            ):
                continue
            if (
                file["size"] != file["bytes"]
                or Path(file["name"]).suffix.lower() not in audio.FORMATS
            ):
                continue
            try:
                path = folder / _name(file["name"])
            except ValueError:
                continue
            if not 0 < file["size"] <= audio.MAX_AUDIO:
                continue
            if not path.is_file() or path.is_symlink() or path.stat().st_size != file["size"]:
                continue
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, "rb") as f:
                initial = os.fstat(fd)
                if initial.st_size != file["size"] or not stat.S_ISREG(initial.st_mode):
                    continue
                try:
                    result = self.receive(
                        path.name,
                        f,
                        initial.st_size,
                        origin="server",
                        transfer=file["id"],
                        source_stat=initial,
                    )
                except ValueError:
                    continue
                if result["duplicate"]:
                    with self.lock:
                        prior = self.row(result["id"])
                        prior.setdefault("aliases", []).append(file["id"])
                        self._save(prior)
                total += 1
        return total

    def process_one(self):
        with self.busy:
            rows = self._rows()
            row = next((r for r in rows.values() if r["state"] == "waiting"), None)
            if not row:
                return False
            key = row["id"]
            folder = self.root / key
            try:
                with tempfile.TemporaryDirectory(dir=folder) as d:
                    source = folder / "original"
                    if source.is_symlink() or digest(source) != key:
                        raise ValueError("Source hash changed")
                    # Use a private hard link for extension-sensitive readers.
                    linked = Path(d) / ("input" + Path(row["name"]).suffix.lower())
                    os.link(source, linked)
                    out = Path(d) / "preview.mp3"
                    sibling_mp3 = None
                    if row["origin"] == "server" and self.inbox and linked.suffix in CLEANUP:
                        sibling_mp3 = (self.inbox / row["name"]).with_suffix(".mp3")
                    meta, art = audio.prepare(linked, out, row["name"], sibling=sibling_mp3)
                    sibling = folder / "sibling.jpg"
                    if not art and sibling.is_file():
                        art = sibling.read_bytes()
                        meta["siblingArt"] = True
                    if art:
                        publish(folder / "front.jpg", art)
                        meta["cover"] = hashlib.sha256(art).hexdigest()
                    with out.open("rb") as f:
                        os.fsync(f.fileno())
                    os.replace(out, folder / "preview.mp3")
                    _sync_dir(folder)
                    draft = dict(
                        name=Path(row["name"]).stem + ".mp3",
                        fields=meta["suggested"],
                        playlists=[],
                        spotify="",
                        art="normalize" if art else "keep",
                        deleteSource=linked.suffix in CLEANUP and meta["losslessSource"],
                    )
                    row.update(state="review", meta=meta, draft=draft, hasArt=bool(art))
                    row.pop("error", None)
            except Exception as exc:
                row.update(
                    state="error",
                    error=str(exc)
                    if isinstance(exc, ValueError)
                    else "Unable to read audio. Check the file and available space.",
                )
            with self.lock:
                current = self.row(key)
                if current["state"] == "waiting":
                    # Discovery may have registered duplicate transfers during conversion.
                    row.update(aliases=current.get("aliases", []), version=current["version"])
                    self._save({**current, **row})
            return True

    def run(self, stop, worker=None, folder=None):
        after = 0
        while not stop.is_set():
            try:
                if worker and folder and time.monotonic() >= after:
                    after = time.monotonic() + 5
                    self.discover(worker, folder)
                    self.last_error = ""
                if self.process_one():
                    continue
            except Exception as exc:
                LOG.warning("Intake paused (%s)", type(exc).__name__)
                self.last_error = "Server intake unavailable. Uploads are still queued."
            self.wakeup.wait(2)
            self.wakeup.clear()

    def save_draft(self, key, version, draft):
        with self.lock:
            if type(version) is not int:
                raise ValueError("Supply the draft version")
            row = self.row(key, version)
            if row["state"] != "review":
                raise ValueError("Only drafts can be edited")
            _validate_draft(draft)
            # A deliberate blank is also a choice. Preserve it through later auto-fill passes.
            old = row["draft"]
            manual = set(row.get("manual", []))
            for before, after in ((old, draft), (old["fields"], draft["fields"])):
                for key in before.keys() | after.keys():
                    if key != "fields" and before.get(key, "") != after.get(key, ""):
                        manual.add(key)
            row["manual"] = sorted(manual)
            row["draft"] = draft
            self._save(row)
            return row

    def set_art(self, key, version, image):
        picture = audio.artwork(image)
        with self.lock:
            if type(version) is not int:
                raise ValueError("Supply the draft version")
            row = self.row(key, version)
            if row["state"] != "review":
                raise ValueError
            folder = self.root / key
            row["replacement"] = hashlib.sha256(picture).hexdigest()
            publish(folder / (row["replacement"] + ".jpg"), picture, immutable=True)
            row["draft"]["art"] = "replace"
            row["manual"] = sorted(set(row.get("manual", [])) | {"art"})
            self._save(row)
            return row

    def action(self, key, version, action):
        with self.lock:
            if type(version) is not int:
                raise ValueError("Supply the draft version")
            row = self.row(key, version)
            if action == "dismiss" and row["state"] in ("error", "review"):
                row.update(previous=row["state"], state="dismissed")
            elif action == "restore" and row["state"] == "dismissed":
                row["state"] = row.pop("previous")
            elif action == "retry" and row["state"] == "error":
                row["state"] = "waiting"
                self.wakeup.set()
            else:
                raise ValueError
            self._save(row)
            return row

    def matches(self):
        return {
            r["draft"]["spotify"]: r["id"]
            for r in self._rows().values()
            if r["state"] == "review" and r["draft"].get("spotify", "").startswith("spotify:track:")
        }

    @staticmethod
    def _managed(catalog):
        return {
            v["tags"]["receipt"]: k
            for k, v in catalog["tracks"].items()
            if v["tags"].get("receipt")
        }

    def inbox_count(self):
        """Keep the closed sidebar current without loading the prep ledger or sending drafts."""
        with self.lock:
            pending = {
                key
                for key, row in self._rows().items()
                if row["state"] in ("waiting", "review", "error")
            }
            # Catalog admission can survive a crash before the receipt update.
            if pending:
                pending.difference_update(self._managed(self.hub.state()))
            return len(pending)

    def status(self):
        with self.lock:
            rows = self._rows()
            catalog = self.hub.state()
            ledger = self.prep.status()
            managed = self._managed(catalog)
            hints = self._hints() if any(r.get("transfer") for r in rows.values()) else {}
            seen = {}
            for t in catalog["tracks"].values():
                for value in (t["sha256"], t["tags"].get("audioHash")):
                    if value:
                        seen[value] = t["name"]
            for row in rows.values():
                if row["id"] in managed:
                    row["state"] = "admitted"
                    row["uid"] = managed[row["id"]]
                    tags = catalog["tracks"][row["uid"]]["tags"]
                    row["prep"] = tags.get("prep", "pending")
                    row["memberships"] = json.loads(tags.get("filing", "[]"))
                    uid = row["uid"]
                    published = ledger["published"].get(uid, {})
                    row["devices"] = []
                    for device, entries in ledger["devices"].items():
                        receipt = entries.get(uid)
                        if not receipt:
                            continue
                        current = bool(
                            receipt_current(receipt, catalog["tracks"][uid], catalog["revision"])
                            and receipt["sha256"] == catalog["tracks"][uid]["sha256"]
                            and receipt["preparation"] == published.get("preparation")
                        )
                        row["devices"].append(
                            dict(
                                device=device,
                                id=receipt["id"],
                                at=receipt["at"],
                                current=current,
                                active=ledger["active"] == device,
                                ready=bool(
                                    current
                                    and receipt.get("signoff")
                                    and ledger["active"] == device
                                ),
                                cues=len(receipt["cues"]),
                                segments=len(receipt["tempo"]),
                                late=receipt["late"],
                                playlists=receipt["playlists"],
                            )
                        )
                elif row["state"] == "admitted":
                    row["state"] = "archived"
                elif row.get("meta"):
                    if row["state"] == "review" and row.get("transfer") in hints:
                        row["spotifyHint"] = hints[row["transfer"]]
                    m = row["meta"]
                    row["duplicate"] = (
                        seen.get(row["id"]) or seen.get(m["preview"]) or seen.get(m["audio"])
                    )
            return {
                "items": sorted(rows.values(), key=lambda v: v["at"], reverse=True),
                "revision": catalog["revision"],
                "active": ledger["active"],
                "offered": ledger["offered"],
                "warning": self.last_error,
            }

    def _review(self, picks, state, rows=None):
        if not isinstance(picks, list) or not 1 <= len(picks) <= MAX_BATCH:
            raise ValueError("Select 1–100 tracks")
        if rows is None:
            rows = self._rows([pick["id"] for pick in picks])
        seen = set()
        names = set()
        audio_keys = {}
        for t in state["tracks"].values():
            names.add(normalized(t["name"]))
            for k in (t["sha256"], t["tags"].get("audioHash")):
                if k:
                    audio_keys[k] = t["name"]
        result = []
        for pick in picks:
            key = pick["id"]
            if type(pick.get("version")) is not int:
                raise ValueError("Check the item version")
            row = rows.get(key)
            if (
                not row
                or row["version"] != pick["version"]
                or row["state"] != "review"
                or key in seen
            ):
                raise Problem(409, "The selected batch changed. Refresh and review again.")
            seen.add(key)
            if any(t["tags"].get("receipt") == key for t in state["tracks"].values()):
                raise Problem(409, "This intake has already been published")
            d = row["draft"]
            try:
                _validate_draft(d)
                fields = _fields(d)
                name = _name(d["name"])
                if Path(name).suffix.lower() != ".mp3":
                    raise ValueError("Use an MP3 output name")
            except ValueError as exc:
                raise ValueError(f"{row['name']} · {exc}") from exc
            if normalized(name) in names:
                raise ValueError(f"Choose a unique filename for {name}")
            names.add(normalized(name))
            meta = row["meta"]
            duplicate = (
                audio_keys.get(key)
                or audio_keys.get(meta["preview"])
                or audio_keys.get(meta["audio"])
            )
            if duplicate and not d.get("allowDuplicate"):
                raise ValueError(f"{name} matches {duplicate}. Confirm that you want another copy.")
            audio_keys[meta["audio"]] = name
            if d.get("deleteSource") and (
                Path(row["name"]).suffix.lower() not in CLEANUP or not meta["losslessSource"]
            ):
                raise ValueError("Only a WAV or FLAC source can be removed")
            playlists = [INBOX] + [
                p for p in d.get("playlists", []) if playlist_key(p) != playlist_key(INBOX)
            ]
            choice = d.get("art", "keep")
            if choice == "replace" and not row.get("replacement"):
                raise ValueError("Upload a cover first")
            if choice == "normalize" and not row.get("hasArt"):
                raise ValueError("No embedded cover")
            result.append(
                dict(
                    id=key,
                    version=row["version"],
                    original=row["name"],
                    name=name,
                    before=meta["original"],
                    fields=fields,
                    playlists=playlists,
                    spotify=d.get("spotify", ""),
                    art=choice,
                    duplicate=duplicate,
                    deleteSource=d.get("deleteSource", False),
                    origin=row["origin"],
                    copy=meta["source"]["copy"],
                    reused=meta["reused"],
                    warnings=meta["warnings"],
                )
            )
        return result

    def preview(self, picks):
        with self.lock:
            state = self.hub.state()
            diff = self._review(picks, state)
            token = secrets.token_urlsafe(24)
            self.reviews = {k: v for k, v in self.reviews.items() if v[0] > time.monotonic()}
            if len(self.reviews) > 64:
                self.reviews.pop(next(iter(self.reviews)))
            batch = str(uuid4())
            self.reviews[token] = (time.monotonic() + 1800, state["revision"], picks, diff, batch)
            return dict(token=token, revision=state["revision"], changes=diff, batch=batch)

    def commit(self, token):
        with self.lock:
            review = self.reviews.pop(token, None)
            if not review or review[0] < time.monotonic():
                raise Problem(409, "Review the batch again")
            _, revision, picks, diff, batch = review
            state = self.hub.state()
            if revision != state["revision"] or self._review(picks, state) != diff:
                raise Problem(409, "Selection changed. Review the batch again.")
            keys = [p["id"] for p in picks]
            rows = self._rows(keys)
        added = {}
        for entry in diff:
            row = rows[entry["id"]]
            meta = row["meta"]
            folder = self.root / row["id"]
            art = entry["art"]
            image = None
            if art == "normalize":
                image = (folder / "front.jpg").read_bytes()
                if hashlib.sha256(image).hexdigest() != meta["cover"]:
                    raise ValueError("Cover changed")
            if art == "replace":
                image = replacement_path(folder, row["replacement"]).read_bytes()
                if hashlib.sha256(image).hexdigest() != row["replacement"]:
                    raise ValueError("Cover changed")
            with tempfile.TemporaryDirectory(dir=folder) as d:
                out = Path(d) / "ready.mp3"
                sha = audio.render(
                    folder / "preview.mp3",
                    out,
                    meta,
                    entry["fields"],
                    image,
                    remove_art=art == "remove",
                )
                with out.open("rb") as f:
                    self.hub.upload(sha, f, out.stat().st_size)
            uid = added[row["id"]] = str(uuid4())
            tags = dict(
                entry["fields"],
                receipt=row["id"],
                sourceName=row["name"],
                sourceOrigin=row["origin"],
                audioHash=meta["audio"],
                admitted=_time(),
                batch=batch,
                prep="pending",
                spotify=entry["spotify"],
                filing=_json(entry["playlists"]),
                playlists=_json([" / ".join(p) for p in entry["playlists"]]),
                duration=str(round(meta["target"]["length"])),
                bitrate="320",
                sampleRate=str(meta["target"]["sampleRate"]),
                kind="MP3",
                cleanup="after-verification" if entry["deleteSource"] else "keep",
            )
            state["tracks"][uid] = dict(name=entry["name"], sha256=sha, tags=tags)
        self._check_index(state)
        with self.hub.write() as db:
            current = self.hub._state(db)
            locked = self._rows(keys, db=db, lock=True)
            if revision != current["revision"] or self._review(picks, current, locked) != diff:
                raise Problem(409, "Selection changed. Review the batch again.")
            saved = self.hub.append_revision(db, {**state, "device": "libsync staging"})
            for key, uid in added.items():
                row = locked[key]
                row.update(state="admitted", uid=uid, approvedSha=state["tracks"][uid]["sha256"])
                self._save(row, db=db)
        return dict(revision=saved["revision"], ids=list(added.values()), batch=batch)

    def outcome(self, batch, revision, ids):
        """An interrupted browser may confirm its exact batch, never replay an approval."""
        if (
            not isinstance(batch, str)
            or str(UUID(batch)) != batch
            or type(revision) is not int
            or revision < 0
            or not isinstance(ids, list)
            or not 1 <= len(ids) <= MAX_BATCH
            or len(set(ids)) != len(ids)
        ):
            raise ValueError("Invalid batch")
        state = self.hub.state(revision + 1)
        found = {
            t["tags"]["receipt"]: uid
            for uid, t in state["tracks"].items()
            if t["tags"].get("batch") == batch and t["tags"].get("receipt")
        }
        if set(ids) != found.keys():
            raise Problem(409, "No matching approval. Refresh and review.")
        return dict(revision=revision + 1, ids=[found[k] for k in ids], batch=batch)

    def _check_index(self, state):
        index = self.hub.root / "catalog.json"
        return library_index(state, json.loads(index.read_bytes()) if index.exists() else {})

    def filing(self, revision, edits, *, approve=None):
        """Change catalog playlists separately from native prep, with a reviewed diff."""
        with self.lock:
            state = self.hub.state()
            if revision != state["revision"]:
                raise Problem(409, "Library changed. Refresh and check your filing.")
            if not isinstance(edits, list) or not 1 <= len(edits) <= MAX_BATCH:
                raise ValueError
            changes = []
            ids = set()
            index = self._check_index(state)
            for edit in edits:
                uid = edit["uid"]
                if uid in ids or uid not in state["tracks"]:
                    raise ValueError
                ids.add(uid)
                track = state["tracks"][uid]
                tags = track["tags"]
                if tags.get("review") in ("pending", "dismissed"):
                    raise ValueError
                before = [
                    p.get("parts") or [p["path"]]
                    for p in index.get("playlists", [])
                    if uid in p["ids"]
                ]
                after = edit["playlists"]
                if (
                    not isinstance(after, list)
                    or len(after) > 300
                    or len(set(map(playlist_key, after))) != len(after)
                ):
                    raise ValueError("Choose each playlist once")
                labels = edit.get("labels", tags.get("labels", ""))
                if not isinstance(labels, str) or len(labels) > 4096 or "\0" in labels:
                    raise ValueError
                changes.append(
                    dict(
                        uid=uid,
                        name=track["name"],
                        before=before,
                        after=after,
                        oldLabels=tags.get("labels", ""),
                        labels=labels,
                    )
                )
                tags.update(
                    filing=_json(after),
                    playlists=_json([" / ".join(p) for p in after]),
                    labels=labels,
                )
                if tags.get("receipt"):
                    tags["prep"] = (
                        "pending" if playlist_key(INBOX) in map(playlist_key, after) else "filed"
                    )
            self._check_index(state)
            if approve is None:
                key = secrets.token_urlsafe(24)
                if len(self.filings) >= 64:
                    self.filings.pop(next(iter(self.filings)))
                self.filings[key] = (time.monotonic() + 1800, revision, edits, changes)
                return dict(token=key, changes=changes, revision=revision)
            if changes != approve:
                raise Problem(409, "Filing changed. Preview again.")
            result = self.hub.commit({**state, "device": "libsync filing"})
            return {"revision": result["revision"]}

    def file_batch(self, token):
        with self.lock:
            saved = self.filings.pop(token, None)
            if not saved or saved[0] < time.monotonic():
                raise Problem(409, "Review the filing again")
            return self.filing(saved[1], saved[2], approve=saved[3])
