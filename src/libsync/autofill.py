"""Review-only suggestions. Spotify metadata never supplies ID3 fields or search terms."""

import hashlib
import io
import json
import re
import secrets
import time
import unicodedata
from collections import Counter
from pathlib import Path

from PIL import Image

from libsync import cover_search, intake_audio
from libsync.durable import publish, replacement_path
from libsync.exchange import INBOX, playlist_key
from libsync.hub import Problem
from libsync.staging import MAX_BATCH, _json, _validate_draft

TAG_FOLDERS = {"genre", "tags", "energy", "emotion"}
VERSION = re.compile(
    r"\b(?:remix|edit|extended|radio|instrumental|dub|live|remaster(?:ed)?|mix|version|bootleg|vip|rework|acapella)\b",
    re.I,
)
LIFETIME = 30 * 60
MAX_PICTURES = 32 * 1024 * 1024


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
    return _json(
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
        _json([option["kind"], option.get("release"), option["value"]]).encode()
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


def album_cover(row, rows, root):
    """Reuse a single verified front from the same release in a multi-track purchase."""
    if (
        row.get("hasArt")
        or row.get("replacement")
        or "art" in row.get("manual", [])
        or row["draft"]["art"] != "keep"
    ):
        return None

    def release(f):
        return (norm(f.get("albumArtist") or f.get("artist", "")), norm(f.get("album", "")))

    fields = row["draft"]["fields"]
    album = release(fields)
    if not all(album) or not row.get("batch"):
        return None
    found = {}
    for donor in rows.values():
        if (
            donor["id"] == row["id"]
            or donor["state"] != "review"
            or donor.get("batch") != row["batch"]
        ):
            continue
        d = donor["draft"]
        if release(d["fields"]) != album or any(
            fields.get(k) and d["fields"].get(k) and norm(fields[k]) != norm(d["fields"][k])
            for k in ("year", "label")
        ):
            continue
        if d["art"] == "replace":
            sha = donor.get("replacement")
            if not sha:
                continue
            try:
                name = replacement_path(root / donor["id"], sha).name
            except (ValueError, OSError):
                continue
        elif d["art"] == "normalize":
            sha = donor["meta"].get("cover")
            name = "front.jpg"
        else:
            continue
        if sha:
            found[sha] = root / donor["id"] / name
    if len(found) != 1:
        return None
    sha, path = found.popitem()
    try:
        if not path.is_symlink() and path.stat().st_size <= intake_audio.MAX_IMAGE:
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() == sha:
                return data
    except OSError:
        pass
    return None


def release_changes(row, *, missing_cover=True):
    """Search using only locally sourced draft fields. Never guess between editions."""
    d = row["draft"]
    manual = row.get("manual", [])
    fields = clean_fields(row)
    title = norm(fields["title"])
    if version_conflict(row, title):
        return [], ["Check the mix before searching for a release."], None
    options = cover_search.releases(fields["artist"], fields["title"], wait=True)
    album = norm(fields.get("album", ""))
    year = fields.get("year", "")
    matches = [
        x
        for x in options
        if norm(x["title"]) == title
        and norm(x["artist"]) == norm(fields["artist"])
        and (not album or norm(x["album"]) == album)
        and (not year or not x["year"] or x["year"] == year)
        and (not x["duration"] or abs(x["duration"] / 1000 - row["meta"]["source"]["length"]) <= 4)
    ]
    if len(matches) != 1:
        return (
            [],
            [
                "Several releases fit. Choose an edition manually."
                if matches
                else "No exact MusicBrainz release."
            ],
            None,
        )
    x = matches[0]
    certain = bool(album or x["duration"])
    source = "MusicBrainz · " + " · ".join(k for k in (x["album"], x["year"], x["country"]) if k)
    changes = []
    for key in ("album", "year", "albumArtist", "label"):
        value = intake_audio.clean(x.get(key, ""))
        if key == "year" and not re.fullmatch(r"[12]\d{3}", value):
            continue
        if value and not fields.get(key) and key not in manual:
            changes.append(
                dict(
                    kind=key,
                    before="",
                    value=value,
                    source=source,
                    release=x["id"],
                    checked=certain,
                )
            )
    notes = []
    picture = None
    if (
        missing_cover
        and not row.get("hasArt")
        and not row.get("replacement")
        and d.get("art") == "keep"
        and "art" not in manual
    ):
        try:
            picture = intake_audio.artwork(cover_search.cover(x["id"]))
            with Image.open(io.BytesIO(picture)) as img:
                width, height = img.size
            changes.append(
                dict(
                    kind="art",
                    before="",
                    value=f"Front cover · {width} × {height}",
                    source=source,
                    release=x["id"],
                    checked=certain and min(width, height) >= 300,
                )
            )
        except (Problem, ValueError, OSError):
            notes.append("No usable cover for this release. Choose an image manually.")
    if not changes and not notes:
        notes.append("Release checked. Existing fields and cover kept.")
    return changes, notes, picture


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
    _validate_draft(d)


class AutoFill:
    """Short-lived, versioned review and undo. All devices share the same staging lock."""

    def __init__(self, stage, spotify):
        self.stage = stage
        self.spotify = spotify
        self.plans = {}
        self.undos = {}

    def _prune(self):
        for pool in (self.plans, self.undos):
            for token, entry in list(pool.items()):
                if entry["expires"] < time.monotonic() or len(pool) > 15:
                    del pool[token]

    def _get(self, token):
        self._prune()
        plan = self.plans.get(token)
        if not plan:
            raise Problem(409, "Auto-fill expired. Reopen the suggestions.")
        return plan

    @staticmethod
    def _current(rows, pick):
        row = rows.get(pick["id"])
        if (
            not row
            or row["state"] != "review"
            or type(pick["version"]) is not int
            or row["version"] != pick["version"]
        ):
            raise Problem(409, "An arrival changed. Refresh Staging and review again.")
        return row

    def preview(self, picks, catalog):
        if (
            not isinstance(picks, list)
            or not 1 <= len(picks) <= MAX_BATCH
            or len({p["id"] for p in picks}) != len(picks)
        ):
            raise ValueError("Choose 1–100 distinct drafts")
        spotify = self.spotify.status()
        linked = self.stage.matches()
        for song in spotify["rows"]:
            song["staged"] = linked.get(song["uri"])
        rules = label_rules(catalog)
        taken = {track["name"].casefold() for track in catalog["tracks"].values()}
        with self.stage.lock:
            self._prune()
            rows = {
                r["id"]: r for r in self.stage.status(selection=[p["id"] for p in picks])["items"]
            }
            items = {}
            pictures = {}
            used = self._picture_usage()
            for pick in picks:
                row = self._current(rows, pick)
                item = local_changes(row, spotify, rules, taken)
                image = album_cover(row, rows, self.stage.root)
                if image and used + len(image) <= MAX_PICTURES:
                    with Image.open(io.BytesIO(image)) as img:
                        w, h = img.size
                    art = dict(
                        kind="art",
                        value=f"Front cover · {w} × {h}",
                        source="Same album in this upload",
                        checked=min(w, h) >= 300,
                        before="",
                    )
                    respect_skips(row, [art])
                    item["changes"].append(art)
                    pictures[row["id"]] = image
                    used += len(image)
                items[row["id"]] = item
            # Don't pick a winning file when two versions target the same name or recording.
            counts = Counter(
                (c["kind"], c["value"].casefold())
                for item in items.values()
                for c in item["changes"]
                if c["kind"] in ("spotify", "name")
            )
            for item in items.values():
                for c in item["changes"]:
                    if (
                        c["kind"] in ("spotify", "name")
                        and counts[c["kind"], c["value"].casefold()] > 1
                    ):
                        c["checked"] = False
                        item["notes"].append(
                            "Another selection has the same " + c["kind"] + ". Check both versions."
                        )
            token = secrets.token_hex(20)
            self.plans[token] = dict(
                expires=time.monotonic() + LIFETIME,
                revision=catalog["revision"],
                cache=stamp(spotify),
                items=items,
                pictures=pictures,
            )
            return dict(token=token, items=list(items.values()))

    def _picture_usage(self):
        return sum(len(p) for a in self.plans.values() for p in a["pictures"].values())

    def enrich(self, token, key):
        with self.stage.lock:
            plan = self._get(token)
            item = plan["items"][key]
            row = self._current(self.stage._rows([key]), item)
            if not item["online"]:
                return item
        # Never block arrivals, manual edits or another Mac on the provider.
        changes, notes, image = release_changes(row, missing_cover=key not in plan["pictures"])
        with self.stage.lock:
            plan = self._get(token)
            self._current(self.stage._rows([key]), item)
            if not item["online"]:
                return item
            if image:
                if self._picture_usage() + len(image) > MAX_PICTURES:
                    changes = [c for c in changes if c["kind"] != "art"]
                    notes.append("Cover preview limit reached. Try a smaller batch.")
                else:
                    plan["pictures"][key] = image
            item["online"] = False
            respect_skips(row, changes)
            item["changes"].extend(changes)
            item["notes"].extend(notes)
            return item

    def picture(self, token, key):
        with self.stage.lock:
            data = self._get(token)["pictures"].get(key)
            if not data:
                raise Problem(404, "No proposed cover")
            return data

    def _save(self, rows, revision):
        hub = self.stage.hub
        with hub.write() as db:
            if hub._state(db)["revision"] != revision:
                raise Problem(409, "Catalog changed. Recheck your selections.")
            current = self.stage._rows(sorted(r["id"] for r in rows), db=db, lock=True)
            links = self.stage.store.links(db)
            for row in rows:
                prior = self._current(current, row)
                uri = row["draft"].get("spotify", "")
                if (
                    uri.startswith("spotify:track:")
                    and uri != prior["draft"].get("spotify")
                    and uri in links
                ):
                    raise Problem(
                        409, "Another draft is now linked to this track. Review it first."
                    )
                self.stage._save(row, db=db)

    def apply(self, token, picks):
        if (
            not isinstance(picks, list)
            or not 1 <= len(picks) <= MAX_BATCH
            or len({p["id"] for p in picks}) != len(picks)
        ):
            raise ValueError("Choose distinct tracks to update")
        with self.stage.lock:
            plan = self._get(token)
            rows = self.stage._rows([p["id"] for p in picks])
            saved = []
            previous = []
            covers = []
            check_cache = False
            for pick in picks:
                key = pick["id"]
                item = plan["items"][key]
                row = self._current(rows, item)
                prior = dict(
                    id=key,
                    version=row["version"] + 1,
                    draft=json.loads(_json(row["draft"])),
                    skipped=row.get("skipped", []),
                )
                merge(row, item, pick["keys"], pick.get("comments", False))
                if prior["draft"] == row["draft"]:
                    continue
                skipped = set(prior["skipped"])
                for i, change in enumerate(item["changes"]):
                    if i in pick["keys"]:
                        skipped.discard(choice_key(change))
                    else:
                        skipped.add(choice_key(change))
                row["skipped"] = sorted(skipped)
                for i in pick["keys"]:
                    kind = item["changes"][i]["kind"]
                    if kind in {"spotify", "tag", "playlist", "rating"}:
                        check_cache = True
                    if kind == "art":
                        image = plan["pictures"][key]
                        row["replacement"] = hashlib.sha256(image).hexdigest()
                        prior["newCover"] = True
                        covers.append((key, row["replacement"], image))
                saved.append(row)
                previous.append(prior)
            if not saved:
                raise ValueError("Select changes to apply")
            if check_cache:
                latest = self.spotify.status()
                if latest.get("job", {}).get("running") or plan["cache"] != stamp(latest):
                    raise Problem(
                        409, "Spotify changed. Reopen Auto-fill to check the new playlists."
                    )
                linked = self.stage.matches()
                if any(
                    p["draft"].get("spotify") != r["draft"].get("spotify")
                    and r["draft"]["spotify"] in linked
                    for p, r in zip(previous, saved, strict=True)
                ):
                    raise Problem(
                        409, "Another draft is now linked to this track. Review it first."
                    )
                uris = [
                    r["draft"]["spotify"]
                    for r in saved
                    if r["draft"].get("spotify", "").startswith("spotify:track:")
                ]
                if len(set(uris)) != len(uris):
                    raise ValueError("Choose one version per Spotify track")
            for key, sha, image in covers:
                publish(self.stage.root / key / (sha + ".jpg"), image, immutable=True)
            self._save(saved, plan["revision"])
            del self.plans[token]
            undo = secrets.token_hex(20)
            self.undos[undo] = dict(
                expires=time.monotonic() + LIFETIME, items=previous, revision=plan["revision"]
            )
            return dict(undo=undo, count=len(saved))

    def undo(self, token):
        with self.stage.lock:
            self._prune()
            entry = self.undos.get(token)
            if not entry:
                raise Problem(409, "Undo expired. Edit the drafts directly.")
            rows = self.stage._rows([p["id"] for p in entry["items"]])
            saved = []
            for pick in entry["items"]:
                row = self._current(rows, pick)
                row["draft"] = pick["draft"]
                row["skipped"] = pick["skipped"]
                if pick.get("newCover"):
                    row.pop("replacement", None)
                saved.append(row)
            self._save(saved, entry["revision"])
            del self.undos[token]
            return dict(count=len(saved))
