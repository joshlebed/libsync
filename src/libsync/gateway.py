"""Relay only the hosted browser features that require the private HTTPS identity.

Never forward credentials, redirects, executable content or OAuth cookies. The
desktop serves its own installed UI. Spotify sign-in lives on the HTTPS origin.
"""

import http.client
import re
from urllib.parse import urlsplit

from libsync.media import chunks

READ = re.compile(
    r"/(?:stage/(?:count|status|(?:play|front|replacement)/[0-9a-f]{64}|proposed/[0-9a-f]{40}/[0-9a-f]{64})"
    r"|spotify/(?:status|results)|soulseek/(?:status|results/[0-9a-f-]{36}))"
)
WRITE = re.compile(
    r"/(?:stage/(?:upload|art|suggest|enrich|fill|undo-fill|draft|action|preview|outcome|commit|filing|file|lookup|fetch)"
    r"|spotify/(?:disconnect|sync)|soulseek/(?:search|download|cancel))"
)


def relay(handler):
    origin = handler.server.web_origin
    path, _, query = handler.path.partition("?")
    post = handler.command == "POST"
    if (
        not origin
        or not (WRITE if post else READ).fullmatch(path)
        or (
            query
            and path not in ("/stage/upload", "/stage/art")
            and not re.fullmatch(r"v=[0-9]+", query)
        )
    ):
        return handler.respond(404, {"error": "Unknown library action"})
    headers = {"Origin": origin, "Accept-Encoding": "gzip"}
    body = None
    if post:
        size = int(handler.headers["Content-Length"])
        limit = {"/stage/upload": 2 * 1024**3, "/stage/art": 12 * 1024**2}.get(path, 2 * 1024**2)
        if not 0 < size <= limit:
            return handler.respond(413, {"error": "Check the upload size"})
        headers.update({"Content-Length": str(size), "X-libsync": "1"})
        headers["Content-Type"] = handler.headers.get_content_type()
        body = chunks(handler.rfile, size)
    elif "Range" in handler.headers:
        headers["Range"] = handler.headers["Range"]
    conn = http.client.HTTPSConnection(urlsplit(origin).netloc, timeout=120)
    try:
        conn.request(handler.command, handler.path, body=body, headers=headers)
        with conn.getresponse() as result:
            if result.status not in (204, 416) and result.headers.get_content_type() not in (
                "application/json",
                "audio/mpeg",
                "image/jpeg",
            ):
                return handler.respond(502, {"error": "Unexpected library response"})
            if 300 <= result.status < 400:
                return handler.respond(502, {"error": "Check the library connection"})
            handler.streaming = True
            handler.send_response(result.status)
            for key in (
                "Content-Type",
                "Content-Length",
                "Content-Encoding",
                "Content-Range",
                "Accept-Ranges",
            ):
                if key in result.headers:
                    handler.send_header(key, result.headers[key])
            handler.send_header("Cache-Control", "no-store")
            handler.send_header("X-Content-Type-Options", "nosniff")
            handler.send_header(
                "Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"
            )
            handler.end_headers()
            if handler.command != "HEAD":
                while chunk := result.read(131072):
                    handler.wfile.write(chunk)
    except (OSError, http.client.HTTPException):
        if getattr(handler, "streaming", False):
            handler.close_connection = True
        else:
            handler.respond(502, {"error": "Check the connection to the private library"})
    finally:
        conn.close()
