"""Reviewed filing of approved tracks in a closed Rekordbox 6 database.

Only tracks Rekordbox has already imported. Never audio, analysis, cues or grids.
"""

import hashlib
import json
import secrets
import time
from uuid import uuid4

from libsync.exchange import INBOX, digest, library_index, normalized, playlist_key

FIELDS = ("artist", "title")
TABLES = ("djmdContent", "djmdArtist", "djmdPlaylist", "djmdSongPlaylist", "agentRegistry")
_LIVE = "COALESCE(rb_local_deleted,0)=0"
_ROW = "(?,?,?,?,0,0,0,0,NULL,?,?,?)"


def read(db):
    """Tracks by path and ordered regular playlist members. A soft deletion is not a track."""
    tracks, paths, lists, irregular = {}, {}, {}, set()
    for uid, path, title, artist in db.execute(
        """SELECT c.ID,COALESCE(c.FolderPath,''),COALESCE(c.Title,''),COALESCE(a.Name,'')
        FROM djmdContent c LEFT JOIN djmdArtist a ON a.ID=c.ArtistID
        WHERE COALESCE(c.rb_local_deleted,0)=0"""
    ):
        tracks[str(uid)] = dict(path=path, title=title, artist=artist)
        if path:
            paths.setdefault(normalized(path), []).append(str(uid))
    for playlist, content, number in db.execute(
        f"SELECT PlaylistID,ContentID,TrackNo FROM djmdSongPlaylist WHERE {_LIVE} ORDER BY PlaylistID,TrackNo,ID"
    ):
        members = lists.setdefault(str(playlist), [])
        members.append(str(content))
        if number != len(members):
            irregular.add(str(playlist))
    return dict(tracks=tracks, paths=paths, lists=lists, irregular=sorted(irregular))


def outline(index, library):
    """What a reader can compare across a write: fields by track, members by folder path."""
    names = {item["uid"]: key for key, item in index.items()}
    kinds = {key: (item["kind"], item["parts"]) for key, item in index.items()}
    members = {names[uid]: ids for uid, ids in library["lists"].items() if uid in names}
    return library["tracks"], kinds, members, library["irregular"]


def expected(index, library, edits):
    tracks, kinds, members, irregular = outline(index, library)
    tracks = {uid: dict(row) for uid, row in tracks.items()}
    kinds, members = dict(kinds), {k: list(v) for k, v in members.items()}
    for uid, values in edits["fields"]:
        tracks[uid].update(values)
    for parts, ids in edits["file"]:
        key = playlist_key(parts)
        for depth in range(1, len(key)):
            kinds.setdefault(key[:depth], (1, parts[:depth]))
        kinds.setdefault(key, (0, parts))
        members.setdefault(key, []).extend(ids)
    inbox = playlist_key(INBOX)
    if edits["leave"]:
        members[inbox] = [uid for uid in members[inbox] if uid not in edits["leave"]]
        if not members[inbox]:
            del members[inbox]
    return tracks, kinds, {k: v for k, v in members.items() if v}, irregular


def _snapshot(db):
    """Edited tables by row. Every other table, cues and analysis included, as one digest."""
    result = {}
    for (name,) in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall():
        cursor = db.execute(f'SELECT * FROM "{name}"')
        columns = [c[0] for c in cursor.description]
        if name in TABLES:
            result[name] = (columns, {row[0]: row for row in cursor})
        else:
            state = hashlib.sha256(repr(columns).encode())
            for row in sorted(cursor, key=repr):
                state.update(repr(row).encode())
            result[name] = state.hexdigest()
    return result


def _different(columns, old, new):
    return {c for c, a, b in zip(columns, old, new, strict=True) if a != b}


def _audit(before, after, edits, inbox, created):
    """Allow only the reviewed rows and columns. Anything else aborts before commit."""
    stamp = {"rb_local_usn", "updated_at"}
    allowed = {
        "djmdContent": ({uid for uid, _ in edits["fields"]}, {"Title", "ArtistID"} | stamp),
        "djmdArtist": (set(), set()),
        "djmdPlaylist": (set(), set()),
        "djmdSongPlaylist": (None, {"TrackNo"} | stamp),
        "agentRegistry": ({"localUpdateCount"}, {"int_1", "updated_at"}),
    }
    for name, old in before.items():
        new = after.get(name)
        if name not in TABLES:
            if new != old:
                raise ValueError(f"Unexpected change in {name}. Originals preserved.")
            continue
        columns, rows = old
        ids, fields = allowed[name]
        for key, row in rows.items():
            current = new[1].get(key)
            if current == row:
                continue
            if name == "djmdSongPlaylist":
                # Only the staging list loses reviewed members and closes the gaps.
                position = dict(zip(columns, row, strict=True))
                if position["PlaylistID"] != inbox:
                    raise ValueError("Unexpected playlist member change. Originals preserved.")
                if current is None:
                    if position["ContentID"] not in edits["leave"]:
                        raise ValueError("Unexpected member removal. Originals preserved.")
                    continue
            elif current is None or key not in ids:
                raise ValueError(f"Unexpected change in {name}. Originals preserved.")
            if not _different(columns, row, current) <= fields:
                raise ValueError(f"Unexpected field change in {name}. Originals preserved.")
        added = new[1].keys() - rows.keys()
        if added != created.get(name, set()):
            raise ValueError(f"Unexpected new rows in {name}. Originals preserved.")
    if after.keys() != before.keys():
        raise ValueError("Unexpected table change. Originals preserved.")


def write(db, xml, index, edits, clock, usn, insert):
    _, timestamp = clock
    before = _snapshot(db)
    created = {name: set() for name in TABLES}
    for uid, values in edits["fields"]:
        if "title" in values:
            db.execute("UPDATE djmdContent SET Title=? WHERE ID=?", (values["title"], uid))
        if "artist" in values:
            name = values["artist"]
            found = db.execute(
                f"SELECT ID FROM djmdArtist WHERE Name=? AND {_LIVE} ORDER BY created_at,ID",
                (name,),
            ).fetchone()
            if found:
                artist = found[0]
            else:
                artist = str(secrets.randbelow(2**28 - 1) + 1)
                if db.execute("SELECT 1 FROM djmdArtist WHERE ID=?", (artist,)).fetchone():
                    raise ValueError("Artist ID in use. Review again.")
                db.execute(
                    "INSERT INTO djmdArtist (ID,Name,SearchStr,UUID,rb_data_status,rb_local_data_status,"
                    "rb_local_deleted,rb_local_synced,usn,rb_local_usn,created_at,updated_at) VALUES "
                    + _ROW,
                    (artist, name, None, str(uuid4()), usn(db, timestamp), timestamp, timestamp),
                )
                created["djmdArtist"].add(artist)
            db.execute("UPDATE djmdContent SET ArtistID=? WHERE ID=?", (artist, uid))
        changed = db.execute(
            f"UPDATE djmdContent SET rb_local_usn=?,updated_at=? WHERE ID=? AND {_LIVE}",
            (usn(db, timestamp), timestamp, uid),
        )
        if changed.rowcount != 1:
            raise ValueError("Track changed. Review again.")
    nodes = {key: item["uid"] for key, item in index.items()}
    for parts, ids in edits["file"]:
        key = playlist_key(parts)
        for depth in range(1, len(key) + 1):
            if key[:depth] not in nodes:
                parent = nodes[key[: depth - 1]] if depth > 1 else "root"
                kind = 0 if depth == len(key) else 1
                nodes[key[:depth]] = insert(db, xml, parent, parts[depth - 1], kind, None, clock)
                created["djmdPlaylist"].add(nodes[key[:depth]])
        target = nodes[key]
        (count,) = db.execute(
            f"SELECT COUNT(*) FROM djmdSongPlaylist WHERE PlaylistID=? AND {_LIVE}", (target,)
        ).fetchone()
        for uid in ids:
            count += 1
            row = str(uuid4())
            db.execute(
                "INSERT INTO djmdSongPlaylist (ID,PlaylistID,ContentID,TrackNo,UUID,rb_data_status,"
                "rb_local_data_status,rb_local_deleted,rb_local_synced,usn,rb_local_usn,created_at,"
                "updated_at) VALUES (?," + _ROW[1:],
                (row, target, uid, count, str(uuid4()), usn(db, timestamp), timestamp, timestamp),
            )
            created["djmdSongPlaylist"].add(row)
    inbox = nodes.get(playlist_key(INBOX))
    if edits["leave"]:
        marks = ",".join("?" * len(edits["leave"]))
        db.execute(
            f"DELETE FROM djmdSongPlaylist WHERE PlaylistID=? AND ContentID IN ({marks})",
            (inbox, *edits["leave"]),
        )
        remaining = db.execute(
            f"SELECT ID,TrackNo FROM djmdSongPlaylist WHERE PlaylistID=? AND {_LIVE} ORDER BY TrackNo,ID",
            (inbox,),
        ).fetchall()
        for position, (row, number) in enumerate(remaining, 1):
            if number != position:
                db.execute(
                    "UPDATE djmdSongPlaylist SET TrackNo=?,rb_local_usn=?,updated_at=? WHERE ID=?",
                    (position, usn(db, timestamp), timestamp, row),
                )
    _audit(before, _snapshot(db), edits, inbox, created)
    db.commit()
    xml.save()


def propose(state, tracks, local, music, index, library):
    """One row per approved track that Rekordbox holds and that still differs."""
    order = {
        playlist_key(p["parts"]): p["ids"] for p in library_index(state, {}).get("playlists", [])
    }
    inbox = playlist_key(INBOX)
    staged = set(library["lists"].get(index.get(inbox, {}).get("uid"), []))
    rows, waiting = [], 0
    for uid, track in sorted(tracks.items(), key=lambda pair: pair[1]["name"]):
        path = music / track["name"]
        found = library["paths"].get(normalized(str(path)), [])
        if not found:
            waiting += 1
            continue
        tags = track["tags"]
        wanted = json.loads(tags["filing"])
        row = dict(uid=uid, name=track["name"], native="", fields=[], add=[], leave=False)
        rows.append(row)
        reason = ""
        if len(found) > 1:
            reason = "Rekordbox lists this file more than once. Resolve the duplicate first."
        elif (
            uid not in local
            or local[uid]["sha256"] != track["sha256"]
            or path.is_symlink()
            or not path.is_file()
            or digest(path) != track["sha256"]
        ):
            reason = "Missing or changed MP3 on this Mac. Check Sync first."
        else:
            native = row["native"] = found[0]
            current = library["tracks"][native]
            for field in FIELDS:
                value = tags.get(field, "")
                if value != current[field]:
                    if not value.strip() or len(value) > 255 or any(ord(c) < 32 for c in value):
                        reason = f"Fix the {field} in libsync first."
                    row["fields"].append(dict(field=field, old=current[field], new=value))
            for parts in wanted:
                key = playlist_key(parts)
                node = index.get(key)
                parents = [index.get(key[:n]) for n in range(1, len(key))]
                if (
                    node
                    and (node["kind"] != 0 or node["parts"] != parts)
                    or any(
                        p and (p["kind"] != 1 or p["parts"] != parts[: i + 1])
                        for i, p in enumerate(parents)
                    )
                ):
                    reason = (
                        "Rekordbox uses "
                        + " / ".join(parts)
                        + " for a folder, an intelligent playlist or a different spelling."
                    )
                elif node and node["uid"] in library["irregular"]:
                    reason = "Check the order of " + " / ".join(parts) + " in Rekordbox first."
                elif not node or native not in library["lists"].get(node["uid"], []):
                    row["add"].append(parts)
            if (
                native in staged
                and inbox not in {playlist_key(p) for p in wanted}
                and index[inbox]["kind"] == 0
            ):
                if index[inbox]["uid"] in library["irregular"]:
                    reason = "Check the order of the staging playlist in Rekordbox first."
                row["leave"] = True
        row["reason"] = reason
        if not (reason or row["fields"] or row["add"] or row["leave"]):
            rows.pop()
    return rows, waiting, order


def edits(rows, choices, order):
    """Selected rows as database operations. Members follow libsync's playlist order."""
    if not isinstance(choices, list) or len(choices) != len(rows) or not any(choices):
        raise ValueError("Choose at least one change.")
    fields, lists, leave = [], {}, []
    for row, choice in zip(rows, choices, strict=True):
        if choice is False:
            continue
        if choice is not True or row["reason"]:
            raise ValueError("Invalid filing decision.")
        if row["fields"]:
            fields.append((row["native"], {f["field"]: f["new"] for f in row["fields"]}))
        for parts in row["add"]:
            lists.setdefault(playlist_key(parts), (parts, []))[1].append(
                (row["uid"], row["native"])
            )
        if row["leave"]:
            leave.append(row["native"])
    file = []
    for key, (parts, members) in sorted(lists.items()):
        rank = {uid: i for i, uid in enumerate(order.get(key, []))}
        members.sort(key=lambda pair: (rank.get(pair[0], len(rank)), pair[0]))
        file.append((parts, [native for _, native in members]))
    return dict(fields=fields, file=file, leave=sorted(leave))


class Filing:
    """Called under the local sync lock. The preview is rebuilt and compared before any write."""

    def __init__(self, client, workspace):
        self.client = client
        self.workspace = workspace
        self.pending = None

    def review(self, body, state, data, tracks):
        from libsync.rule_store import RuleStore

        store = RuleStore(self.workspace)
        stamp = store.stamp()
        local = (data["state"] or {}).get("tracks", {})
        with store.filing(stamp) as (_, index, library):
            rows, waiting, order = propose(state, tracks, local, self.client.music, index, library)
        evidence = (stamp, str(store.root), state["revision"], body.get("generation"), rows)
        if body["action"] == "filePreview":
            token = secrets.token_urlsafe()
            self.pending = (token, evidence, time.monotonic() + 600)
            return dict(token=token, rows=rows, waiting=waiting, revision=state["revision"])
        pending, self.pending = self.pending, None
        if (
            not pending
            or pending[:2] != (body.get("token"), evidence)
            or time.monotonic() > pending[2]
        ):
            raise ValueError("Preview expired. Review direct filing again.")
        changes = edits(rows, body.get("choices"), order)
        with store.filing(stamp, changes) as (folder, _, _):
            backup = store.install(folder, stamp)
        return dict(
            tracks=sum(body["choices"]),
            fields=len(changes["fields"]),
            playlists=len(changes["file"]),
            backup=backup,
        )
