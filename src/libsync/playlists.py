"""Reviewed playlist commands. Paths are arrays, including when a name contains a slash."""

import hashlib
import json
from copy import deepcopy
from itertools import zip_longest

from libsync import smart
from libsync.exchange import INBOX, check_layout, library_index, playlist_key
from libsync.hub import Problem
from libsync.projection import display_tracks


def layout(hub, state):
    path = hub.root / "catalog.json"
    imported = json.loads(path.read_bytes()) if path.exists() else {}
    index = library_index(state, imported)
    result = {
        "playlists": [
            {**p, "parts": p.get("parts") or [p["path"]], "ids": list(p["ids"])}
            for p in index.get("playlists", [])
        ],
        "folders": list(index.get("folders", [])),
        "smart": deepcopy(state.get("layout", {}).get("smart", [])),
    }

    # Bind by original identity once. A copy or reused name never inherits a Spotify link.
    if "layout" not in state:
        from libsync.spotify_compare import playlist_links

        links, _ = playlist_links(imported)
        linked = {tuple(parts) for parts, _ in links.values()}
        for row in result["playlists"]:
            if tuple(row["parts"]) in linked:
                row["source"] = row["parts"]
    return result


def _paths(tree):
    for field in ("playlists", "smart"):
        for item in tree[field]:
            yield item["parts"], field, item
    for parts in tree["folders"]:
        yield parts, "folders", parts


def _target(tree, parts):
    key = playlist_key(parts)
    matches = [(kind, item) for path, kind, item in _paths(tree) if playlist_key(path) == key]
    if len(matches) != 1:
        raise ValueError("Playlist missing or ambiguous. Check its folder and name.")
    return matches[0]


def _destination(tree, parts, *, folder=False):
    key = playlist_key(parts)
    if parts[-1] != parts[-1].strip():
        raise ValueError("Remove spaces around the name")
    if key == playlist_key(INBOX) or (not folder and key == playlist_key(INBOX)[:1]):
        raise ValueError("This name is reserved for Staging")
    if len(parts) > 1 and _target(tree, parts[:-1])[0] != "folders":
        raise ValueError("Choose a parent folder")
    if any(playlist_key(p) == key for p, _, _ in _paths(tree)):
        raise ValueError("This name is already in use in that folder")


def _selection(ids, tracks):
    if (
        not isinstance(ids, list)
        or not all(isinstance(uid, str) and uid in tracks for uid in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("Choose distinct tracks from this library")
    if any(tracks[uid]["tags"].get("review") in ("pending", "dismissed") for uid in ids):
        raise ValueError("Finish reviewing those tracks before filing them")
    return ids


def _members(item, command, tracks):
    op = command["op"]
    ids = _selection(command["ids"], tracks)
    if not ids:
        raise ValueError("Select tracks first")
    before = item["ids"]
    batch = set(ids)
    if op == "add":
        existing = set(before)
        added = [uid for uid in ids if uid not in existing]
        if not added:
            raise ValueError("These tracks are already in this playlist")
        item["ids"] = before + added
        return
    if not batch <= set(before):
        raise ValueError("Choose tracks in this playlist")
    keep = [uid for uid in before if uid not in batch]
    if op == "remove":
        item["ids"] = keep
        return
    if len(set(before)) != len(before):
        raise ValueError("This imported playlist contains repeats. Resolve them before reordering.")
    position = command["position"]
    if type(position) is not int or not 1 <= position <= len(keep) + 1:
        raise ValueError(f"Choose a start position from 1 to {len(keep) + 1}")
    index = position - 1
    item["ids"] = keep[:index] + [uid for uid in before if uid in batch] + keep[index:]
    if item["ids"] == before:
        raise ValueError("Already in that position")


def _change(tree, command, tracks):
    op = command["op"]
    parts = command["parts"]
    key = playlist_key(parts)
    if op in ("smart", "rules"):
        smart.check_native(command["rule"])
        if not smart.extended_rules() and smart.requires_upgrade(command["rule"]):
            raise ValueError(smart.UPGRADE)
    if op in ("create", "folder", "smart"):
        _destination(tree, parts, folder=op == "folder")
        if op == "folder":
            tree["folders"].append(parts)
        elif op == "smart":
            tree["smart"].append(dict(parts=parts, rule=command["rule"]))
        else:
            tree["playlists"].append(
                dict(
                    parts=parts,
                    path=" / ".join(parts),
                    ids=_selection(command.get("ids", []), tracks),
                )
            )
        return
    kind, item = _target(tree, parts)
    if op in ("add", "remove", "move") and kind == "playlists":
        _members(item, command, tracks)
    elif op == "rules" and kind == "smart":
        smart.check_native(item["rule"])
        item["rule"] = command["rule"]
    elif op == "duplicate" and kind != "folders":
        target = command["to"]
        _destination(tree, target)
        clone = {**item, "parts": target}
        if kind == "playlists":
            clone.pop("source", None)
            clone["path"] = " / ".join(target)
        tree[kind].append(clone)
    elif op in ("delete", "rename"):
        if key == playlist_key(INBOX) or (kind == "folders" and key == playlist_key(INBOX)[:1]):
            raise ValueError("Keep the staging destination for new arrivals")
        if kind == "folders" and any(
            playlist_key(path)[: len(key)] == key and len(path) > len(key)
            for path, _, _ in _paths(tree)
        ):
            raise ValueError("Move the contents out of this folder first")
        at = tree[kind].index(item)
        tree[kind].remove(item)
        if op == "rename":
            target = command["to"]
            _destination(tree, target, folder=kind == "folders")
            if kind == "folders":
                tree[kind].insert(at, target)
            else:
                item["parts"] = target
                if kind == "playlists":
                    item["path"] = " / ".join(target)
                tree[kind].insert(at, item)
    else:
        raise ValueError("Choose a compatible playlist action")


def _memberships(tree):
    by_track = {}
    for entry in tree["playlists"]:
        for uid in dict.fromkeys(entry["ids"]):
            by_track.setdefault(uid, []).append(entry["parts"])
    return by_track


def _apply_filing(state, before, after, command):
    old, new = _memberships(before), _memberships(after)
    moved = set(command["ids"]) if command["op"] == "move" else set()
    for uid, track in state["tracks"].items():
        tags = track["tags"]
        if uid in moved and tags.get("receipt"):
            # Old native receipts must be rechecked even when only relative order changed.
            tags["orderRevision"] = str(state["revision"] + 1)
        paths = new.get(uid, [])
        if paths != old.get(uid, []):
            tags["filing"] = json.dumps(paths, ensure_ascii=False)
            tags["playlists"] = json.dumps([" / ".join(p) for p in paths], ensure_ascii=False)
            if tags.get("receipt"):
                tags["prep"] = "pending" if INBOX in paths else "filed"


def _summary(kind, item, tracks):
    if kind == "folders":
        return "Folder"
    if kind == "smart":
        rule = item["rule"]
        count = len(smart.members(rule, display_tracks(tracks)))
        return f"{count} matches · {rule['match']} of " + ", ".join(
            f"{r['field']} {r['op']} {r['value']}" for r in rule["conditions"]
        )
    count = len(item["ids"])
    return "1 track" if count == 1 else f"{count} tracks"


def _positions(old, new):
    # Inserting or removing a track shifts the entire tail. Show only the
    # affected occurrences unless the relative order itself changed.
    if len(old) != len(new):
        adding = len(new) > len(old)
        long, short = (new, old) if adding else (old, new)
        kept = set(short)
        if [uid for uid in long if uid in kept] == short:
            for i, uid in enumerate(long, 1):
                if uid not in kept:
                    yield (i, None, uid) if adding else (i, uid, None)
            return
    for i, (a, b) in enumerate(zip_longest(old, new), 1):
        if a != b:
            yield i, a, b


def diff(before, after, state):
    """Render only affected destinations and positions, including duplicate occurrences."""

    def index(tree):
        return {(kind, tuple(parts)): item for parts, kind, item in _paths(tree)}

    left, right = index(before), index(after)
    if len(left) != sum(1 for _ in _paths(before)):
        raise ValueError("Resolve duplicate playlist names in this folder first")
    for key in sorted(left.keys() | right.keys()):
        kind, parts = key
        a, b = left.get(key), right.get(key)
        if a == b:
            continue
        values = [_summary(kind, item, state) if item else "Absent" for item in (a, b)]
        fields = {"Playlist": values}
        if kind == "playlists" and (a or b).get("source") and not b:
            rebound = any(row.get("source") == a["source"] for row in after["playlists"])
            fields["Spotify link"] = [
                "Linked",
                "Follows rename" if rebound else "Unlinked in libsync",
            ]
        if kind == "playlists":
            old, new = [(v or {}).get("ids", []) for v in (a, b)]
            for i, x, y in _positions(old, new):
                fields[f"#{i}"] = [state["tracks"][uid]["name"] if uid else None for uid in (x, y)]
        yield {"name": " / ".join(parts), "fields": fields}


def _refresh(tree, command, tracks, hub):
    """One journal entry for reviewed native imports. Never accept a replacement tree."""
    rows = command["items"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 500:
        raise ValueError("Review up to 500 intelligent playlists.")
    seen = set()
    originals = None
    for row in rows:
        parts = row["parts"]
        key = playlist_key(parts)
        if row["op"] not in ("smart", "rules", "adopt") or key in seen:
            raise ValueError("Invalid or repeated intelligent playlist change.")
        seen.add(key)
        if row["op"] == "adopt":
            # An XML import represented an intelligent playlist as a fixed list.
            # Conversion must never discard manual edits or a Spotify mapping.
            kind, item = _target(tree, parts)
            if originals is None:
                index = hub.root / "catalog.json"
                originals = json.loads(index.read_bytes())["playlists"] if index.exists() else []
            original = [p for p in originals if (p.get("parts") or [p["path"]]) == parts]
            if (
                kind != "playlists"
                or item.get("source")
                or len(original) != 1
                or item["ids"] != original[0]["ids"]
                or any(tracks[i]["tags"].get("receipt") for i in item["ids"])
            ):
                raise ValueError(
                    "Keep the linked, edited or unrecognized regular playlist " + " / ".join(parts)
                )
            tree[kind].remove(item)
            row = {**row, "op": "smart"}
        _change(tree, row, tracks)


def review(hub, payload):
    from libsync import commands

    state = hub.state()
    revision = payload["revision"]
    if type(revision) is not int or revision != state["revision"]:
        raise Problem(409, "Library changed. Reload and review your playlist again.")
    command = payload["playlist"]
    before = layout(hub, state)
    after = deepcopy(before)
    if command["op"] == "refresh":
        _refresh(after, command, state["tracks"], hub)
    else:
        _change(after, command, state["tracks"])
    check_layout(after)
    changes = list(diff(before, after, state))
    if not changes:
        raise ValueError("Nothing changed")
    _apply_filing(state, before, after, command)
    state["layout"] = after
    library_index(state, {})
    token = hashlib.sha256(
        json.dumps([hub.id, revision, command, changes], sort_keys=True).encode()
    ).hexdigest()
    if "confirm" not in payload:
        return dict(revision=revision, changes=changes, token=token)
    if payload["confirm"] != token:
        raise Problem(409, "Playlist preview expired. Review again.")
    return {"revision": commands.record(hub, state, "playlist")["revision"]}
