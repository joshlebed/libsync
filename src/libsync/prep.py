"""One publisher for observed Rekordbox prep. Only the authenticated sync API can publish."""

import hashlib
import json
from datetime import UTC, datetime

from libsync import performance
from libsync.exchange import INBOX, playlist_key
from libsync.hub import DIGEST, Problem


def fingerprint(cues, tempo):
    return hashlib.sha256(json.dumps([cues, tempo], sort_keys=True).encode()).hexdigest()


def track_digest(track):
    """Bind a receipt to this catalog entry, independent of edits to other tracks."""
    return hashlib.sha256(json.dumps(track, sort_keys=True).encode()).hexdigest()


def receipt_current(receipt, track, revision):
    if "trackDigest" not in receipt:  # Before per-track receipts, require the original revision.
        return receipt["revision"] == revision
    return receipt["trackDigest"] == track_digest(track)


def same_observation(left, right):
    return all(
        left[key] == right[key] for key in ("id", "sha256", "preparation", "fields", "playlists")
    )


def _validate(row, track):
    tags = track["tags"]
    if not tags.get("receipt") or row["sha256"] != track["sha256"]:
        raise ValueError("Approved audio changed")
    if not DIGEST.fullmatch(row["xml"]) or not row["id"] or not row["id"].isdigit():
        raise ValueError("Expected a native XML observation")
    if row["preparation"] != fingerprint(row["cues"], row["tempo"]):
        raise ValueError("Invalid prep fingerprint")
    known = {playlist_key(p) for p in row["playlists"]}
    desired = {playlist_key(p) for p in json.loads(tags["filing"])}
    if desired - known or (playlist_key(INBOX) in known - desired):
        raise ValueError("Check native playlists first")
    for field in ("artist", "title"):
        if row["fields"][field] != tags[field]:
            raise ValueError("Native metadata differs")


class Prep:
    def __init__(self, hub):
        self.hub = hub

    def _latest(self, db):
        sql = "SELECT payload FROM libsync_prep WHERE hub=? ORDER BY generation DESC LIMIT 1"
        row = db.execute(sql.replace("?", "%s") if self.hub.dsn else sql, (self.hub.id,)).fetchone()
        if row:
            return json.loads(row[0])
        return dict(generation=0, active="", offered="", devices={}, published={})

    def status(self):
        with self.hub._db() as db:
            return self._latest(db)

    def apply(self, payload):
        try:
            return self._apply(payload)
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError("Invalid preparation data") from exc

    def _apply(self, body):
        action = body["action"]
        device = body["device"]
        if not isinstance(device, str) or not device.strip() or len(device) > 64:
            raise ValueError
        with self.hub.write() as db:
            status = self._latest(db)
            state = self.hub._state(db)
            if (
                body["hub"] != state["hub"]
                or body["revision"] != state["revision"]
                or body["generation"] != status["generation"]
            ):
                raise Problem(409, "The catalog or active Mac changed")
            active = status["active"]
            pending = status["offered"]
            now = datetime.now(UTC).isoformat()
            if action == "claim" and not active and not pending:
                status["active"] = device
            elif action == "cancel" and pending == device:
                status.update(active=device, offered="")
            elif action == "offer" and active == device and not pending:
                if not status["published"] or not body.get("checkpoint"):
                    raise ValueError("Verify an export and save a native backup first")
                if not DIGEST.fullmatch(body["checkpoint"]):
                    raise ValueError
                for uid, entry in status["published"].items():
                    _validate(entry, state["tracks"][uid])
                    if (
                        entry["device"] != device
                        or entry["xml"] != body["checkpoint"]
                        or entry["revision"] != state["revision"]
                    ):
                        raise ValueError("Verify a single fresh native export for handoff")
                status.update(active="", offered=device)
            elif action == "trial" and active == device and not pending:
                uid = body["uid"]
                track = state["tracks"][uid]
                receipt = status["devices"][device][uid]
                _validate(receipt, track)
                if (
                    receipt != status["published"][uid]
                    or not receipt_current(receipt, track, state["revision"])
                    or track["tags"]["prep"] != "filed"
                    or not receipt.get("trackDigest")
                ):
                    raise ValueError("File and verify the current track first")
                performance.record(status, device, uid, receipt, body, now)
            elif action == "check" and active == device and not pending:
                uid = body["uid"]
                track = state["tracks"][uid]
                receipt = status["devices"][device][uid]
                _validate(receipt, track)
                if (
                    not receipt_current(receipt, track, state["revision"])
                    or track["tags"]["prep"] != "filed"
                ):
                    raise ValueError("File the track and verify the current native export first")
                checks = body["checks"]
                required = {"metadata", "spotify", "grid", "marks", "listen", "players"}
                if set(checks) != required or not all(value is True for value in checks.values()):
                    raise ValueError("Review the complete checklist")
                receipt["signoff"] = now
                status["published"][uid] = receipt
            elif action in ("verify", "accept"):
                if action == "verify" and (active != device or pending):
                    raise Problem(409, "Claim this Mac first")
                if action == "accept" and (not pending or pending == device or active):
                    raise Problem(409, "No incoming handoff")
                rows = body["tracks"]
                if not isinstance(rows, dict) or not rows:
                    raise ValueError
                old = status["devices"].get(device, {})
                if action == "accept" and (
                    status["published"].keys() - rows.keys() or not body.get("nativeChecked")
                ):
                    raise ValueError("Verify all previously published tracks and native-only data")
                for uid, row in rows.items():
                    _validate(row, state["tracks"][uid])
                    previous = status["published"].get(uid)
                    if (
                        action == "accept"
                        and previous
                        and previous["preparation"] != row["preparation"]
                    ):
                        raise Problem(
                            409, "Preparation differs. Keep both copies for reconciliation."
                        )
                    if uid in old and old[uid]["id"] != row["id"]:
                        raise Problem(409, "Native track identity changed")
                    row.pop("signoff", None)
                    if (
                        action == "verify"
                        and uid in old
                        and old[uid].get("signoff")
                        and receipt_current(old[uid], state["tracks"][uid], state["revision"])
                        and same_observation(old[uid], row)
                    ):
                        row["signoff"] = old[uid]["signoff"]
                    row.update(
                        at=now,
                        device=device,
                        revision=state["revision"],
                        trackDigest=track_digest(state["tracks"][uid]),
                    )
                if action == "accept":
                    status.get("trials", {}).pop(device, None)
                status["devices"][device] = {**old, **rows}
                status["published"].update(rows)
                status.update(active=device, offered="")
            elif action == "release" and active == device and not status["published"]:
                status["active"] = ""
            else:
                raise Problem(409, "This Mac cannot publish until handoff is complete")
            status.update(at=now, generation=status["generation"] + 1, action=action)
            sql = "INSERT INTO libsync_prep VALUES(?,?,?)"
            db.execute(
                sql.replace("?", "%s") if self.hub.dsn else sql,
                (self.hub.id, status["generation"], json.dumps(status)),
            )
            return status
