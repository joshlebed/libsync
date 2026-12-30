"""Reversible catalog commands. Only explicitly enrolled writes enter the journal.

The immutable revisions already contain the exact before/after values. Never
infer a command from the device name (clients supply it), or accept an inverse
patch from a browser. A revision outside this journal ends the undo chain.
"""

import hashlib
import json

from libsync import playlists
from libsync.hub import Problem
from libsync.projection import labels

# The writer and the inverse must both stay within the command's field boundary.
_METADATA = {"genre", "rating", "labels", "comments"}
_KINDS = {
    "edit": ("Edit tags", _METADATA),
    "tagging": ("Save tagging session", _METADATA - {"comments"}),
    "approved": ("Approve tracks", _METADATA | {"review"}),
    "dismissed": ("Dismiss tracks", _METADATA | {"review"}),
    "playlist": ("Edit playlists", {"filing", "playlists", "prep", "orderRevision"}),
    "filing": ("File arrivals", {"filing", "playlists", "prep", "labels"}),
}
_CONFLICT = "Library changed. Reload and review the command again."


def _changes(before, after, kind):
    """Validate both directions, preserving missing keys and original string values."""
    if before.keys() != after.keys():
        raise ValueError("A catalog command cannot add or remove audio")
    for uid, old in before.items():
        new = after[uid]
        if old == new:
            continue
        a, b = old["tags"], new["tags"]
        keys = {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}
        if (
            old["name"] != new["name"]
            or old["sha256"] != new["sha256"]
            or not keys
            or not keys <= _KINDS[kind][1]
        ):
            raise ValueError("Unexpected command fields")
        yield uid, keys


def _journal(hub, db, revision, kind, target):
    hub.sql(
        db,
        "INSERT INTO libsync_commands (hub,revision,kind,target) VALUES (?,?,?,?)",
        hub.id,
        revision,
        kind,
        target,
    )


def record(hub, state, kind):
    """Append a reviewed edit and its journal entry atomically. No-ops keep redo."""
    title, _ = _KINDS[kind]
    with hub.write() as db:
        current = hub._state(db)
        if current["revision"] != state["revision"] or state["hub"] != hub.id:
            raise Problem(409, _CONFLICT)
        count = sum(1 for _ in _changes(current["tracks"], state["tracks"], kind))
        if current.get("layout") != state.get("layout"):
            if kind != "playlist":
                raise ValueError("Unexpected playlist change")
        elif not count:
            return current
        result = hub.append_revision(db, {**state, "device": title})
        _journal(hub, db, result["revision"], kind, result["revision"])
        return result


def _targets(hub, db, revision):
    """Replay only small journal rows since the last import, sync or other barrier."""
    events = []
    for rev, kind, target in hub.sql(
        db,
        "SELECT revision,kind,target FROM libsync_commands WHERE hub=? AND revision<=? ORDER BY revision DESC",
        hub.id,
        revision,
    ):
        if rev != revision - len(events):
            break
        events.append((rev, kind, target))
    stacks = {"undo": [], "redo": []}
    for rev, kind, target in reversed(events):
        if kind in _KINDS and target == rev:
            stacks["undo"].append((target, kind))
            stacks["redo"].clear()
        elif kind in stacks and stacks[kind] and stacks[kind][-1][0] == target:
            other = "redo" if kind == "undo" else "undo"
            stacks[other].append(stacks[kind].pop())
        else:
            raise Problem(409, "Inconsistent command history. Check the hub.")
    return {key: stack[-1] for key, stack in stacks.items() if stack}


def history(hub):
    entries = hub.history()
    if entries:
        with hub.snapshot() as db:
            targets = _targets(hub, db, entries[0]["revision"])
        entries[0]["commands"] = {
            key: {"target": rev, "title": _KINDS[kind][0]} for key, (rev, kind) in targets.items()
        }
    return entries


def _value(tags, key):
    if key == "labels":
        return labels(tags)
    if key == "playlists":
        return json.loads(tags.get(key, "[]"))
    return tags.get(key)


def _preview(before, after, kind):
    for uid, keys in _changes(before, after, kind):
        a, b = before[uid]["tags"], after[uid]["tags"]
        # Filing and playlists are two encodings of the same destinations.
        if "filing" in keys:
            keys.discard("filing")
            keys.add("playlists")
        yield {
            "name": before[uid]["name"],
            "fields": {key: [_value(a, key), _value(b, key)] for key in sorted(keys)},
        }


def reverse(hub, payload):
    """Preview or confirm the stack head against one exact catalog revision."""
    direction = payload["direction"]
    rev = payload.get("revision")
    confirm = "confirm" in payload
    if (
        direction not in ("undo", "redo")
        or type(rev) is not int
        or set(payload) - {"direction", "revision", "confirm"}
        or (confirm and not isinstance(payload["confirm"], str))
    ):
        raise ValueError("Invalid history request")
    with hub.write() if confirm else hub.snapshot() as db:
        current = hub._state(db)
        if current["revision"] != rev:
            raise Problem(409, _CONFLICT)
        selected = _targets(hub, db, rev).get(direction)
        if not selected:
            raise Problem(409, "No saved change to " + direction)
        target, kind = selected
        source = target if direction == "undo" else target - 1
        dest = target - 1 if direction == "undo" else target
        original = hub._state(db, source)
        if current != {**original, "revision": rev}:
            raise Problem(409, _CONFLICT)
        after = hub._state(db, dest)
        changes = list(_preview(current["tracks"], after["tracks"], kind))
        if kind == "playlist":
            changes = list(
                playlists.diff(
                    playlists.layout(hub, current), playlists.layout(hub, after), current
                )
            )
        elif after.get("layout") != current.get("layout"):
            raise Problem(409, _CONFLICT)
        title = _KINDS[kind][0]
        preview = dict(
            direction=direction, revision=rev, target=target, title=title, changes=changes
        )
        token = hashlib.sha256(json.dumps([hub.id, preview], sort_keys=True).encode()).hexdigest()
        if not confirm:
            return {**preview, "token": token}
        if payload["confirm"] != token or not changes:
            raise Problem(409, _CONFLICT)
        device = f"{direction.title()} revision {target} · {title}"
        result = hub.append_revision(db, {**after, "revision": rev, "device": device})
        _journal(hub, db, result["revision"], direction, target)
        return {"revision": result["revision"]}
