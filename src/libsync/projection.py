"""Shared public projection of the catalog and its immutable playlist index."""

import json
import re

from libsync import smart
from libsync.exchange import library_index

# Keep source paths, mapping notes and analysis data out of the browser response.
ATTRIBUTES = {
    "TotalTime": "duration",
    "DateAdded": "added",
    "Year": "year",
    "PlayCount": "plays",
    "BitRate": "bitrate",
    "TrackNumber": "trackNumber",
    "Composer": "composer",
    "Colour": "color",
    "Color": "color",
    "Album": "album",
    "Label": "label",
    "Mix": "mix",
    "Remixer": "remixer",
    "SampleRate": "sampleRate",
    "Kind": "kind",
}
FIELDS = {
    *ATTRIBUTES.values(),
    "albumArtist",
    "disc",
    "isrc",
    "artist",
    "title",
    "genre",
    "comments",
    "labels",
    "rating",
    "review",
    "key",
    "bpm",
    "rekordbox_id",
    "spotify",
    "admitted",
    "receipt",
    "prep",
    "batch",
}


def labels(tags):
    """Expose imported My Tag comments without rewriting the original XML fields."""
    if "labels" in tags:
        return tags["labels"]
    match = re.fullmatch(r"\s*/\*([^*]*)\*/\s*", tags.get("comments", ""))
    if not match:
        return ""
    return ", ".join(x.strip() for x in match[1].split("/") if x.strip())


def display_tracks(state):
    tracks = {}
    for uid, item in state["tracks"].items():
        tags = {k: v for k, v in item["tags"].items() if k in FIELDS}
        if source := item["tags"].get("attributes"):
            try:
                attrs = json.loads(source)
            except (ValueError, RecursionError):
                attrs = None
            if isinstance(attrs, dict):
                for key, field in ATTRIBUTES.items():
                    if isinstance(attrs.get(key), str) and attrs[key]:
                        tags.setdefault(field, attrs[key])
        tags["labels"] = labels(tags)
        tracks[uid] = {**item, "tags": tags}
    return tracks


def display_catalog(state, sidecar):
    """One presentation format for both the authenticated API and local backups."""
    sidecar = library_index(state, sidecar)
    tracks = display_tracks(state)
    result = {
        "revision": state["revision"],
        "tracks": tracks,
        "folders": sidecar.get("folders", []),
        "playlists": [
            {
                "path": entry["path"],
                "ids": entry["ids"],
                "parts": entry.get("parts") or entry["path"].split(" / "),
            }
            for entry in sidecar.get("playlists", [])
        ],
    }
    if smart.extended_rules():
        result["extendedRules"] = True
    if definitions := state.get("layout", {}).get("smart"):
        result["smart"] = [
            {**s, "path": " / ".join(s["parts"]), "ids": smart.members(s["rule"], tracks)}
            for s in definitions
        ]
    return result
