"""The authenticated owner browser can submit local files, never host paths or source URLs."""

import json
import re
from urllib.parse import parse_qs, urlsplit

from libsync import cover_search, intake_audio
from libsync.durable import replacement_path
from libsync.hub import Problem, _unique
from libsync.intake_audio import MAX_IMAGE
from libsync.staging import MAX_ZIP


def dispatch(handler):
    try:
        return _dispatch(handler, handler.server.staging)
    except (TypeError, KeyError, AttributeError, OverflowError) as exc:
        raise Problem(400, "Invalid staging request") from exc
    except ValueError as exc:
        raise Problem(400, str(exc)[:300] or "Check staging fields") from exc


def _dispatch(h, stage):
    url = urlsplit(h.path)
    path = url.path.removeprefix("/stage/")
    query = parse_qs(url.query, max_num_fields=4)
    if h.command in {"GET", "HEAD"}:
        if path == "count":
            return h._json({"count": stage.inbox_count()})
        if path == "status":
            return h._json(stage.status())
        if m := re.fullmatch(r"proposed/([0-9a-f]{40})/([0-9a-f]{64})", path):
            return h._bytes(h.server.autofill.picture(m[1], m[2]), "image/jpeg")
        if m := re.fullmatch(r"(play|front|replacement)/([0-9a-f]{64})", path):
            row = stage.row(m[2])
            name = "preview.mp3" if m[1] == "play" else m[1] + ".jpg"
            file = stage.root / m[2] / name
            if m[1] == "replacement" and not row.get("replacement"):
                raise Problem(404, "No replacement cover")
            if m[1] == "replacement":
                file = replacement_path(file.parent, row["replacement"])
            if not row.get("meta") or file.is_symlink() or not file.is_file():
                raise Problem(404, "Preview unavailable")
            return h._send_blob(file, "audio/mpeg" if m[1] == "play" else "image/jpeg")
        raise Problem(404, "Unknown staging endpoint")
    if h.command != "POST" or h.headers.get_all("X-libsync") != ["1"]:
        raise Problem(403, "Use the library to review staging")
    size = h._length()
    if path == "upload":
        if size > MAX_ZIP:
            raise Problem(413, "File too large")
        count = int(query.get("coverBytes", ["0"])[0])
        picture = None
        if count:
            if not 0 < count <= MAX_IMAGE or count >= size:
                raise ValueError("Invalid cover length")
            raw = h.rfile.read(count)
            if len(raw) != count:
                raise ValueError("Incomplete cover")
            try:
                picture = intake_audio.artwork(raw)
            except ValueError:
                pass  # A damaged sidecar must not block intake of intact audio.
            size -= count
        return h._json(
            stage.upload(query["name"][0], h.rfile, size, query["batch"][0], picture=picture), 202
        )
    if path == "art":
        if size > MAX_IMAGE:
            raise Problem(413, "Cover too large")
        data = h.rfile.read(size)
        if len(data) != size:
            raise ValueError("Incomplete cover")
        return h._json(stage.set_art(query["id"][0], int(query["version"][0]), data))
    if size > 2 * 1024**2 or h.headers.get_content_type() != "application/json":
        raise ValueError
    body = json.loads(h.rfile.read(size), object_pairs_hook=_unique)
    if not isinstance(body, dict):
        raise ValueError
    if path == "suggest":
        return h._json(h.server.autofill.preview(body["picks"], json.loads(h._index()[2])))
    if path == "enrich":
        return h._json(h.server.autofill.enrich(body["token"], body["id"]))
    if path == "fill":
        return h._json(h.server.autofill.apply(body["token"], body["picks"]))
    if path == "undo-fill":
        return h._json(h.server.autofill.undo(body["token"]))
    if path == "draft":
        return h._json(stage.save_draft(body["id"], body["version"], body["draft"]))
    if path == "action":
        return h._json(stage.action(body["id"], body["version"], body["action"]))
    if path == "preview":
        return h._json(stage.preview(body["picks"]))
    if path == "outcome":
        return h._json(stage.outcome(body["batch"], body["revision"], body["ids"]))
    if path == "commit":
        return h._json(stage.commit(body["token"]))
    if path == "filing":
        return h._json(stage.filing(body["revision"], body["edits"]))
    if path == "file":
        return h._json(stage.file_batch(body["token"]))
    if path == "lookup":
        return h._json(cover_search.releases(body["artist"], body["title"]))
    if path == "fetch":
        stage.row(body["id"], body["version"])
        return h._json(
            stage.set_art(body["id"], body["version"], cover_search.cover(body["release"]))
        )
    raise Problem(404, "Unknown staging endpoint")
