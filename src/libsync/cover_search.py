"""Optional user-initiated release search. No Spotify credentials, files or URLs cross providers."""

import json
import re
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

from libsync.hub import Problem
from libsync.intake_audio import MAX_IMAGE

AGENT = "libsync/1.0 (+https://github.com/joshlebed/libsync)"
_gate = threading.Lock()
_next = 0


class _ArchiveRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlsplit(newurl)
        if parsed.scheme != "https" or not re.fullmatch(
            r"(?:[a-z0-9-]+\.)*archive\.org|coverartarchive\.org", parsed.netloc
        ):
            raise ValueError("Unexpected image redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read(url, limit):
    try:
        request = Request(url, headers={"User-Agent": AGENT})
        with build_opener(_ArchiveRedirect()).open(request, timeout=10) as f:
            data = f.read(limit + 1)
            if len(data) > limit:
                raise ValueError("Provider response too large")
            return data
    except HTTPError as exc:
        if exc.code == 404:
            raise Problem(404, "No front cover on this release. Try another edition.") from exc
        raise Problem(502, "Provider unavailable. Retry later or choose a local cover.") from exc
    except OSError as exc:
        raise Problem(502, "Provider unavailable. Retry later or choose a local cover.") from exc


def releases(artist, title, *, wait=False):
    global _next
    if any(not isinstance(v, str) or not v.strip() or len(v) > 250 for v in (artist, title)):
        raise ValueError("Enter an artist and title to search")

    def terms(text):
        return " ".join(re.findall(r"\w+", text))

    query = f'artist:"{terms(artist)}" AND recording:"{terms(title)}"'
    with _gate:
        now = time.monotonic()
        if now < _next:
            if not wait or _next - now > 1.2:
                raise Problem(429, "Wait a second before searching again.")
            time.sleep(_next - now)
        _next = time.monotonic() + 1.1
    url = "https://musicbrainz.org/ws/2/recording/?" + urlencode(
        dict(query=query, fmt="json", limit=6)
    )
    try:
        data = json.loads(_read(url, 2 * 1024**2))
    except (ValueError, Problem) as exc:
        if wait:
            with _gate:
                _next = max(_next, time.monotonic() + 30)
        raise Problem(
            502, "MusicBrainz is unavailable. Try later or choose your own image."
        ) from exc
    options = {}
    for song in data.get("recordings", []):
        for release in song.get("releases", [])[:4]:
            uid = str(UUID(release["id"]))
            options.setdefault(
                uid,
                dict(
                    id=uid,
                    album=release.get("title", ""),
                    albumArtist="".join(
                        c.get("name", "") + c.get("joinphrase", "")
                        for c in release.get("artist-credit", [])
                    ),
                    label=next(
                        (
                            x["label"]["name"]
                            for x in release.get("label-info", [])
                            if x.get("label", {}).get("name")
                        ),
                        "",
                    ),
                    year=release.get("date", "")[:4],
                    country=release.get("country", ""),
                    title=song.get("title", ""),
                    duration=song.get("length"),
                    artist="".join(
                        c.get("name", "") + c.get("joinphrase", "")
                        for c in song.get("artist-credit", [])
                    ),
                ),
            )
    return list(options.values())[:15]


def cover(release):
    return _read(f"https://coverartarchive.org/release/{UUID(release)}/front-500", MAX_IMAGE)
