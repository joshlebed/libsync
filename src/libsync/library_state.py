"""Derive differences from observations without changing any source of truth."""

import json
import re
import unicodedata
from collections import defaultdict
from datetime import date

from libsync import observation_store
from libsync.exchange import XML_FIELDS, playlist_key
from libsync.prep import Prep, fingerprint, receipt_current
from libsync.projection import display_catalog

FIELDS = (*XML_FIELDS, "albumArtist", "disc", "isrc", "rating")


def _prep(tags, published):
    if published:
        return published["preparation"]
    if "cues" in tags and "tempo" in tags:
        return fingerprint(json.loads(tags["cues"]), json.loads(tags["tempo"]))
    return None


def _comparable(key, raw):
    """Compare shared meaning, retaining source spellings for inspection."""
    value = unicodedata.normalize("NFC", " ".join(raw.split()))
    if key == "year":
        if re.fullmatch(r"[0-9]{4}[-/][0-9]{2}([-/][0-9]{2})?", value):
            date_text = value.replace("/", "-")
            if len(date_text) == 7:
                date_text += "-01"
        elif re.fullmatch(r"[0-9]{8}", value):
            date_text = value
        else:
            date_text = ""
        if date_text:
            try:
                value = str(date.fromisoformat(date_text).year)
            except ValueError:
                pass  # Preserve malformed dates for review.
    if key == "trackNumber" and re.fullmatch(r"[0-9]+(\s*/\s*[0-9]+)?", value):
        value = value.split("/")[0].strip().lstrip("0") or "0"
    if key in ("year", "trackNumber", "rating") and value == "0":
        return ""
    return value


def _values(fields):
    for key in FIELDS:
        value = _comparable(key, fields.get(key, ""))
        if value:
            yield key, value


def _positions(entries):
    grouped = defaultdict(list)
    for path, n in entries:
        grouped[playlist_key(path)].append(n)
    return grouped


def _device(record, revision, names):
    xml = record["xml"]
    return dict(
        device=record["device"],
        checkpoint=record["checkpoint"],
        lastSync=record["lastSync"],
        at=record["at"],
        revision=record["revision"],
        stale=record["revision"] != revision,
        files=len(record["files"]),
        extra=sorted(record["files"].keys() - names),
        changes=record["changes"],
        xml={k: xml[k] for k in ("sha256", "at", "total", "unmatched", "revision")}
        if xml
        else None,
    )


def _copy(uid, item, managed, report, receipt, revision):
    """The UUID and path must agree at the observation's own revision."""
    issues = set()
    name = item["name"]
    file = report["files"].get(name) if report["names"].get(uid) == name else None
    xml = report["xml"]
    if xml and xml["names"].get(uid) != name:
        xml = None
    native = xml["tracks"].get(name) if xml else None
    flags = []
    if not managed:
        status = "excluded"
    elif not file:
        status = "missing" if report["revision"] == revision else "unknown"
    elif file["sha256"] != item["sha256"]:
        status = "changed"
    else:
        status = "matches"
    if status in ("missing", "changed"):
        issues.add("files")
    if report["revision"] != revision:
        flags.append("File scan predates this catalog revision")
    if xml and xml["revision"] != revision:
        flags.append("XML inspection predates this catalog revision")
    native_status = "unknown"
    if xml:
        if name in xml["tracks"]:
            native_status = "present" if native else "ambiguous"
        elif xml["revision"] == revision:
            native_status = "absent"
        if native_status in ("ambiguous", "absent") and managed:
            issues.add("native")
    if file and file["tags"] is None:
        issues.add("unreadable")
        flags.append("Unreadable tags")
    if native and receipt and native["id"] != receipt["id"]:
        issues.add("native")
        flags.append("Native ID changed")
    return dict(
        file=status,
        bytes=file and file["sha256"],
        tags=file and file["tags"],
        native=native,
        registration=native_status,
        flags=flags,
        receipt=dict(
            at=receipt["at"], id=receipt["id"], current=receipt_current(receipt, item, revision)
        )
        if receipt
        else None,
    ), issues


def _between_devices(copies):
    """Compare like sources only. Native IDs have no meaning across libraries."""
    differences = []
    hashes = {c["bytes"] for c in copies if c["file"] not in ("unknown", "excluded")}
    if len(hashes) > 1:
        differences.append("MP3 availability or bytes")
    if len({c["registration"] for c in copies if c["registration"] != "unknown"}) > 1:
        differences.append("XML registration")
    native = [c["native"] for c in copies if c["native"]]
    if len(native) > 1:
        if any(_positions(n["lists"]) != _positions(native[0]["lists"]) for n in native[1:]):
            differences.append("playlist positions or membership")
        if any(
            dict(_values(n["fields"])) != dict(_values(native[0]["fields"])) for n in native[1:]
        ):
            differences.append("XML metadata")
        if len({n["prep"] for n in native}) > 1:
            differences.append("cues or grid")
    return differences


def _track(uid, item, tags, lists, reports, ledger, revision):
    managed = item["name"].lower().endswith(".mp3") and tags.get("review") in (None, "approved")
    published = ledger["published"].get(uid)
    expected = _prep(item["tags"], published)
    positions = _positions(lists)
    fields = {k: tags[k] for k in FIELDS if k in tags}
    values = defaultdict(set)
    for key, value in _values(fields):
        values[key].add(value)
    copies = []
    issues = set()
    observed = set()
    for report in reports:
        receipt = ledger["devices"].get(report["device"], {}).get(uid)
        copy, findings = _copy(uid, item, managed, report, receipt, revision)
        copies.append(copy)
        issues.update(findings)
        flags = copy["flags"]
        if copy["tags"]:
            for key, value in _values(copy["tags"]["fields"]):
                values[key].add(value)
            values["art"].add(copy["tags"]["art"])
        native = copy["native"]
        if native:
            for key, value in _values(native["fields"]):
                values[key].add(value)
            actual = _positions(native["lists"])
            if positions.keys() != actual.keys():
                flags.append("Playlist membership differs")
                issues.add("playlists")
            if any(positions[k] != actual[k] for k in positions.keys() & actual.keys()):
                flags.append("Playlist positions differ")
                issues.add("playlists")
            observed.add(native["prep"])
            if expected and expected != native["prep"]:
                issues.add("prep")
                flags.append(
                    "Marks or grid differ from "
                    + ("published prep" if published else "original import")
                )
    if len(observed) > 1:
        issues.add("prep")
    across = _between_devices(copies)
    if across:
        issues.add("devices")
    diff = sorted(key for key, choices in values.items() if len(choices) > 1)
    if "art" in diff:
        issues.add("art")
    if set(diff) - {"art"}:
        issues.add("metadata")
    if not published:
        issues.add("unverified")
    elif not receipt_current(published, item, revision):
        issues.add("outdated")
    return dict(
        uid=uid,
        name=item["name"],
        sha256=item["sha256"],
        fields=fields,
        labels=tags["labels"],
        source="Staging"
        if tags.get("receipt")
        else "Original import"
        if tags.get("rekordbox_id")
        else "Other",
        review=tags.get("review"),
        managed=managed,
        lists=lists,
        issues=sorted(issues),
        differences=diff,
        across=across,
        copies=copies,
        signed=bool(
            published
            and published.get("signoff")
            and published["device"] == ledger["active"]
            and receipt_current(published, item, revision)
        ),
        published=dict(device=published["device"], at=published["at"]) if published else None,
    )


def dashboard(hub):
    # Use the same projection as the Library, including the immutable imported tree.
    with hub.snapshot() as db:
        state = hub._state(db)
        ledger = Prep(hub)._latest(db)
        reports = observation_store.load(hub)
        rows = hub.sql(
            db, "SELECT uid,field,payload FROM libsync_baselines WHERE hub=?", hub.id
        ).fetchall()
    from libsync.reconcile import summarize

    return summarize(project(hub, state, ledger, reports), rows)


def project(hub, state, ledger, reports, ids=None):
    index = hub.root / "catalog.json"
    catalog = display_catalog(state, json.loads(index.read_bytes()) if index.exists() else {})
    revision = state["revision"]
    if any(r["revision"] > revision for r in reports):
        raise ValueError("Catalog changed while loading observations")
    memberships = defaultdict(list)
    for entry in catalog["playlists"]:
        for pos, uid in enumerate(entry["ids"], 1):
            memberships[uid].append([entry["parts"], pos])
    tracks = [
        _track(
            uid, item, catalog["tracks"][uid]["tags"], memberships[uid], reports, ledger, revision
        )
        for uid, item in state["tracks"].items()
        if ids is None or uid in ids
    ]
    names = {track["name"] for track in tracks}
    return dict(
        revision=revision,
        active=ledger["active"],
        offered=ledger["offered"],
        devices=[_device(r, revision, names) for r in reports],
        tracks=tracks,
    )
