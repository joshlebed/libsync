"""Opt-in, Mac-local Rekordbox 6 database edits. Only open private copies."""

import hashlib
import os
import secrets
import shutil
import stat
import tempfile
import xml.etree.ElementTree as ET
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from libsync import native_filing, smart
from libsync.durable import publish
from libsync.exchange import playlist_key

FILES = ("master.db", "masterPlaylists6.xml")
_PROPERTIES = {"title": "name", "plays": "counter"}
_OPERATORS = {
    "is": 1,
    "neq": 2,
    "gt": 3,
    "lt": 4,
    "contains": 8,
    "excludes": 9,
    "starts": 10,
    "ends": 11,
}


def encode(rule, uid, automatic=0):
    from pyrekordbox.masterdb.smartlist import SmartList

    smart.check_native(rule)
    result = SmartList(logical_operator=1 if rule["match"] == "all" else 2, auto_update=automatic)
    result.playlist_id = uid
    for row in rule["conditions"]:
        prop = _PROPERTIES.get(row["field"], row["field"])
        result.add_condition(prop, _OPERATORS[row["op"]], row["value"])
    # The database uses unsigned IDs. The rule uses signed 32-bit decimal.
    # SmartList.to_xml() subtracts 2**32 even from small positive IDs.
    numeric = int(uid)
    if not 0 < numeric < 2**32:
        raise ValueError("Invalid native playlist ID.")
    node = ET.fromstring(result.to_xml())
    node.set("Id", str(numeric if numeric < 2**31 else numeric - 2**32))
    return ET.tostring(node, encoding="unicode")


def decode(raw, uid):
    """Only edit rules we can serialize back without losing a single condition."""
    from pyrekordbox.masterdb.smartlist import SmartList

    if not isinstance(raw, str) or len(raw) > 65536 or "<!" in raw:
        raise ValueError("Unsupported definition")
    source = SmartList()
    source.parse(raw)
    fields = {_PROPERTIES.get(k, k): k for k in smart.NATIVE_TEXT | smart.NATIVE_NUMBER}
    ops = {v: k for k, v in _OPERATORS.items()}
    rule = dict(
        match={1: "all", 2: "any"}[source.logical_operator],
        conditions=[
            dict(field=fields[c.property], op=ops[c.operator], value=c.value_left)
            for c in source.conditions
        ],
    )
    if source.auto_update not in (0, 1) or ET.canonicalize(
        encode(rule, uid, source.auto_update), strip_text=True
    ) != ET.canonicalize(raw, strip_text=True):
        raise ValueError("Unsupported condition data")
    return rule, source.auto_update


def require_closed():
    import psutil

    for process in psutil.process_iter(["name"]):
        if (process.info["name"] or "").casefold() in {"rekordbox", "rekordboxagent"}:
            raise ValueError("Quit Rekordbox and its agent, then refresh again.")


def configured():
    return bool(os.getenv("LIBSYNC_REKORDBOX_DIR") and os.getenv("LIBSYNC_REKORDBOX_KEY_FILE"))


def _inspect(db, xml):
    if xml.rekordbox_version != "6.8.8" or xml.automatic_sync != "0":
        raise ValueError("Requires Rekordbox 6.8.8 with automatic sync off.")
    if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ValueError("Rekordbox database integrity check failed.")
    rows = {
        str(uid): (str(parent), name, kind, raw, identity)
        for uid, parent, name, kind, raw, identity in db.execute(
            "SELECT ID,ParentID,Name,Attribute,SmartList,UUID FROM djmdPlaylist WHERE COALESCE(rb_local_deleted,0)=0"
        )
    }
    result = {}
    ids = [node["Id"] for node in xml.get_playlists()]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate IDs in the Rekordbox playlist index.")
    identities = set()
    for uid, (parent, name, kind, raw, identity) in rows.items():
        if uid == "root":
            continue
        parts = [name]
        while parent != "root":
            if len(parts) >= 32 or parent not in rows or rows[parent][2] != 1:
                raise ValueError("Check the Rekordbox folder hierarchy.")
            parent, folder, *_ = rows[parent]
            parts.insert(0, folder)
        key = playlist_key(parts)
        if key in result:
            raise ValueError("Resolve duplicate Rekordbox names in " + " / ".join(parts))
        item = dict(parts=parts, uid=uid, uuid=identity, kind=kind)
        if kind == 4:
            if not identity or identity in identities:
                raise ValueError("Missing or duplicate intelligent playlist identity.")
            identities.add(identity)
            try:
                node = xml.get(uid)
                if (
                    not node
                    or node["Attribute"] != 4
                    or node["Lib_Type"] != 0
                    or int(node["ParentId"], 16)
                    != (0 if rows[uid][0] == "root" else int(rows[uid][0]))
                ):
                    raise ValueError("Inconsistent playlist index")
                item["rule"], item["automatic"] = decode(raw, uid)
            except (ValueError, KeyError, TypeError, ET.ParseError, OverflowError):
                item["blocked"] = True
        result[key] = item
    return result


def _clock():
    now = datetime.now(UTC)
    return now, now.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3] + " +00:00"


def _usn(db, timestamp):
    """Every changed row takes the next local update number, as a native edit does."""
    db.execute(
        "UPDATE agentRegistry SET int_1=int_1+1,updated_at=? WHERE registry_id='localUpdateCount'",
        (timestamp,),
    )
    (usn,) = db.execute(
        "SELECT int_1 FROM agentRegistry WHERE registry_id='localUpdateCount'"
    ).fetchone() or (None,)
    if not isinstance(usn, int):
        raise ValueError("Missing Rekordbox update counter.")
    return usn


def _guard(db, tables):
    marks = ",".join("?" * len(tables))
    if db.execute(
        f"SELECT 1 FROM sqlite_master WHERE type='trigger' AND lower(tbl_name) IN ({marks})",
        [t.lower() for t in tables],
    ).fetchone():
        raise ValueError("Unsupported Rekordbox database triggers. Originals preserved.")


def _insert(db, xml, parent, name, kind, raw, clock):
    """Append a folder or playlist after its siblings and index it."""
    now, timestamp = clock
    uid = str(secrets.randbelow(2**28 - 1) + 1)
    if xml.get(uid) or db.execute("SELECT 1 FROM djmdPlaylist WHERE ID=?", (uid,)).fetchone():
        raise ValueError("Playlist ID in use. Refresh again.")
    db.execute(
        """INSERT INTO djmdPlaylist
      (ID,Seq,Name,ImagePath,Attribute,ParentID,SmartList,UUID,rb_data_status,
      rb_local_data_status,rb_local_deleted,rb_local_synced,usn,rb_local_usn,created_at,updated_at)
      VALUES (?,(SELECT COALESCE(MAX(Seq),0)+1 FROM djmdPlaylist WHERE ParentID=?),?,?,?,?,?,?,0,0,0,0,NULL,?,?,?)""",
        (
            uid,
            parent,
            name,
            None,
            kind,
            parent,
            raw and raw(uid),
            str(uuid4()),
            _usn(db, timestamp),
            timestamp,
            timestamp,
        ),
    )
    xml.add(uid, parent, kind, now, lib_type=0, check_type=0)
    return uid


def _write(db, xml, index, updates):
    """Append at the end or change a rule in place. Keep all track and cue rows intact."""
    _guard(db, ("djmdPlaylist", "agentRegistry"))
    clock = now, timestamp = _clock()
    for row in updates:
        parts, rule = row["parts"], row["rule"]
        key = playlist_key(parts)
        old = index.get(key)
        if old:
            if old["kind"] != 4 or old.get("blocked") or old["parts"] != parts:
                raise ValueError("Cannot replace this playlist.")
            raw = encode(rule, old["uid"], old["automatic"])
            changed = db.execute(
                "UPDATE djmdPlaylist SET SmartList=?,rb_local_usn=?,updated_at=? WHERE ID=? AND Attribute=4",
                (raw, _usn(db, timestamp), timestamp, old["uid"]),
            )
            if changed.rowcount != 1:
                raise ValueError("Playlist changed.")
            xml.update(old["uid"], updated_at=now)
        else:
            parent = "root"
            if len(parts) > 1:
                folder = index.get(key[:-1])
                if not folder or folder["kind"] != 1 or folder["parts"] != parts[:-1]:
                    raise ValueError("Create the matching folder in Rekordbox first.")
                parent = folder["uid"]
            _insert(db, xml, parent, parts[-1], 4, lambda uid, rule=rule: encode(rule, uid), clock)
    db.commit()
    xml.save()


def _hashes(root):
    if any(
        os.path.lexists(root / ("master.db" + suffix)) for suffix in ("-wal", "-shm", "-journal")
    ):
        raise ValueError("The Rekordbox database is busy. Let it finish closing.")
    items = []
    for name in FILES:
        path = root / name
        if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError("Choose the original Rekordbox database and playlist index.")
        with path.open("rb") as f:
            items.append(hashlib.file_digest(f, "sha256").hexdigest())
    return items


class RuleStore:
    def __init__(self, workspace):
        if not configured():
            raise ValueError("No authorized Rekordbox connection configured on this Mac.")
        self.root = Path(os.environ["LIBSYNC_REKORDBOX_DIR"])
        self.secret = Path(os.environ["LIBSYNC_REKORDBOX_KEY_FILE"])
        self.workspace = workspace
        self.pending = workspace / "rules-interrupted"
        if (
            not self.root.is_absolute()
            or self.root.resolve() != self.root
            or not self.secret.is_absolute()
        ):
            raise ValueError("Use absolute, local Rekordbox paths.")

    def stamp(self):
        require_closed()
        if self.pending.exists():
            raise ValueError(
                "An interrupted playlist install needs review. Check the recovery folder before reopening Rekordbox."
            )
        return _hashes(self.root)

    def _access(self, folder, updates=(), edits=None, library=False):
        from pyrekordbox.masterdb.aux_files import MasterPlaylistXml
        from sqlcipher3 import dbapi2 as sql

        try:
            with open(
                self.secret,
                "rb",
                opener=lambda path, flags: os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK),
            ) as f:
                info = os.fstat(f.fileno())
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.getuid()
                    or info.st_mode & 0o077
                    or not 0 < info.st_size <= 4096
                ):
                    raise ValueError(
                        "The local database credential must be a private file owned by this user."
                    )
                key = f.read(4097).rstrip(b"\r\n")
        except OSError:
            raise ValueError("Check the private database credential on this Mac.") from None
        if not key or len(key) > 4096 or b"\0" in key:
            raise ValueError("Invalid local database credential.")
        try:
            with closing(sql.connect(str(folder / FILES[0]))) as db:
                db.set_key(key)
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("PRAGMA foreign_keys=ON")
                xml = MasterPlaylistXml(db_dir=folder)
                index = _inspect(db, xml)
                if updates:
                    _write(db, xml, index, updates)
                if edits:
                    _guard(db, native_filing.TABLES)
                    native_filing.write(db, xml, index, edits, _clock(), _usn, _insert)
                return index, native_filing.read(db) if library else None
        except (sql.Error, ET.ParseError, AttributeError, KeyError, TypeError, IndexError):
            raise ValueError(
                "Could not verify this Rekordbox database and playlist index. Check access and compatibility."
            ) from None

    @contextmanager
    def _copy(self, stamp):
        with tempfile.TemporaryDirectory(dir=self.workspace) as tmp:
            folder = Path(tmp)
            for name in FILES:
                shutil.copyfile(self.root / name, folder / name)
            if _hashes(folder) != stamp or self.stamp() != stamp:
                raise ValueError("Rekordbox changed. Refresh again.")
            yield folder

    @contextmanager
    def filing(self, stamp, edits=None):
        """Read tracks and regular playlists. With edits, write and reread the private copy."""
        with self._copy(stamp) as folder:
            index, library = self._access(folder, library=True)
            if edits:
                expected = native_filing.expected(index, library, edits)
                self._access(folder, edits=edits)
                index, library = self._access(folder, library=True)
                if native_filing.outline(index, library) != expected:
                    raise ValueError("Rekordbox failed the filing readback. Originals preserved.")
            yield folder, index, library

    @contextmanager
    def stage(self, stamp, updates=()):
        with self._copy(stamp) as folder:
            index, _ = self._access(folder, updates)
            if updates:
                checked, _ = self._access(folder)
                expected = {playlist_key(item["parts"]): item["rule"] for item in updates}
                if (
                    checked.keys() != index.keys() | expected.keys()
                    or any(checked[k] != item for k, item in index.items() if k not in expected)
                    or any(checked[k].get("rule") != rule for k, rule in expected.items())
                ):
                    raise ValueError("Rekordbox failed the rule readback. Originals preserved.")
                index = checked
            yield folder, index

    def install(self, folder, stamp):
        """Keep a verified pair. A hard stop between replacements leaves a durable marker."""
        if self.stamp() != stamp:
            raise ValueError("Rekordbox changed before install. Refresh again.")
        target = _hashes(folder)
        backup = Path(tempfile.mkdtemp(prefix="rules-backup-", dir=self.workspace))
        for name in FILES:
            publish(backup / name, (self.root / name).read_bytes())
        if _hashes(backup) != stamp or self.stamp() != stamp:
            raise ValueError("Recovery copy mismatch. Refresh again.")
        publish(self.pending, backup.name.encode(), immutable=True)
        try:
            for i, name in enumerate(FILES):
                require_closed()
                if _hashes(self.root) != target[:i] + stamp[i:]:
                    raise ValueError("Rekordbox changed during install.")
                publish(self.root / name, (folder / name).read_bytes())
            if _hashes(self.root) != target:
                raise ValueError("Playlist verification failed.")
        except Exception:
            require_closed()
            current = _hashes(self.root)
            if all(h in (stamp[i], target[i]) for i, h in enumerate(current)):
                for i, name in enumerate(FILES):
                    require_closed()
                    if _hashes(self.root) != stamp[:i] + current[i:]:
                        raise ValueError("Check interrupted playlist recovery.") from None
                    if current[i] != stamp[i]:
                        publish(self.root / name, (backup / name).read_bytes())
                if _hashes(self.root) == stamp:
                    self.pending.unlink()
            raise
        self.pending.unlink()
        return backup.name
