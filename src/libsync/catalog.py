"""Authenticated catalog API, served beside the sync API over an SSH tunnel."""

import base64
import gzip
import hmac
import json
import os
import re
import threading
from functools import lru_cache
from http.cookies import SimpleCookie
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from libsync import (
    commands,
    library_state,
    observation_store,
    playlists,
    review_plans,
    stage_routes,
)
from libsync.autofill import AutoFill
from libsync.cleanup import Cleanup
from libsync.hub import Hub, Problem, _Handler, _unique
from libsync.media import TYPES, metadata
from libsync.prep import Prep
from libsync.projection import display_catalog, labels
from libsync.shell import bundle, state_page
from libsync.soulseek_web import Soulseek
from libsync.spotify_cache import Spotify
from libsync.staging import Staging


def change_labels(tags, values, operation):
    existing = [v.strip() for v in labels(tags).split(",") if v.strip()]
    incoming = [v.strip() for v in values.split(",") if v.strip()]
    if not incoming:
        raise ValueError
    if operation == "add_labels":
        seen = {v.casefold() for v in existing}
        for value in incoming:
            if value.casefold() not in seen:
                existing.append(value)
                seen.add(value.casefold())
    else:
        remove = {v.casefold() for v in incoming}
        existing = [v for v in existing if v.casefold() not in remove]
    result = ", ".join(existing)
    if len(result) > 4096:
        raise ValueError
    return result


def _response(state):
    result = {"revision": state["revision"]}
    if state.get("layout", {}).get("smart"):
        result["smart"] = display_catalog(state, {})["smart"]
    return result


def edit_session(hub, revision, patches):
    """Apply the reviewed per-track fields in a single optimistic revision."""
    if type(revision) is not int or not isinstance(patches, dict) or not patches:
        raise ValueError
    state = hub.state()
    if revision != state["revision"]:
        raise Problem(409, "Library changed. Review your draft again.")
    for uid, fields in patches.items():
        if (
            uid not in state["tracks"]
            or not isinstance(fields, dict)
            or not fields
            or fields.keys() - {"labels", "genre", "rating"}
            or not all(isinstance(v, str) and len(v) <= 4096 for v in fields.values())
            or ("rating" in fields and fields["rating"] not in {"0", "1", "2", "3", "4", "5"})
        ):
            raise ValueError
        state["tracks"][uid]["tags"].update(fields)
    new = commands.record(hub, state, "tagging")
    return _response(new)


def edit(hub, payload):
    if isinstance(payload, dict) and "playlist" in payload:
        try:
            return playlists.review(hub, payload)
        except (KeyError, TypeError, AttributeError) as exc:
            raise Problem(400, "Invalid playlist command") from exc
        except ValueError as exc:
            raise Problem(400, str(exc) or "Invalid playlist") from exc
    if isinstance(payload, dict) and "direction" in payload:
        return commands.reverse(hub, payload)
    if isinstance(payload, dict) and set(payload) == {"revision", "patches"}:
        return edit_session(hub, payload["revision"], payload["patches"])
    if not isinstance(payload, dict) or set(payload) != {"ids", "revision", "changes"}:
        raise ValueError
    ids, changes = payload["ids"], payload["changes"]
    if (
        not isinstance(ids, list)
        or not ids
        or not all(isinstance(uid, str) for uid in ids)
        or len(set(ids)) != len(ids)
        or not isinstance(changes, dict)
        or not changes
        or changes.keys()
        - {"genre", "comments", "labels", "rating", "review", "add_labels", "remove_labels"}
        or len(changes.keys() & {"labels", "add_labels", "remove_labels"}) > 1
        or not all(isinstance(v, str) and len(v) <= 4096 for v in changes.values())
        or ("rating" in changes and changes["rating"] not in {"0", "1", "2", "3", "4", "5"})
        or ("review" in changes and changes["review"] not in {"approved", "dismissed"})
    ):
        raise ValueError
    state = hub.state()
    if type(payload["revision"]) is not int or payload["revision"] != state["revision"]:
        raise Problem(409, "Library changed. Reload before editing.")
    updates = changes.copy()
    operation = next(iter(updates.keys() & {"add_labels", "remove_labels"}), None)
    adjusted = {}
    if operation:
        values = updates.pop(operation)
    for uid in ids:
        if uid not in state["tracks"]:
            raise ValueError
        tags = state["tracks"][uid]["tags"]
        if "review" in changes and tags.get("review") != "pending":
            raise ValueError
        if operation:
            adjusted[uid] = tags["labels"] = change_labels(tags, values, operation)
        elif "comments" in updates:
            tags.setdefault("labels", labels(tags))
        tags.update(updates)
    new = commands.record(hub, state, changes.get("review", "edit"))
    return {**_response(new), **({"labels": adjusted} if adjusted else {})}


@lru_cache(maxsize=512)
def cover(file):
    with file.open("rb") as stream:
        data = metadata(stream).get("cover")
    return base64.b64decode(data.split(",", 1)[1]) if data else b""


class Catalog(_Handler):
    def _bytes(self, data, mime, extra=None):
        self._headers(200, len(data), mime, extra)
        if self.command != "HEAD":
            self.wfile.write(data)

    def _index(self):
        hub = self.server.hub
        with self.server.index_lock:
            with hub._db() as db:
                rev = db.execute("SELECT MAX(revision) FROM libsync_revisions").fetchone()[0]
            if self.server.index is None or self.server.index[0] != rev:
                state = hub.state()
                sidecar = hub.root / "catalog.json"
                catalog = display_catalog(
                    state, json.loads(sidecar.read_bytes()) if sidecar.exists() else {}
                )
                data = json.dumps(catalog, ensure_ascii=False).encode()
                self.server.index = (
                    state["revision"],
                    catalog["tracks"],
                    data,
                    gzip.compress(data, compresslevel=4),
                )
            return self.server.index

    def _dispatch(self):
        if not hmac.compare_digest(
            self.headers.get("Authorization", "").encode(), self.server.authorization
        ):
            raise Problem(401, "Authentication required")
        if self.path == "/observations" and self.command == "POST":
            size = self._length()
            if size > observation_store.LIMIT:
                raise Problem(413, "Scan too large")
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise ValueError
            return self._json(
                observation_store.save(self.server.hub, json.loads(raw, object_pairs_hook=_unique))
            )
        if self.path == "/prep/cleanup" and self.command == "POST":
            size = self._length()
            if size > 4096:
                raise ValueError
            return self._json(
                self.server.cleanup.request(
                    json.loads(self.rfile.read(size), object_pairs_hook=_unique)
                )
            )
        if self.path == "/prep":
            if self.command == "GET":
                return self._json(self.server.cleanup.ledger())
            if self.command == "POST":
                size = self._length()
                if size > 16 * 1024**2:
                    raise Problem(413, "Prep batch too large")
                return self._json(
                    self.server.prep.apply(
                        json.loads(self.rfile.read(size), object_pairs_hook=_unique)
                    )
                )
            raise Problem(404, "Unknown action")
        if self.path == "/ui" and self.command == "GET":
            self._shell()
            return
        if not self._browser_route():
            super()._dispatch()

    def _shell(self):
        body, version = bundle(soulseek=getattr(self.server, "soulseek", None) is not None)
        extra = {
            "X-Libsync-Release": version,
            "ETag": f'"{version}"',
            "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self' http://127.0.0.1:8788; img-src 'self' data: http://127.0.0.1:8788; media-src 'self' http://127.0.0.1:8788; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
        }
        if self.headers.get("If-None-Match") == extra["ETag"]:
            self._headers(304, 0, "text/html", extra)
            return
        if "gzip" in self.headers.get("Accept-Encoding", ""):
            body = gzip.compress(body, compresslevel=4)
            extra["Content-Encoding"] = "gzip"
        self._bytes(body, "text/html; charset=utf-8", extra)

    def _browser_route(self):
        if self.path == "/reconcile" and self.command == "POST":
            if self.headers.get_all("X-libsync") != ["1"]:
                raise Problem(403, "Use Library State")
            size = self._length()
            if not 0 < size <= 1024**2:
                raise Problem(413, "Review up to 100 fields")
            body = json.loads(self.rfile.read(size), object_pairs_hook=_unique)
            try:
                result = review_plans.dispatch(self.server.hub, body)
            except (TypeError, KeyError, AttributeError) as exc:
                raise Problem(400, "Invalid review request") from exc
            except ValueError as exc:
                raise Problem(409, str(exc) or "Review your choices") from exc
            self._json(result)
            return True
        if self.path == "/edit" and self.command == "POST":
            size = self._length()
            if size > 1024 * 1024 or self.headers.get("X-libsync") != "1":
                raise ValueError
            self._json(
                edit(self.server.hub, json.loads(self.rfile.read(size), object_pairs_hook=_unique))
            )
            return True
        if self.command in {"GET", "HEAD"}:
            if self.path == "/library-state":
                self._bytes(
                    state_page(),
                    "text/html; charset=utf-8",
                    {
                        "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'self'; base-uri 'none'",
                        "Referrer-Policy": "no-referrer",
                    },
                )
                return True
            if self.path == "/observations":
                self._json(library_state.dashboard(self.server.hub))
                return True
            if self.path == "/history":
                self._json(commands.history(self.server.hub))
                return True
            if self.path == "/catalog":
                _, _, data, zipped = self._index()
                if "gzip" in self.headers.get("Accept-Encoding", ""):
                    self._bytes(zipped, "application/json", {"Content-Encoding": "gzip"})
                else:
                    self._bytes(data, "application/json")
                return True
            if m := re.fullmatch(r"/(cover|play)/([a-f0-9-]{36})", self.path):
                track = self._index()[1].get(m[2])
                if not track:
                    raise Problem(404, "Unknown track")
                file = self.server.hub.blob(track["sha256"])
                if m[1] == "play":
                    self._send_blob(
                        file,
                        TYPES.get(Path(track["name"]).suffix.lower(), "application/octet-stream"),
                    )
                elif data := cover(file):
                    self._bytes(data, "image/jpeg")
                else:
                    self._headers(204, 0, "image/jpeg")
                return True
        return False


def serve(hub, token, address=("127.0.0.1", 0)):
    if not token.strip():
        raise ValueError
    server = ThreadingHTTPServer(address, Catalog)
    server.hub = hub
    server.prep = Prep(hub)
    server.cleanup = Cleanup(hub)
    server.authorization = f"Bearer {token}".encode()
    server.index = None
    server.index_lock = threading.Lock()
    return server


class Browser(Catalog):
    """Only the dedicated tailnet reverse proxy supplies authenticated identity."""

    def _dispatch(self):
        if (
            self.headers.get_all("Host") != [self.server.host]
            or self.headers.get_all("Tailscale-User-Login") != [self.server.owner]
            or self.headers.get("Transfer-Encoding")
        ):
            raise Problem(403, "Private library")
        origin = "https://" + self.server.host
        if self.headers.get("Origin", origin) != origin or (
            self.command == "POST" and self.headers.get_all("Origin") != [origin]
        ):
            raise Problem(403, "Use the library origin")
        if self.path.startswith("/stage/"):
            return stage_routes.dispatch(self)
        if self.path.startswith("/spotify/"):
            return self._spotify()
        if self.path.startswith("/soulseek/"):
            return self._soulseek()
        if self.command in ("GET", "HEAD"):
            if self.path == "/":
                self._shell()
                return
            if self.path == "/worker.js":
                self._bytes(Path(__file__).with_name("worker.js").read_bytes(), "text/javascript")
                return
        if not self._browser_route():
            raise Problem(404, "Unknown endpoint")

    def _soulseek(self):
        worker = self.server.soulseek
        if worker is None:
            raise Problem(503, "Soulseek is not configured on this hub.")
        path = self.path.removeprefix("/soulseek/")
        if self.command == "GET":
            if path == "status":
                result = worker.status()
                completed = [
                    row
                    for row in result["downloads"]
                    if row["finished"] and row["state"] == "Completed, Succeeded"
                ]
                if completed:
                    receipts = self.server.staging.transfer_receipts()
                    for row in completed:
                        row["receipt"] = receipts.get(row["id"])
                return self._json(result)
            if path.startswith("results/"):
                return self._json(worker.results(path.removeprefix("results/")))
            raise Problem(404, "Unknown endpoint")
        if self.command != "POST" or self.headers.get_all("X-libsync") != ["1"]:
            raise Problem(403, "Start from the library.")
        size = self._length()
        if size > 4096:
            raise ValueError
        body = json.loads(self.rfile.read(size), object_pairs_hook=_unique)
        if not isinstance(body, dict):
            raise ValueError
        if path == "search":
            return self._json(worker.search(body.get("query")), 202)
        if path == "download":
            uri = body.get("spotify")
            if uri is not None and (
                not isinstance(uri, str) or not re.fullmatch(r"spotify:track:[A-Za-z0-9]{22}", uri)
            ):
                raise ValueError
            result = worker.download(body.get("id"), body.get("key"), identify=bool(uri))
            if uri:
                result["matchSaved"] = self.server.staging.remember_source(
                    result.pop("transfer", None), uri
                )
            return self._json(result, 202)
        if path == "cancel":
            return self._json(worker.cancel(body.get("id")))
        raise Problem(404, "Unknown endpoint")

    def _spotify(self):
        client = self.server.spotify
        path, _, query = self.path.partition("?")
        cookie_name = "__Host-libsync-spotify"
        if self.command == "GET" and path == "/spotify/callback":
            params = parse_qs(query, max_num_fields=8)
            cookie = SimpleCookie(self.headers.get("Cookie", ""))
            client.authorize(
                params.get("state", [""])[0],
                cookie[cookie_name].value if cookie_name in cookie else "",
                params.get("code", [""])[0],
            )
            self._headers(
                303,
                0,
                "text/plain",
                {
                    "Location": "/#spotify",
                    "Referrer-Policy": "no-referrer",
                    "Set-Cookie": f"{cookie_name}=; Max-Age=0; Secure; HttpOnly; Path=/; SameSite=Lax",
                },
            )
            return
        if self.command == "GET" and path in ("/spotify/status", "/spotify/results"):
            result = client.status(results=path.endswith("/results"))
            if result.get("rows"):
                staged = self.server.staging.matches()
                for row in result["rows"]:
                    if row["uri"] in staged:
                        row["staged"] = staged[row["uri"]]
            self._json(result)
            return
        if self.command != "POST" or self.headers.get_all("X-libsync") != ["1"]:
            raise Problem(403, "Start from the library.")
        size = self._length()
        if size > 65536:
            raise ValueError
        body = json.loads(self.rfile.read(size), object_pairs_hook=_unique)
        if not isinstance(body, dict):
            raise ValueError
        if path == "/spotify/connect":
            url, cookie = client.begin()
            self._json(
                {"url": url},
                extra={
                    "Set-Cookie": f"{cookie_name}={cookie}; Max-Age=600; Secure; HttpOnly; Path=/; SameSite=Lax"
                },
            )
        elif path == "/spotify/disconnect":
            client.disconnect()
            self._json({})
        elif path == "/spotify/sync":
            self._json(
                client.start(
                    body.get("selected"), body.get("pilot"), expected=body.get("expected")
                ),
                202,
            )
        else:
            raise Problem(404, "Unknown endpoint")


def browser_server(hub, host, owner, address=("127.0.0.1", 0), *, spotify_id="", soulseek=None):
    if not host.strip() or not owner.strip():
        raise ValueError("Configure a trusted browser origin and owner")
    bundle()
    server = ThreadingHTTPServer(address, Browser)
    server.hub = hub
    server.spotify = Spotify(hub, host, spotify_id)
    server.soulseek = soulseek
    server.staging = Staging(hub)
    server.autofill = AutoFill(server.staging, server.spotify)
    server.host = host
    server.owner = owner
    server.index = None
    server.index_lock = threading.Lock()
    return server


if __name__ == "__main__":
    hub = Hub(Path("/data"), os.environ["LIBSYNC_DSN"])
    hub.require_writable()
    with serve(hub, os.environ["LIBSYNC_HUB_TOKEN"], ("0.0.0.0", 8787)) as api:
        if host := os.getenv("LIBSYNC_WEB_HOST"):
            key_file = os.getenv("LIBSYNC_SOULSEEK_KEY_FILE")
            with browser_server(
                hub,
                host,
                os.environ["LIBSYNC_WEB_OWNER"],
                ("0.0.0.0", 8790),
                spotify_id=os.getenv("LIBSYNC_SPOTIFY_CLIENT_ID", ""),
                soulseek=Soulseek(Path(key_file).read_text().strip()) if key_file else None,
            ) as site:
                threading.Thread(
                    target=site.spotify.cleanup, args=(threading.Event(),), daemon=True
                ).start()
                inbox = os.getenv("LIBSYNC_INBOX")
                threading.Thread(
                    target=site.staging.run,
                    args=(threading.Event(), site.soulseek, Path(inbox) if inbox else None),
                    daemon=True,
                ).start()
                threading.Thread(target=site.serve_forever, daemon=True).start()
                api.serve_forever()
        else:
            api.serve_forever()
