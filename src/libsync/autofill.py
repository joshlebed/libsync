"""Review-only suggestions. Spotify metadata never supplies ID3 fields or search terms."""

import hashlib
import io
import json
import re
import secrets
import time
from collections import Counter

from PIL import Image

from libsync import cover_search, intake_audio
from libsync.drafts import MAX_BATCH, encode
from libsync.durable import publish, replacement_path
from libsync.hub import Problem
from libsync.suggestions import (
    choice_key,
    clean_fields,
    label_rules,
    local_changes,
    merge,
    norm,
    respect_skips,
    stamp,
    version_conflict,
)

LIFETIME = 30 * 60
MAX_PICTURES = 32 * 1024 * 1024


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
                row = self.stage.current_draft(rows, pick)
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
            row = self.stage.current_draft(self.stage.drafts([key]), item)
            if not item["online"]:
                return item
        # Never block arrivals, manual edits or another Mac on the provider.
        changes, notes, image = release_changes(row, missing_cover=key not in plan["pictures"])
        with self.stage.lock:
            plan = self._get(token)
            self.stage.current_draft(self.stage.drafts([key]), item)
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

    def apply(self, token, picks):
        if (
            not isinstance(picks, list)
            or not 1 <= len(picks) <= MAX_BATCH
            or len({p["id"] for p in picks}) != len(picks)
        ):
            raise ValueError("Choose distinct tracks to update")
        with self.stage.lock:
            plan = self._get(token)
            rows = self.stage.drafts([p["id"] for p in picks])
            saved = []
            previous = []
            covers = []
            check_cache = False
            for pick in picks:
                key = pick["id"]
                item = plan["items"][key]
                row = self.stage.current_draft(rows, item)
                prior = dict(
                    id=key,
                    version=row["version"] + 1,
                    draft=json.loads(encode(row["draft"])),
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
            self.stage.save_batch(saved, plan["revision"])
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
            rows = self.stage.drafts([p["id"] for p in entry["items"]])
            saved = []
            for pick in entry["items"]:
                row = self.stage.current_draft(rows, pick)
                row["draft"] = pick["draft"]
                row["skipped"] = pick["skipped"]
                if pick.get("newCover"):
                    row.pop("replacement", None)
                saved.append(row)
            self.stage.save_batch(saved, entry["revision"])
            del self.undos[token]
            return dict(count=len(saved))
