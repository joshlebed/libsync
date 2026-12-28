"""Observe one Mac under its sync lock. No sync token, native receipt or remote paths."""

import hashlib
import unicodedata
from pathlib import Path

import mutagen

from libsync.client import Client
from libsync.exchange import XML_FIELDS, normalized, parse_export
from libsync.intake_audio import cover, text_fields
from libsync.prep import fingerprint


def read_tags(stream):
    try:
        audio = mutagen.File(stream, easy=False)
        if audio is None:
            return None
        art = cover(audio)
        return dict(fields=text_fields(audio), art=hashlib.sha256(art).hexdigest() if art else "")
    except (mutagen.MutagenError, ValueError, OverflowError):
        return None


def project_xml(raw, folder, names):
    """Join by local location only. IDs belong to the exporting library."""
    export = parse_export(raw)
    if export["product"].casefold() != "rekordbox":
        raise ValueError("Choose a Rekordbox collection export, not an import package.")
    tracks = {}
    matches = {}
    for name in names:
        ids = export["paths"].get(normalized(str(folder / name)), [])
        if not ids:
            continue
        if len(ids) != 1:
            tracks[name] = None
            continue
        uid = ids[0]
        entry = export["tracks"][uid]
        attrs = entry["attrs"]
        fields = {key: attrs[attr] for key, attr in XML_FIELDS.items() if attr in attrs}
        if attrs.get("Rating", "").isdigit():
            fields["rating"] = str(round(int(attrs["Rating"]) / 51))
        matches[uid] = tracks[name] = dict(
            id=uid,
            fields=fields,
            marks=len(entry["cues"]),
            segments=len(entry["tempo"]),
            prep=fingerprint(entry["cues"], entry["tempo"]),
            lists=[],
        )
    for playlist in export["lists"].values():
        for n, uid in enumerate(playlist["ids"], 1):
            if uid in matches:
                matches[uid]["lists"].append([playlist["parts"], n])
    unmatched = [
        Path(row["path"]).name
        for uid, row in export["tracks"].items()
        if row["path"] and uid not in matches and len(export["paths"][normalized(row["path"])]) == 1
    ]
    if unmatched and names and not tracks:
        raise ValueError("No XML locations match this Mac. Check the library and file paths.")
    return dict(
        sha256=export["sha256"], total=len(export["tracks"]), tracks=tracks, unmatched=unmatched
    )


def capture(client, raw=None):
    # Isolate spelling / upload caches from any existing Sync desk preview.
    reader = Client(client.root, client.token)
    details = {}

    def inspect(name, stream):
        if name.lower().endswith(".mp3"):
            details[unicodedata.normalize("NFC", name)] = read_tags(stream)

    with reader.locked():
        data, hub, local, changes = reader.review_inputs(inspect_file=inspect)
        reader._check_folder(data)
        files = {
            name: dict(sha256=sha, tags=details[unicodedata.normalize("NFC", name)])
            for name, sha in local.items()
            if name.lower().endswith(".mp3")
        }
        names = files.keys() | {t["name"] for t in hub["tracks"].values()}
        xml = project_xml(raw, reader.music, names) if raw else None
        report = dict(
            version=1,
            hub=hub["hub"],
            device=data["device"],
            revision=hub["revision"],
            checkpoint=data["state"]["revision"] if data["state"] else None,
            lastSync=data["log"][0]["at"] if data["log"] else None,
            changes=[
                dict(
                    name=i["name"],
                    kind=i["kind"],
                    decision=not i["default"],
                    direction=i["default"],
                    field=i["field"],
                )
                for i in changes
            ],
            files=files,
            xml=xml,
        )
        return reader.request("POST", "/observations", json=report).json()
