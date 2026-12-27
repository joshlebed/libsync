"""Small owner-only adapter to the private slskd worker. No catalog or audio writes."""

import hashlib
import http.client
import json
import threading
import time
from pathlib import PureWindowsPath
from urllib.parse import quote
from uuid import UUID

from libsync.hub import Problem

AUDIO = {".mp3", ".flac", ".wav", ".aiff", ".aif", ".m4a", ".aac", ".ogg", ".opus", ".alac"}
POSITION_INTERVAL = 60
POSITION_CONCURRENCY = 2


def identifier(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError
    return value


def remote_user(value):
    if not isinstance(value, str) or value in ("", ".", "..") or any(c in value for c in "/\\\0"):
        raise ValueError
    return quote(value, safe="")


def queue_count(value):
    return value if type(value) is int and value >= 0 else None


def offers(search):
    # The browser gets an opaque selector. Resolve it against the actual results
    # again before enqueueing. A client can never supply its own filename or size.
    seen = set()
    for response in search.get("responses", []):
        user = response["username"]
        try:
            remote_user(user)
        except ValueError:
            continue
        for field in ("files", "lockedFiles"):
            for file in response.get(field) or []:
                path, size = file["filename"], file["size"]
                source = PureWindowsPath(path)
                if (
                    source.suffix.lower() not in AUDIO
                    or ".." in source.parts
                    or any(ord(c) < 32 for c in path)
                    or not 0 < size <= 1024**3
                ):
                    continue
                token = hashlib.sha256(json.dumps([user, path, size]).encode()).hexdigest()
                if token in seen:
                    continue
                seen.add(token)
                yield {
                    "key": token,
                    "user": user,
                    "filename": path,
                    "name": source.name,
                    "size": size,
                    "bitrate": file.get("bitRate") or 0,
                    "length": file.get("length") or 0,
                    "locked": field == "lockedFiles" or bool(file.get("isLocked")),
                    "free": bool(response.get("hasFreeUploadSlot")),
                    "speed": response.get("uploadSpeed") or 0,
                    "queue": queue_count(response.get("queueLength")),
                }


class Soulseek:
    def __init__(self, key):
        self.key = key
        self.lock = threading.Lock()
        self.last_search = None
        self.position_lock = threading.Lock()
        self.checking = set()
        self.positions = {}

    def request(self, path, body=None, method=None):
        connection = http.client.HTTPConnection("soulseek", 5030, timeout=12)
        try:
            connection.request(
                method or ("GET" if body is None else "POST"),
                "/api/v0/" + path,
                body=json.dumps(body) if body is not None else None,
                headers={"X-API-Key": self.key, "Content-Type": "application/json"},
            )
            response = connection.getresponse()
            if response.status == 404:
                raise Problem(404, "This result has expired. Search again.")
            if response.status == 429:
                raise Problem(429, "Soulseek is busy. Wait a few seconds and retry.")
            if not 200 <= response.status < 300:
                raise Problem(502, "Soulseek could not complete the request. Check the connection.")
            raw = response.read(32 * 1024**2 + 1)
            if len(raw) > 32 * 1024**2:
                raise Problem(413, "Too many results. Narrow your search.")
            return json.loads(raw) if raw else {}
        except (OSError, http.client.HTTPException, ValueError):
            raise Problem(503, "Soulseek is unavailable. Try again shortly.") from None
        finally:
            connection.close()

    def status(self):
        state = self.request("application")["server"]
        history = sorted(self.request("searches"), key=lambda s: s["startedAt"], reverse=True)
        downloads = self.transfers()
        if state.get("isLoggedIn"):
            self._refresh_positions(downloads)
        return {
            "online": bool(state.get("isLoggedIn")),
            "recent": [{"id": row["id"], "query": row["searchText"]} for row in history[:20]],
            "downloads": downloads,
        }

    def _refresh_positions(self, downloads):
        # slskd stores the last known position, but only asks the peer on demand.
        # Share those slow requests across tabs without blocking the status response.
        queued = {
            row["id"]: row
            for row in downloads
            if row["state"] == "Queued, Remotely" and not row["finished"]
        }
        with self.position_lock:
            for tid in self.positions.keys() - queued.keys():
                del self.positions[tid]
            now = time.monotonic()
            for tid in sorted(queued, key=lambda key: self.positions.get(key, (0, None))[0]):
                row = queued[tid]
                due, position = self.positions.get(tid, (0, None))
                if (
                    due <= now
                    and tid not in self.checking
                    and len(self.checking) < POSITION_CONCURRENCY
                ):
                    self.checking.add(tid)
                    threading.Thread(
                        target=self._position, args=(tid, row["user"]), daemon=True
                    ).start()
                if position is not None:
                    row["queue"] = position
                row["checking"] = tid in self.checking or not due
                row["confirmed"] = position is not None and due > now

    def _position(self, tid, user):
        position = None
        try:
            path = f"transfers/downloads/{remote_user(user)}/{identifier(tid)}/position"
            position = queue_count(self.request(path))
        except (Problem, ValueError):
            # An offline peer or a cancelled transfer must not hide other transfers.
            pass
        finally:
            with self.position_lock:
                self.positions[tid] = (time.monotonic() + POSITION_INTERVAL, position)
                self.checking.discard(tid)

    def search(self, query):
        if not isinstance(query, str) or not 2 <= len(query.strip()) <= 300:
            raise Problem(400, "Enter a search between 2 and 300 characters.")
        query = " ".join(query.split())
        with self.lock:
            now = time.monotonic()
            if self.last_search:
                sent, text, search_id = self.last_search
                if now - sent < 6.5:
                    if text == query:
                        return {"id": search_id}
                    raise Problem(429, "Wait a few seconds before starting another search.")
            # slskd passes this to the client in milliseconds since the last response.
            result = self.request(
                "searches", {"searchText": query, "fileLimit": 10000, "searchTimeout": 5000}
            )
            search_id = identifier(result["id"])
            self.last_search = now, query, search_id
            return {"id": search_id}

    def results(self, search_id):
        search = self.request(f"searches/{identifier(search_id)}?includeResponses=true")
        if "Errored" in search.get("state", ""):
            raise Problem(502, "Search failed. Check the connection and try again.")
        return {
            "complete": bool(search["isComplete"]),
            "received": search.get("fileCount", 0) + search.get("lockedFileCount", 0),
            "query": search["searchText"],
            "files": list(offers(search)),
        }

    def transfers(self):
        items = []
        for peer in self.request("transfers/downloads"):
            for folder in peer["directories"]:
                for file in folder["files"]:
                    items.append(
                        {
                            "id": file["id"],
                            "user": peer["username"],
                            "name": PureWindowsPath(file["filename"]).name,
                            "size": file["size"],
                            "bytes": file.get("bytesTransferred", 0),
                            "speed": file.get("averageSpeed", 0),
                            "queue": queue_count(file.get("placeInQueue"))
                            if file["state"] == "Queued, Remotely" and not file.get("endedAt")
                            else None,
                            "state": file["state"],
                            "requested": file["requestedAt"],
                            "finished": bool(file.get("endedAt")),
                        }
                    )
        return sorted(items, key=lambda item: item["requested"], reverse=True)

    def download(self, search_id, choice, *, identify=False):
        with self.lock:
            files = self.results(search_id)["files"]
            item = next((row for row in files if row["key"] == choice), None)
            if not item or item["locked"]:
                raise Problem(409, "Choose an available file from the search results.")
            before = self.transfers()
            for prior in before:
                if prior["name"].casefold() == item["name"].casefold() and (
                    not prior["finished"] or "Succeeded" in prior["state"]
                ):
                    raise Problem(409, "That filename is already queued or downloaded.")
            response = self.request(
                "transfers/downloads/" + remote_user(item["user"]),
                [{"filename": item["filename"], "size": item["size"]}],
            )
            if not response.get("enqueued"):
                raise Problem(
                    409, "This file could not be queued. Check Downloads or try another source."
                )
            result = {"queued": True}
            if not identify:
                return result
            # Prefer the worker's receipt. If none is returned, require one new exact match.
            known = {t["id"] for t in before}
            enqueued = response["enqueued"]
            if isinstance(enqueued, list) and len(enqueued) == 1 and isinstance(enqueued[0], dict):
                entry = enqueued[0]
                if (
                    isinstance(entry.get("id"), str)
                    and entry["id"] not in known
                    and entry.get("filename") == item["filename"]
                    and entry.get("size") == item["size"]
                ):
                    result["transfer"] = entry["id"]
                    return result
            try:
                new = [
                    t["id"]
                    for t in self.transfers()
                    if t["id"] not in known
                    and t["name"] == item["name"]
                    and t["size"] == item["size"]
                    and t["user"] == item["user"]
                ]
                if len(new) == 1:
                    result["transfer"] = new[0]
            except (Problem, ValueError, KeyError, TypeError):
                pass  # The enqueue succeeded. A missing hint is safe to choose manually.
            return result

    def cancel(self, transfer_id):
        with self.lock:
            tid = identifier(transfer_id)
            transfer = next((row for row in self.transfers() if row["id"] == tid), None)
            if not transfer or transfer["finished"]:
                raise Problem(409, "This transfer is no longer active.")
            user = remote_user(transfer["user"])
            self.request(f"transfers/downloads/{user}/{tid}", method="DELETE")
            return {"cancelled": True}
