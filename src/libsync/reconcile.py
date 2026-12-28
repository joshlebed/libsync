"""Compare observed sources against their own confirmed history. No IO or implicit winners."""

import json

from libsync.exchange import XML_FIELDS
from libsync.intake_audio import FRAMES
from libsync.library_state import FIELDS, _comparable
from libsync.prep import track_digest

TEXT = (*FIELDS, "labels")
EVIDENCE = ("art", "membership", "positions", "prep")
KEYS = (*TEXT, *EVIDENCE)


def _playlist(lists, field):
    # Keep duplicates, path component boundaries and order within each playlist.
    entries = lists if field == "positions" else [p for p, _ in lists]
    return json.dumps(sorted(entries), ensure_ascii=False)


def _reading(status, value=None, identity=None):
    return {"status": status, "value": value, "identity": identity}


def _field(fields, key, identity=None):
    if key not in fields:
        return _reading("absent", identity=identity)
    raw = fields[key]
    if not raw:
        return _reading("cleared", "", identity)
    if not _comparable(key, raw):
        return _reading("placeholder", raw, identity)
    return _reading("value", raw, identity)


def readings(track, devices, field, revision):
    """Source identity includes the Mac, channel and, for XML, the native ID."""
    result = {}
    playlist = field in ("membership", "positions")
    if playlist:
        result["catalog"] = _reading("value", _playlist(track["lists"], field))
    elif field in TEXT:
        result["catalog"] = _field({**track["fields"], "labels": track["labels"]}, field)
    for device, copy in zip(devices, track["copies"], strict=True):
        name = device["device"]
        if field in FRAMES or field == "art":
            tags = copy["tags"]
            if device["stale"]:
                row = _reading("stale")
            elif not tags:
                row = _reading("unreadable" if copy["bytes"] else "missing")
            elif field == "art":
                row = _reading("value", tags["art"]) if tags["art"] else _reading("absent")
            else:
                row = _field(tags["fields"], field)
            result["ID3 · " + name] = row
        if field not in XML_FIELDS and field not in ("rating", "prep") and not playlist:
            continue
        native, xml = copy["native"], device["xml"]
        if not xml:
            row = _reading("unknown")
        elif xml["revision"] != revision:
            row = _reading("stale")
        elif not native:
            row = _reading("missing" if copy["registration"] == "absent" else copy["registration"])
        elif playlist:
            row = _reading("value", _playlist(native["lists"], field), native["id"])
        elif field == "prep":
            row = _reading("value", native["prep"], native["id"])
        else:
            row = _field(native["fields"], field, native["id"])
        result["XML · " + name] = row
    return result


def comparable(field, row):
    return row["status"], _comparable(field, row["value"] or "")


def classify(field, previous, current):
    """Unknown evidence never means a deletion. New devices need an explicit first decision."""
    usable = {"value", "cleared", "absent", "placeholder"}
    before = previous or {}
    changed = []
    incomplete = set(before) - set(current)
    new = []
    for source, observed in current.items():
        if observed["status"] not in usable:
            if observed["status"] != "unknown" or source in before:
                incomplete.add(source)
            continue
        if source not in before:
            new.append(source)
        elif before[source]["identity"] != observed["identity"]:
            incomplete.add(source)
        elif comparable(field, before[source]) != comparable(field, observed):
            changed.append(source)
    proposal = None
    if incomplete:
        result = "incomplete"
    elif not new and not before:
        result = "unknown"
    elif new:
        result = "initial"
    elif not changed:
        result = "unchanged"
    elif any(current[s]["status"] in {"absent", "placeholder"} for s in changed):
        result = "possible removal"
    elif len({comparable(field, current[s]) for s in changed}) > 1:
        result = "conflict"
    else:
        result = "one-sided" if len(changed) == 1 else "agreement"
        proposal = current[changed[0]]["value"]
    return dict(kind=result, changed=changed, missing=sorted(incomplete), proposal=proposal)


def review(track, devices, revision, history):
    if not track["managed"]:
        raise ValueError("Use Staging for tracks outside file sync")
    fields = {}
    for key in KEYS:
        sources = readings(track, devices, key, revision)
        base = history.get(key, {})
        fields[key] = dict(
            sources=sources, base=base, **classify(key, base.get("sources"), sources)
        )
    bindings = {
        d["device"]: dict(
            scan=d["at"],
            file=c["bytes"],
            xml={k: d["xml"][k] for k in ("at", "revision", "sha256")} if d["xml"] else None,
            checkpoint=d["checkpoint"],
        )
        for d, c in zip(devices, track["copies"], strict=True)
    }
    stamp = track_digest([revision, track["uid"], track["name"], track["sha256"], bindings, fields])
    return dict(
        uid=track["uid"],
        name=track["name"],
        fields=fields,
        stamp=stamp,
        devices=bindings,
        revision=revision,
        sha256=track["sha256"],
    )


def validate_choice(field, mode, value):
    if field not in KEYS or mode not in ("keep", "catalog", "mp3", "native", "all"):
        raise ValueError("Unknown reconciliation target")
    if mode == "keep":
        if value is not None:
            raise ValueError("Keeping both sources has no replacement value")
        return
    if (
        field not in TEXT
        or (mode in ("mp3", "all") and field not in FRAMES)
        or (mode in ("native", "all") and field not in XML_FIELDS)
    ):
        raise ValueError("Unsupported field for that target")
    if (
        not isinstance(value, str)
        or len(value) > 512
        or value.strip() != value
        or any(ord(c) < 32 for c in value)
    ):
        raise ValueError("Use a single line up to 512 characters")
    if not value and field in ("artist", "title"):
        raise ValueError("Artist and title are required")
    if (
        field == "year"
        and value
        and not (len(value) == 4 and value.isascii() and value.isdigit() and int(value) > 0)
    ):
        raise ValueError("Use a four-digit year")
    if field == "rating" and value not in ("0", "1", "2", "3", "4", "5"):
        raise ValueError("Choose a rating from 0 to 5")


def summarize(view, baselines):
    """Show new changes even when one side went empty and the raw diff is silent."""
    index = {t["uid"]: t for t in view["tracks"]}
    for uid, field, raw in baselines:
        track = index.get(uid)
        if not track or not track["managed"]:
            continue
        base = json.loads(raw)
        current = readings(track, view["devices"], field, view["revision"])
        status = classify(field, base["sources"], current)["kind"]
        track.setdefault("decisions", {})[field] = status
        if status != "unchanged":
            issue = "conflict" if status == "conflict" else "recheck"
            if issue not in track["issues"]:
                track["issues"].append(issue)
    return view
