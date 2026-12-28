"""Local suggestions and selection rules. No network calls, writes or provider state."""

import hashlib
import re
import time
import unicodedata
from collections import Counter
from pathlib import Path

from libsync import intake_audio
from libsync.drafts import encode, validate_draft
from libsync.exchange import INBOX, playlist_key

TAG_FOLDERS = {"genre", "tags", "energy", "emotion"}
VERSION = re.compile(
    r"\b(?:remix|edit|extended|radio|instrumental|dub|live|remaster(?:ed)?|mix|version|bootleg|vip|rework|acapella)\b",
    re.I,
)


def norm(value):
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold()))


def split_labels(labels):
    return [v.strip() for v in labels.split(",") if v.strip()]


def label_rules(catalog):
    """Use the user's own vocabulary, including aliases shared by a whole local playlist."""
    rules = {}
    for group in catalog["playlists"]:
        path = group["parts"]
        if len(path) < 2 or path[0].casefold() not in TAG_FOLDERS:
            continue
        leaf = path[-1].strip()
        votes = Counter()
        spelling = {}
        ids = set(group["ids"])
        for uid in ids:
            names = split_labels(catalog["tracks"][uid]["tags"].get("labels", ""))
            spelling.update({n.casefold(): n for n in names})
            votes.update({n.casefold() for n in names})
        # A label equal to the leaf takes precedence over incidental co-occurrence.
        key = leaf.casefold()
        parts = [p.strip().casefold() for p in leaf.split("/") if p.strip()]
        if "," in leaf or not parts:
            continue
        if "/" not in leaf and (votes[key] or not ids):
            values = [(spelling.get(key, leaf), True)]
        elif len(parts) > 1:
            # A playlist can mean both tags, or either of them. Don't assume the former.
            values = [(spelling.get(p, p), len(ids) >= 4 and votes[p] == len(ids)) for p in parts]
        else:
            common = [
                n
                for n, total in votes.items()
                if len(ids) >= 4 and total == len(ids) and len(n) >= 3 and key.startswith(n)
            ]
            values = [(spelling[common[0]], True)] if len(common) == 1 else [(leaf, False)]
        rules[tuple(path)] = values
    return rules


def stamp(spotify):
    return encode(
        [(p["id"], p["selected"], p.get("fetched"), p.get("error")) for p in spotify["lists"]]
    )


def version_conflict(row, title):
    # File and dedicated mix fields can identify versions absent from the title tag.
    fields = row["draft"]["fields"]
    name = norm(Path(row["name"]).stem)
    if fields.get("remixer") and norm(fields["remixer"]) not in title:
        return True
    if fields.get("mix") and norm(fields["mix"]) not in title:
        return True
    return any(v not in title.split() for v in VERSION.findall(name))


def match(row, spotify):
    d = row["draft"]
    if d.get("spotify") == "libsync:NOT_ON_SPOTIFY":
        return None, "Marked Not on Spotify."
    if not d.get("spotify") and "spotify" in row.get("manual", []):
        return None, "Spotify link cleared manually."
    if spotify.get("job", {}).get("running"):
        return None, "Spotify sync in progress. Check again when it finishes."
    fields = d["fields"]
    artist, title = (norm(fields.get(k, "")) for k in ("artist", "title"))
    if d.get("spotify"):
        matches = [r for r in spotify["rows"] if r["uri"] == d["spotify"]]
    else:
        if not artist or not title or title == "unknown track":
            return None, "Check the artist and title first."
        if version_conflict(row, title):
            return None, "The file indicates a different mix. Link it manually."
        matches = [
            r for r in spotify["rows"] if norm(r["title"]) == title and norm(r["artist"]) == artist
        ]
    if len(matches) != 1:
        return (
            None,
            "Several Spotify versions. Choose one manually."
            if matches
            else "No exact match in the Spotify cache.",
        )
    song = matches[0]
    if not d.get("spotify"):
        if song["group"] != "find" or song.get("staged") or row.get("duplicate"):
            return None, "Possible duplicate or existing library match. Check Spotify manually."
        if row.get("spotifyHint") and row["spotifyHint"] != song["uri"]:
            return None, "Your original Spotify choice differs. Check the version."
        if (
            song.get("durationMs")
            and abs(song["durationMs"] / 1000 - row["meta"]["source"]["length"]) > 4
        ):
            return None, "Spotify duration differs. Check the version."
        if (
            song.get("isrc")
            and fields.get("isrc")
            and song["isrc"].casefold() != fields["isrc"].casefold()
        ):
            return None, "ISRC differs. Check the recording."
    return song, ""


def clean_name(fields):
    values = [intake_audio.clean(fields.get(k, "")) for k in ("artist", "title")]
    if not all(values):
        return ""
    stem = " - ".join(values)
    mix = fields.get("mix", "").strip()
    if mix and norm(mix) not in norm(stem):
        stem += f" ({mix})"
    stem = re.sub(r"[/\\:]+", " - ", stem).lstrip(". ").strip()
    return stem + ".mp3" if stem and len(stem.encode()) <= 251 else ""


def clean_fields(row):
    """Repair only mechanical file-tag issues. A custom title, casing or blank is intentional."""
    fields = row["draft"]["fields"].copy()
    manual = row.get("manual", [])
    artist = fields.get("artist", "")
    title = fields.get("title", "")
    if "title" not in manual and artist and title:
        # Some stores repeat the entire stem inside TIT2 even with a separate artist tag.
        parts = re.split(r"\s+[-–—]\s+", title, maxsplit=1)
        if len(parts) == 2 and norm(parts[0]) == norm(artist) and parts[1].strip():
            fields["title"] = parts[1].strip()
    for k, old in fields.items():
        if k in manual or k not in intake_audio.FRAMES:
            continue
        val = intake_audio.clean(old)
        if k == "year" and re.fullmatch(r"[12]\d{3}[-/]\d\d(?:[-/]\d\d)?", val):
            val = val[:4]
        if k == "isrc" and re.fullmatch(r"[A-Z]{2}[A-Z0-9]{3}\d{7}", val.upper().replace("-", "")):
            val = val.upper().replace("-", "")
        if k in ("disc", "trackNumber") and re.fullmatch(r"\d{1,3}(?:/\d{1,3})?", val):
            val = "/".join(str(int(n)) for n in val.split("/"))
        if val:
            fields[k] = val
    return fields


def choice_key(option):
    return hashlib.sha256(
        encode([option["kind"], option.get("release"), option["value"]]).encode()
    ).hexdigest()


def respect_skips(row, changes):
    skipped = set(row.get("skipped", []))
    for change in changes:
        if choice_key(change) in skipped:
            change["checked"] = False
            change["source"] += " · Previously skipped"


def local_changes(row, spotify, rules, taken):
    draft = row["draft"]
    fields = draft["fields"]
    manual = row.get("manual", [])
    changes = []
    notes = []

    def add(kind, value, source, checked=True, before=""):
        changes.append(dict(kind=kind, value=value, source=source, checked=checked, before=before))

    corrected = clean_fields(row)
    name = clean_name(corrected)
    if (
        name
        and name != draft["name"]
        and "name" not in manual
        and draft["name"] == Path(row["name"]).stem + ".mp3"
    ):
        if name.casefold() in taken:
            notes.append("The standard filename is already taken.")
        elif version_conflict(row, norm(corrected.get("title", ""))):
            notes.append("Kept the original filename to preserve mix information.")
        else:
            add("name", name, "Artist and title", before=draft["name"])
    for key, value in corrected.items():
        if fields[key] != value:
            add(key, value, "File tags", before=fields[key])
    song, note = match({**row, "draft": {**draft, "fields": corrected}}, spotify)
    if note:
        notes.append(note)
    if song:
        sources = [p for p in spotify["lists"] if p["selected"] and p["id"] in song["sources"]]
        fresh = [
            p
            for p in sources
            if p.get("fetched") and not p.get("error") and p["expires"] > time.time()
        ]
        if not fresh:
            notes.append("No current playlist for this track. Refresh Spotify.")
        else:
            if len(fresh) < len(sources):
                notes.append("Skipped stale Spotify playlists.")
            if not draft.get("spotify"):
                reason = "Exact artist and title"
                if song.get("durationMs"):
                    reason += " · duration checked"
                else:
                    reason += " · check the mix and duration"
                add("spotify", song["uri"], reason)
                changes[-1]["display"] = song["artist"] + " · " + song["title"]
            tags = {t.casefold() for t in split_labels(fields.get("labels", ""))}
            paths = {playlist_key(p) for p in [INBOX, *draft["playlists"]]}
            ratings = set()
            for p in fresh:
                path = p["parts"]
                folder = path[0].casefold()
                source = " / ".join(path)
                star = (
                    re.fullmatch(r"([1-5]) stars?", path[-1], re.I) if folder == "rating" else None
                )
                if star:
                    ratings.add(star[1])
                for label, sure in rules.get(tuple(path), []):
                    key = label.casefold()
                    if key not in tags:
                        add(
                            "tag",
                            label,
                            source,
                            sure and "playlists" not in manual and "labels" not in manual,
                        )
                        tags.add(key)
                if playlist_key(path) not in paths:
                    add(
                        "playlist",
                        path,
                        "Spotify playlist",
                        folder in TAG_FOLDERS and "playlists" not in manual,
                    )
                    paths.add(playlist_key(path))
            if len(ratings) > 1:
                notes.append("Conflicting star ratings. Choose one manually.")
            elif ratings and not fields.get("rating") and "rating" not in manual:
                add("rating", ratings.pop(), "Spotify star playlist")
    respect_skips(row, changes)
    return dict(
        id=row["id"],
        version=row["version"],
        name=row["name"],
        changes=changes,
        notes=notes,
        labels=fields.get("labels", ""),
        canComment=not fields.get("comments") and "comments" not in manual,
        online=bool(fields.get("artist") and fields.get("title")),
    )


def merge(row, item, keys, comments):
    """Only a server-proposed addition can be accepted. Never alter cleanup or duplicate consent."""
    if (
        not isinstance(keys, list)
        or any(type(i) is not int or i < 0 or i >= len(item["changes"]) for i in keys)
        or len(set(keys)) != len(keys)
    ):
        raise ValueError("Check selected suggestions")
    d = row["draft"]
    fields = d["fields"]
    tags = split_labels(fields.get("labels", ""))
    linked = bool(d.get("spotify"))
    for i, change in enumerate(item["changes"]):
        if i not in keys:
            continue
        k, v = change["kind"], change["value"]
        if k in ("tag", "playlist", "rating") and not linked:
            raise ValueError("Link this Spotify track before using its playlists")
        if k == "tag":
            tags.append(v)
            fields["labels"] = ", ".join(tags)
        elif k == "playlist":
            d["playlists"].append(v)
        elif k == "art":
            d["art"] = "replace"
        elif k in ("name", "spotify"):
            d[k] = v
            if k == "spotify":
                linked = True
        else:
            fields[k] = v
    if comments:
        if not item["canComment"] or not tags or any(re.search(r"[*/]", t) for t in tags):
            raise ValueError("Check the proposed Rekordbox comments")
        fields["comments"] = "/* " + " / ".join(tags) + " */"
    validate_draft(d)
