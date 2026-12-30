"""Read the existing wire format without normalizing or rewriting user data."""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, TypedDict

SYSTEM_TAGS = frozenset(
    {
        "receipt",
        "sourceName",
        "sourceOrigin",
        "audioHash",
        "admitted",
        "batch",
        "approvedSha",
        "retaggedSha",
        "prep",
        "cleanup",
        "playlists",
        "filing",
        "orderRevision",
        "review",
        "rekordbox_id",
        "mapping",
        "attributes",
        "cues",
        "tempo",
        "source_name",
        "source_sha256",
    }
)


class Track(TypedDict):
    name: str
    sha256: str
    tags: dict[str, str]


def owned(track: Track | None) -> dict[str, str]:
    if track is None:
        return {}
    return {k: v for k, v in track["tags"].items() if k in SYSTEM_TAGS}


@dataclass(frozen=True)
class Admission:
    uid: str
    source: str
    approved: str

    @classmethod
    def current(cls, uid: str, track: Track) -> "Admission":
        tags = track["tags"]
        sha = track["sha256"]
        # Only a hub-verified derivative can stand in for the original approved file.
        if "retaggedSha" in tags:
            sha = tags["approvedSha"] if tags["retaggedSha"] == sha else ""
        return cls(uid, tags["receipt"], sha)

    def matches(self, row: Mapping[str, object]) -> bool:
        return (
            bool(re.fullmatch("[0-9a-f]{64}", self.source))
            and row.get("id") == self.source
            and row.get("state") == "admitted"
            and row.get("uid") == self.uid
            and row.get("approvedSha") == self.approved
        )


@dataclass(frozen=True)
class SpotifyChoice:
    state: Literal["unset", "cleared", "negative", "uncertain", "linked"]
    value: str

    @classmethod
    def read(cls, tags: Mapping[str, str]) -> "SpotifyChoice":
        uri = tags.get("spotify", "")
        if not uri:
            return cls("cleared" if "spotify" in tags else "unset", uri)
        if uri.startswith("libsync:"):
            return cls("negative", uri)
        try:
            match = json.loads(tags.get("mapping", "{}"))
        except ValueError:
            match = None
        if (
            not isinstance(match, dict)
            or match.get("Retry auto match (input)")
            or match.get("Spotify URL (input)")
            or tags.get("review") == "pending"
        ):
            return cls("uncertain", uri)
        return cls("linked", uri)


def check_transition(
    old: Mapping[str, object] | None, new: Mapping[str, object], *, publishing: bool
) -> None:
    before = old.get("state") if old else None
    after = new.get("state")
    if publishing:
        if before == "review" and after == "admitted" and new.get("uid") and new.get("approvedSha"):
            return
    elif before == "admitted" and old:
        # Discovery can attach a transfer alias after admission.
        if {k: v for k, v in old.items() if k != "aliases"} == {
            k: v for k, v in new.items() if k != "aliases"
        }:
            return
    elif "uid" not in new and "approvedSha" not in new:
        if before is None and after == "waiting":
            return
        if old and before == after and after in ("waiting", "review", "error", "dismissed"):
            return
        if before == "waiting" and after in ("review", "error"):
            return
        if before == "error" and after == "waiting":
            return
        if before in ("review", "error") and after == "dismissed" and new.get("previous") == before:
            return
        if (
            old
            and before == "dismissed"
            and after == old.get("previous")
            and after in ("error", "review")
        ):
            return
    raise ValueError("Invalid staging transition")
