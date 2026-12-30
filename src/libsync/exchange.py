"""Track-level Rekordbox interchange. No access to the native database or USB media."""

import hashlib
import json
import os
import re
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from mutagen.mp3 import MP3, HeaderNotFoundError

from libsync import smart

INBOX = ["import", "new batch"]
XML_FIELDS = {
    "title": "Name",
    "artist": "Artist",
    "album": "Album",
    "genre": "Genre",
    "year": "Year",
    "label": "Label",
    "mix": "Mix",
    "remixer": "Remixer",
    "comments": "Comments",
    "composer": "Composer",
    "trackNumber": "TrackNumber",
}
MAX_XML = 64 * 1024**2


def normalized(value):
    return unicodedata.normalize("NFC", value).casefold()


def playlist_key(parts: object) -> tuple[str, ...]:
    if (
        not isinstance(parts, list)
        or not 1 <= len(parts) <= 32
        or any(
            not isinstance(x, str) or not x.strip() or len(x) > 255 or any(ord(c) < 32 for c in x)
            for x in parts
        )
    ):
        raise ValueError("Invalid playlist path")
    return tuple(normalized(x) for x in parts)


def check_layout(layout):
    """A full tree snapshot. The original revision-one index stays immutable."""
    if (
        not isinstance(layout, dict)
        or set(layout) != {"playlists", "folders", "smart"}
        or not all(isinstance(v, list) for v in layout.values())
    ):
        raise ValueError("Invalid playlist snapshot")
    paths = set()
    for parts in layout["folders"]:
        paths.add(playlist_key(parts))
    for entry in layout["playlists"]:
        if (
            not isinstance(entry, dict)
            or set(entry) - {"source"} != {"parts", "ids", "path"}
            or not isinstance(entry["parts"], list)
            or not all(isinstance(p, str) for p in entry["parts"])
            or not isinstance(entry["ids"], list)
            or not all(isinstance(uid, str) for uid in entry["ids"])
            or entry["path"] != " / ".join(entry["parts"])
        ):
            raise ValueError("Invalid playlist")
        if "source" in entry:
            playlist_key(entry["source"])
        paths.add(playlist_key(entry["parts"]))
    for entry in layout["smart"]:
        if not isinstance(entry, dict) or set(entry) != {"parts", "rule"}:
            raise ValueError("Invalid smart playlist")
        key = playlist_key(entry["parts"])
        if key in paths:
            raise ValueError("A playlist or folder already uses this name")
        paths.add(key)
        smart.check(entry["rule"])


class FilingPaths:
    """Check new destinations against the whole tree, including this batch."""

    def __init__(self, index, smart_lists):
        self.folders = {playlist_key(p) for p in index.get("folders", [])}
        self.regular = {
            playlist_key(p.get("parts") or [p["path"]]) for p in index.get("playlists", [])
        }
        self.smart = {playlist_key(p["parts"]) for p in smart_lists}

    def include(self, parts):
        key = playlist_key(parts)
        if key in self.regular:
            return
        parents = {key[:n] for n in range(1, len(key))}
        if (
            key in self.smart
            or key in self.folders
            or any(parent in self.regular or parent in self.smart for parent in parents)
        ):
            raise ValueError("Choose a regular playlist. Check " + " / ".join(parts))
        self.folders.update(parents)
        self.regular.add(key)


def library_index(state, imported):
    """Project versioned membership on top of the immutable revision-one index."""
    tracks = state["tracks"]
    if layout := state.get("layout"):
        imported = {**imported, "playlists": layout["playlists"], "folders": layout["folders"]}
    elif not any("filing" in t["tags"] for t in tracks.values()):
        # The original index also contains tracks removed by a later sync.
        # Filter every occurrence without mutating the recovery copy.
        if not imported.get("playlists"):
            return imported
        return {
            **imported,
            "playlists": [
                {**entry, "ids": [uid for uid in entry["ids"] if uid in tracks]}
                for entry in imported["playlists"]
            ],
        }
    playlists = []
    folders = list(imported.get("folders", []))
    lookup = {}
    for entry in imported.get("playlists", []):
        parts = entry.get("parts") or [entry["path"]]
        row = {**entry, "parts": parts, "ids": [uid for uid in entry["ids"] if uid in tracks]}
        playlists.append(row)
        lookup.setdefault(playlist_key(parts), []).append(row)
    changes = sorted(
        (
            (t["tags"].get("admitted", ""), uid, t["tags"]["filing"])
            for uid, t in tracks.items()
            if "filing" in t["tags"]
        )
    )
    paths = FilingPaths(imported, layout["smart"] if layout else [])
    for _, uid, raw in changes:
        desired = json.loads(raw)
        if not isinstance(desired, list) or len(desired) > 1000:
            raise ValueError("Invalid track filing")
        keys = {playlist_key(parts) for parts in desired}
        for entry in playlists:
            if uid in entry["ids"] and playlist_key(entry["parts"]) not in keys:
                entry["ids"] = [k for k in entry["ids"] if k != uid]
        for parts in desired:
            key = playlist_key(parts)
            if key not in lookup:
                paths.include(parts)
                for n in range(1, len(parts)):
                    if parts[:n] not in folders:
                        folders.append(parts[:n])
                row = {"path": " / ".join(parts), "parts": parts, "ids": []}
                playlists.append(row)
                lookup[key] = [row]
            if len(lookup[key]) != 1:
                raise ValueError("Ambiguous playlist path")
            entry = lookup[key][0]
            if uid not in entry["ids"]:
                entry["ids"].append(uid)
    return {**imported, "folders": folders, "playlists": playlists}


def _local(location):
    url = urlsplit(location)
    if url.scheme != "file" or url.netloc not in ("", "localhost") or not url.path.startswith("/"):
        return None
    return unquote(url.path, errors="strict")


def parse_export(raw):
    """Return a validated observation. Unknown streams are never local deletion evidence."""
    if len(raw) > MAX_XML or b"\0" in raw or re.search(rb"<!\s*(?:DOCTYPE|ENTITY)", raw, re.I):
        raise ValueError("Unsafe or oversized XML")
    try:
        root = ET.fromstring(raw.decode("utf-8-sig"))
    except (ET.ParseError, UnicodeError) as exc:
        raise ValueError("Expected a UTF-8 Rekordbox collection export") from exc
    collection = root.find("COLLECTION")
    tree = root.find("PLAYLISTS/NODE")
    if (
        root.tag != "DJ_PLAYLISTS"
        or collection is None
        or tree is None
        or len(collection) != int(collection.get("Entries", "-1"))
    ):
        raise ValueError("Incomplete XML collection")
    entries = {}
    by_location = {}
    by_path = {}
    for element in collection:
        tid = element.get("TrackID")
        location = element.get("Location", "")
        if element.tag != "TRACK" or not tid or tid in entries or not location:
            raise ValueError("Invalid or duplicate track ID")
        path = _local(location)
        if path:
            by_path.setdefault(normalized(path), []).append(tid)
        by_location.setdefault(location, []).append(tid)
        entries[tid] = dict(
            path=path,
            attrs=dict(element.attrib),
            cues=[dict(x.attrib) for x in element.findall("POSITION_MARK")],
            tempo=[dict(x.attrib) for x in element.findall("TEMPO")],
        )
    playlists = {}

    def visit(node, parts):
        if len(parts) > 32 or node.tag != "NODE":
            raise ValueError("Invalid folder")
        if node.get("Type") == "0":
            if int(node.get("Count", "-1")) != len(node):
                raise ValueError("Incomplete XML folder")
            for child in node:
                visit(child, [*parts, child.get("Name", "")])
            return
        key = playlist_key(parts)
        if (
            key in playlists
            or node.get("Type") != "1"
            or int(node.get("Entries", "-1")) != len(node)
        ):
            raise ValueError("Duplicate or incomplete XML playlist")
        ids = []
        for member in node:
            ref = member.get("Key")
            if node.get("KeyType") == "1":
                matches = by_location.get(ref, [])
                if len(matches) != 1:
                    raise ValueError("Missing or ambiguous playlist location")
                ref = matches[0]
            elif node.get("KeyType", "0") != "0":
                raise ValueError("Unknown playlist key type")
            if member.tag != "TRACK" or ref not in entries:
                raise ValueError("Playlist references unknown track")
            ids.append(ref)
        playlists[key] = {"parts": parts, "ids": ids}

    visit(tree, [])
    return {
        "product": root.find("PRODUCT").get("Name", "") if root.find("PRODUCT") is not None else "",
        "tracks": entries,
        "paths": by_path,
        "lists": playlists,
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def observation_diff(before, after):
    """Compare successive exports on one device, including full marker attributes and ordering."""
    old, new = before["tracks"], after["tracks"]
    changed = []
    for tid in sorted(old.keys() & new.keys()):
        left, right = old[tid], new[tid]
        fields = sorted(
            k
            for k in left["attrs"].keys() | right["attrs"].keys()
            if left["attrs"].get(k) != right["attrs"].get(k)
        )
        fields.extend(k for k in ("tempo", "cues") if left[k] != right[k])
        if fields:
            changed.append({"id": tid, "fields": fields})
    a, b = before["lists"], after["lists"]
    return dict(
        added=sorted(new.keys() - old.keys()),
        missing=sorted(old.keys() - new.keys()),
        changed=changed,
        playlists=[
            (a.get(k) or b[k])["parts"] for k in sorted(a.keys() | b.keys()) if a.get(k) != b.get(k)
        ],
    )


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _items(state, music, ids, *, checking=False):
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("Choose a nonempty selection of distinct tracks")
    for uid in ids:
        item = state["tracks"].get(uid)
        if not item or item["tags"].get("review") in {"pending", "dismissed"}:
            raise ValueError("Choose approved tracks")
        path = music / item["name"]
        if (
            path.parent != music
            or not path.is_absolute()
            or path.suffix.lower() != ".mp3"
            or path.is_symlink()
            or not path.is_file()
            or digest(path) != item["sha256"]
        ):
            if checking:
                yield uid, item, None
                continue
            raise ValueError(f"Missing or changed audio. Sync {path.name} before exporting.")
        yield uid, item, path


def local_playlist(catalog, music, parts):
    """Download a static playlist. Only a local helper can resolve and check these paths."""
    key = playlist_key(parts)
    matches = [
        p
        for p in catalog["playlists"] + catalog.get("smart", [])
        if playlist_key(p["parts"]) == key
    ]
    if len(matches) != 1 or not matches[0]["ids"]:
        raise ValueError("Choose one nonempty, unambiguous playlist")
    ids = matches[0]["ids"]
    checked = {uid: str(path) for uid, _, path in _items(catalog, music, list(dict.fromkeys(ids)))}
    if any("\n" in p or "\r" in p for p in checked.values()):
        raise ValueError("Unsupported line break in local path")
    return {"paths": [checked[uid] for uid in ids]}


def _location(path):
    return "file://localhost" + quote(str(path), safe="/")


def inspect(state, music, ids, raw):
    return inspect_export(state, music, ids, parse_export(raw))


def inspect_export(state, music, ids, export):
    """Report a broken file in place so the other tracks can still be checked."""
    rows = {}
    for uid, _track, path in _items(state, music, ids, checking=True):
        if path is None:
            rows[uid] = {"state": "missing or changed MP3 · check Sync"}
            continue
        matches = export["paths"].get(normalized(str(path)), [])
        if len(matches) != 1:
            rows[uid] = {"state": "missing" if not matches else "ambiguous"}
            continue
        tid = matches[0]
        item = export["tracks"][tid]
        memberships = [p["parts"] for p in export["lists"].values() if tid in p["ids"]]
        cues = item["cues"]
        rows[uid] = dict(
            state="present",
            id=tid,
            playlists=memberships,
            fields={k: item["attrs"].get(v, "") for k, v in XML_FIELDS.items()},
            tempo=len(item["tempo"]),
            marks=len(cues),
            loops=sum(c.get("Type") == "4" for c in cues),
            late=sorted({chr(65 + i) for c in cues if 3 <= (i := int(c.get("Num", "-1"))) < 8}),
            preparation=hashlib.sha256(
                json.dumps([cues, item["tempo"]], sort_keys=True).encode()
            ).hexdigest(),
        )
    return dict(xml=export["sha256"], tracks=rows)


def _audio_fields(path):
    """Match the audio properties Rekordbox expects when reading a prepared grid."""
    try:
        info = MP3(path).info
    except HeaderNotFoundError:
        return {}
    return dict(
        Kind="MP3 File",
        Size=str(path.stat().st_size),
        TotalTime=str(round(info.length)),
        BitRate=str(round(info.bitrate / 1000)),
        SampleRate=str(info.sample_rate),
    )


def package(state, music, ids, directory, *, baseline=None, imported=None, handoff=None):
    """Generate additive playlists. Never write a working library, database or media file."""
    existing = parse_export(baseline) if baseline is not None else None
    index = library_index(state, imported or {})
    selection = {uid: (t, p) for uid, t, p in _items(state, music, ids)}
    previous = {}
    for uid, (_, path) in selection.items():
        found = existing["paths"].get(normalized(str(path)), []) if existing else []
        if len(found) > 1:
            raise ValueError("Ambiguous native location")
        if found:
            previous[uid] = found[0]
    paths = {}
    removals = []
    for p in index["playlists"]:
        key = playlist_key(p["parts"])
        known = existing["lists"].get(key, {}).get("ids", []) if existing else []
        additions = [k for k in p["ids"] if k in selection and previous.get(k) not in known]
        if additions:
            paths[key] = (p["parts"], additions)
    if existing:
        for uid, tid in previous.items():
            if "filing" not in selection[uid][0]["tags"]:
                continue
            for key, entry in existing["lists"].items():
                if tid in entry["ids"] and not any(
                    playlist_key(p["parts"]) == key and uid in p["ids"] for p in index["playlists"]
                ):
                    removals.append({"track": uid, "playlist": entry["parts"]})
    missing = {uid for uid in selection if uid not in previous}
    included = missing | {k for _, members in paths.values() for k in members}
    document = ET.Element("DJ_PLAYLISTS", Version="1.0.0")
    ET.SubElement(document, "PRODUCT", Name="libsync", Version="1", Company="libsync")
    collection = ET.SubElement(document, "COLLECTION", Entries=str(len(included)))
    tree = ET.SubElement(
        ET.SubElement(document, "PLAYLISTS"), "NODE", Name="ROOT", Type="0", Count="0"
    )
    references = {}
    for uid, (track, path) in selection.items():
        if uid not in included:
            continue
        # IDs in an XML interchange file are local to that file.
        ref = references[uid] = str(len(references) + 1)
        attrs = {v: track["tags"][k] for k, v in XML_FIELDS.items() if track["tags"].get(k)}
        xml_track = ET.SubElement(
            collection,
            "TRACK",
            TrackID=ref,
            Location=_location(path),
            **_audio_fields(path),
            **attrs,
        )
        if handoff and uid in handoff and uid not in previous:
            prepared = handoff[uid]
            if prepared["sha256"] != track["sha256"]:
                raise ValueError("Different handoff audio")
            if prepared["tempo"] and prepared["tempo"][0].get("Bpm"):
                xml_track.set("AverageBpm", prepared["tempo"][0]["Bpm"])
            for item in prepared["tempo"]:
                ET.SubElement(xml_track, "TEMPO", item)
            for item in prepared["cues"]:
                ET.SubElement(xml_track, "POSITION_MARK", item)
    files = {}
    groups = {(): tree}
    lists = []
    for key, (parts, members) in paths.items():
        for depth in range(1, len(key)):
            if key[:depth] not in groups:
                parent = groups[key[: depth - 1]]
                groups[key[:depth]] = ET.SubElement(
                    parent, "NODE", Type="0", Name=parts[depth - 1], Count="0"
                )
        node = ET.SubElement(
            groups[key[:-1]],
            "NODE",
            Name=parts[-1],
            Type="1",
            KeyType="0",
            Entries=str(len(members)),
        )
        for uid in members:
            ET.SubElement(node, "TRACK", Key=references[uid])
        filename = f"batch-{len(lists) + 1:02}.m3u8"
        files[filename] = (
            "#EXTM3U\n" + "".join(str(selection[k][1]) + "\n" for k in members)
        ).encode()
        lists.append({"parts": parts, "ids": members, "file": filename})
    for node in groups.values():
        node.set("Count", str(len(node)))
    if included:
        files["libsync.xml"] = ET.tostring(document, encoding="utf-8", xml_declaration=True)
        parse_export(files["libsync.xml"])
    manifest = dict(
        hub=state["hub"],
        revision=state["revision"],
        baseline=existing and existing["sha256"],
        tracks={u: {"name": t["name"], "sha256": t["sha256"]} for u, (t, _) in selection.items()},
        new=sorted(missing),
        playlists=lists,
        handoff=sorted(set(handoff or {}) & missing),
        manual_removal_review=removals,
    )
    files["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2).encode()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.is_symlink():
        raise ValueError("Unsafe export folder")
    out = Path(tempfile.mkdtemp(prefix=f"review-{state['revision']}-", dir=directory))
    for name, data in files.items():
        with (out / name).open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    return {**manifest, "directory": str(out)}
