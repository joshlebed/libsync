"""On-demand laptop review via a loopback browser or the terminal."""

import argparse
import contextlib
import json
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests

from libsync.client import Client, initialize
from libsync.exchange import MAX_XML, local_playlist
from libsync.media import Media, chunks
from libsync.native import Native
from libsync.observation import capture
from libsync.shell import state_page

ERRORS = (OSError, ValueError, requests.RequestException)


class Handler(BaseHTTPRequestHandler):
    def respond(self, code, body, html=False, *, panel=False):
        data = body if html else json.dumps(body).encode()
        self.send_response(code)
        self.send_header(
            "Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8"
        )
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "connect-src 'self'; img-src 'self' data:; media-src 'self'; base-uri 'none'; "
            "form-action 'none'; frame-ancestors " + ("'self'" if panel else "'none'"),
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def audio(self, code, mime, size, interval, stream):
        self.streaming = True
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if interval:
            self.send_header("Content-Range", interval)
        self.end_headers()
        for chunk in chunks(stream, size):
            self.wfile.write(chunk)

    def dispatch(self):
        host = f"127.0.0.1:{self.server.server_port}"
        client = self.server.client
        if (
            self.headers.get("Host") != host
            or self.headers.get("Origin", "http://" + host) != "http://" + host
        ):
            return self.respond(403, {"error": "Open the local URL"})
        if self.command == "GET":
            if self.path == "/api/device" and hasattr(self.server, "connected"):
                data = client.read()
                return self.respond(
                    200,
                    {
                        "device": data["device"],
                        "revision": (data["state"] or {}).get("revision"),
                        "pending": bool(data["pending"]),
                        "online": self.server.connected.is_set(),
                        **client.file_hint(data),
                    },
                )
            if self.path == "/library-state":
                return self.respond(200, state_page(local=True), True, panel=True)
            if self.path == "/observations":
                return self.respond(200, client.request("GET", "/observations").json())
            if self.path == "/rekordbox":
                return self.respond(
                    200, Path(__file__).with_name("rekordbox.html").read_bytes(), True, panel=True
                )
            if self.path in ("/", "/sync"):
                return self.respond(
                    200, Path(__file__).with_name("desk.html").read_bytes(), True, panel=True
                )
            if match := re.fullmatch(r"/cover/([a-f0-9]{32})", self.path):
                data = self.server.media.cover(match[1])
                if not data:
                    return self.respond(404, {"error": "Cover unavailable"})
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "private, max-age=300")
                self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                self.end_headers()
                return self.wfile.write(data)
            if match := re.fullmatch(r"/audio/([a-f0-9]{32})", self.path):
                return self.server.media.play(self, match[1])
            if self.path == "/api/status":
                return self.respond(200, client.status(check_files=True))
        elif self.command == "POST":
            if self.path.startswith("/api/rekordbox") or self.path in (
                "/api/playlist",
                "/api/observations",
                "/reconcile",
            ):
                if (
                    self.headers.get_all("Host") != [host]
                    or self.headers.get_all("Origin") != ["http://" + host]
                    or self.headers.get_all("X-libsync") != ["1"]
                    or "Transfer-Encoding" in self.headers
                    or len(self.headers.get_all("Content-Length", [])) != 1
                ):
                    return self.respond(403, {"error": "Use Sync on this Mac"})
                if self.path == "/api/observations":
                    size = int(self.headers["Content-Length"])
                    if not 0 <= size <= MAX_XML:
                        raise ValueError("Choose a collection XML up to 64 MB.")
                    raw = self.rfile.read(size)
                    if len(raw) != size:
                        raise ValueError("Incomplete upload")
                    return self.respond(200, capture(client, raw))
                if self.path in ("/api/rekordbox/export", "/api/rekordbox/inspect"):
                    size = int(self.headers["Content-Length"])
                    if not 0 < size <= MAX_XML:
                        raise ValueError("Choose an XML export up to 64 MB.")
                    raw = self.rfile.read(size)
                    if len(raw) != size:
                        raise ValueError("Incomplete XML upload")
                    result = self.server.native.observe(raw)
                    if self.path.endswith("/inspect"):
                        result["snapshot"] = capture(client, raw)
                    return self.respond(200, result)
            if (
                self.headers.get("X-libsync") != "1"
                or self.headers.get_content_type() != "application/json"
            ):
                return self.respond(403, {"error": "Use the local review page"})
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4 * 1024 * 1024:
                raise ValueError("Invalid request size")
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            if self.path == "/reconcile":
                if size > 1024**2:
                    raise ValueError("Review up to 100 fields")
                result = client.request("POST", "/reconcile", headers={"X-libsync": "1"}, json=body)
                return self.respond(200, result.json())
            if self.path == "/api/rekordbox":
                result = self.server.native.action(body)
                if body.get("action") == "status" and self.server.web_origin:
                    result["staging"] = self.server.web_origin + "/#staging"
                return self.respond(200, result)
            if self.path == "/api/playlist":
                with client.locked():
                    data = client.read()
                    if data["pending"]:
                        raise ValueError("Finish the pending sync before exporting.")
                    client._check_folder(data)
                    current = client.request("GET", "/catalog").json()
                    if body.get("revision") != current["revision"]:
                        raise ValueError("The library changed. Reload before exporting.")
                    result = local_playlist(current, client.music, body.get("parts"))
                return self.respond(200, result)
            if self.path == "/api/library":
                return self.respond(200, self.server.media.browse())
            if self.path == "/api/preview":
                return self.respond(200, client.preview(media=self.server.media))
            if self.path == "/api/resume":
                return self.respond(200, client.resume())
            if (
                self.path == "/api/apply"
                and isinstance(body.get("decisions"), dict)
                and all(isinstance(v, str) for v in body["decisions"].values())
            ):
                return self.respond(200, client.apply(body.get("token"), body["decisions"]))
        return self.respond(404, {"error": "Unknown action"})

    def do_GET(self):
        try:
            self.dispatch()
        except ERRORS as exc:
            if getattr(self, "streaming", False):
                self.close_connection = True
            else:
                self.respond(409, {"error": str(exc)})

    do_POST = do_GET

    def log_message(self, *args):
        pass


def serve(client, port=0, *, web_origin=None):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    configure(server, client, web_origin)
    return server


def configure(server, client, web_origin):
    server.client = client
    server.native = Native(client)
    server.web_origin = web_origin
    server.media = Media(client)


def interactive(client):
    preview = client.preview()
    decisions = {}
    print(f"Revision {preview['revision']} · {preview['tracks']} local tracks")
    for row in preview["items"]:
        print(row["name"], row["detail"])
        choice = row["default"]
        if not choice:
            for option in row["choices"]:
                print(option["value"], option["label"])
            choice = input("Choose a side or press Return to cancel: ").strip()
            if not choice:
                return
        decisions[row["id"]] = choice
    if input("Type sync to apply this review and refresh recovery data: ") == "sync":
        return client.apply(preview["token"], decisions)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="libsync library", description=__doc__)
    parser.add_argument("workspace", type=Path)
    commands = parser.add_subparsers(dest="action", required=True)
    init = commands.add_parser("init")
    init.add_argument("--device", required=True)
    init.add_argument("--hub-port", type=int, default=8787)
    commands.add_parser("web").add_argument("--port", type=int, default=0)
    for cmd in ("status", "preview", "sync", "resume", "tracks"):
        commands.add_parser(cmd)
    tag = commands.add_parser("tag")
    tag.add_argument("id")
    tag.add_argument("field")
    tag.add_argument("value", nargs="?")
    restore = commands.add_parser("restore")
    restore.add_argument("revision", type=int)
    restore.add_argument("--track")
    args = parser.parse_args(argv)
    try:
        if args.action == "init":
            initialize(args.workspace, args.device, args.hub_port)
            return
        client = Client(args.workspace, os.environ.get("LIBSYNC_HUB_TOKEN", ""))
        if args.action == "web":
            with contextlib.closing(serve(client, args.port)) as server:
                print(f"http://127.0.0.1:{server.server_port}/", flush=True)
                server.serve_forever()
            return
        if args.action == "restore":
            if (
                input(
                    f"Restore {args.track or 'the entire catalog'} to revision {args.revision}? Type restore: "
                )
                != "restore"
            ):
                return
            result = client.restore(args.revision, args.track)
        elif args.action == "tracks":
            result = client.read()["state"]
        elif args.action == "tag":
            result = client.tag(args.id, args.field, args.value)
        elif args.action == "sync":
            result = interactive(client)
        else:
            result = getattr(client, args.action)()
        if result is not None:
            print(json.dumps(result, indent=2))
    except ERRORS as exc:
        parser.error(str(exc))
    except (KeyboardInterrupt, EOFError):
        sys.exit("Cancelled. Check status before continuing.")


if __name__ == "__main__":
    main()
