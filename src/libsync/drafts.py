"""Shared validation for human edits, suggestions and final admission."""

import json
import re
import unicodedata
from typing import NotRequired, TypedDict

from libsync import intake_audio as audio
from libsync.exchange import playlist_key

MAX_BATCH = 100
CLEANUP = {".wav", ".wave", ".flac"}


class Draft(TypedDict):
    name: str
    fields: dict[str, str]
    playlists: NotRequired[list[list[str]]]
    spotify: NotRequired[str]
    art: NotRequired[str]
    deleteSource: NotRequired[bool]
    allowDuplicate: NotRequired[bool]


def filename(value: object) -> str:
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


def encode(data: object) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def validate_draft(d: object) -> None:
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
        filename(d["name"])


def approved_fields(d: Draft) -> dict[str, str]:
    fields = {k: v.strip() for k, v in d["fields"].items()}
    if not all(fields.get(k) for k in ("artist", "title")):
        raise ValueError("Artist and title are required")
    if fields.get("year") and not re.fullmatch(r"[12][0-9]{3}", fields["year"]):
        raise ValueError("Use a four-digit year")
    if fields.get("rating") and fields["rating"] not in list("012345"):
        raise ValueError("Use a rating from 0–5")
    if fields.get("isrc") and not re.fullmatch(
        r"[A-Za-z]{2}[A-Za-z0-9]{3}[0-9]{7}", fields["isrc"]
    ):
        raise ValueError("Check the ISRC")
    return fields
