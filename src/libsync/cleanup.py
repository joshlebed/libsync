"""Narrow lossless cleanup. Only explicit, recent Mac confirmations become jobs."""

import json
import os
import stat
import time
from pathlib import Path
from uuid import uuid4

from libsync.exchange import digest
from libsync.hub import DIGEST, Hub, Problem, _sync_dir
from libsync.prep import Prep
from libsync.staging import CLEANUP, _name


class Cleanup:
    def __init__(self, hub):
        self.hub = hub
        self.prep = Prep(hub)
        with hub._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS libsync_cleanup (
              hub TEXT NOT NULL,uid TEXT NOT NULL,status TEXT NOT NULL,request TEXT NOT NULL,
              PRIMARY KEY(hub,uid))""")

    def sql(self, db, sql, *args):
        return db.execute(sql.replace("?", "%s") if self.hub.dsn else sql, (self.hub.id, *args))

    def status(self):
        with self.hub._db() as db:
            return dict(
                self.sql(db, "SELECT uid,status FROM libsync_cleanup WHERE hub=?").fetchall()
            )

    def _approved(self, db, request):
        state = self.hub._state(db)
        prep = self.prep._latest(db)
        uid = request["uid"]
        device = request["device"]
        if (
            request["hub"] != self.hub.id
            or request["generation"] != prep["generation"]
            or request["revision"] != state["revision"]
            or device != prep["active"]
        ):
            raise ValueError("Stale cleanup")
        evidence = prep["published"][uid]
        t = state["tracks"][uid]
        tags = t["tags"]
        key = tags["receipt"]
        if (
            not DIGEST.fullmatch(key)
            or request["source"] != key
            or request["sha256"] != t["sha256"]
        ):
            raise ValueError("Stale source")
        record = self.sql(
            db, "SELECT payload FROM libsync_intake WHERE hub=? AND id=?", key
        ).fetchone()
        if not record:
            raise ValueError("No intake receipt")
        row = json.loads(record[0])
        name = _name(row["name"])
        if (
            row.get("uid") != uid
            or row.get("approvedSha") != t["sha256"]
            or row["state"] != "admitted"
            or tags.get("cleanup") != "after-verification"
            or not row["draft"].get("deleteSource")
            or Path(name).suffix.lower() not in CLEANUP
            or t["name"] == name
            or evidence["device"] != device
            or evidence["sha256"] != t["sha256"]
            or evidence["revision"] != state["revision"]
            or evidence["xml"] != request["xml"]
            or evidence.get("sourceReferenced", True)
            or name != request["name"]
            or any(x["sha256"] == key for x in state["tracks"].values())
        ):
            raise ValueError("Unverified cleanup")
        return row

    def ledger(self):
        with self.hub._db() as db:
            prep = self.prep._latest(db)
            state = self.hub._state(db)
            errors = {}
            for uid, track in state["tracks"].items():
                tags = track["tags"]
                key = tags.get("receipt")
                if not key or tags.get("cleanup") != "after-verification":
                    continue
                stored = self.sql(
                    db, "SELECT payload FROM libsync_intake WHERE hub=? AND id=?", key
                ).fetchone()
                r = json.loads(stored[0]) if stored else {}
                if (
                    r.get("state") != "admitted"
                    or r.get("uid") != uid
                    or r.get("approvedSha") != track["sha256"]
                    or not r.get("draft", {}).get("deleteSource")
                ):
                    errors[uid] = "Approval evidence is missing or stale. Keep the source."

            jobs = self.sql(db, "SELECT uid,status,request FROM libsync_cleanup WHERE hub=?")
            info = {uid: public_job(status, json.loads(raw)) for uid, status, raw in jobs}
            return {
                **prep,
                "cleanupIssues": errors,
                "cleanupDetails": info,
                "cleanup": {uid: job["status"] for uid, job in info.items()},
            }

    def request(self, data):
        try:
            with self.hub.write() as db:
                row = self._approved(db, data)
                prior = self.sql(
                    db,
                    "SELECT status,request FROM libsync_cleanup WHERE hub=? AND uid=?",
                    data["uid"],
                ).fetchone()
                # Construct the internal request explicitly. Never accept a target list from a client.
                request = {
                    k: data[k]
                    for k in (
                        "uid",
                        "hub",
                        "revision",
                        "generation",
                        "source",
                        "sha256",
                        "name",
                        "device",
                        "xml",
                    )
                }
                request.update(
                    at=time.time(), attempt=uuid4().hex, server=row["origin"] == "server"
                )
                if prior:
                    status, raw = prior
                    old = json.loads(raw)
                    if status == "partial":
                        if (
                            not old.get("attempt")
                            or data.get("retry") != old["attempt"]
                            or old["source"] != data["source"]
                        ):
                            raise Problem(
                                409, "Review the remaining intake copy before confirming removal."
                            )
                        request["identities"] = old["identities"]
                        request["remaining"] = old["identities"]["intake"]
                    elif status != "blocked":
                        raise Problem(409, "Removal already requested. Refresh the job status.")
                self.sql(
                    db,
                    """INSERT INTO libsync_cleanup VALUES (?,?,'pending',?)
                     ON CONFLICT(hub,uid) DO UPDATE SET request=excluded.request,status='pending'""",
                    data["uid"],
                    json.dumps(request),
                )
            return {"requested": True}
        except (ValueError, KeyError, TypeError) as exc:
            raise Problem(
                409, "Evidence changed or incomplete. Recheck the intake receipt and native export."
            ) from exc

    def _record(self, db, req, status, reason=""):
        req["reason"] = reason
        sql = "UPDATE libsync_cleanup SET status=?,request=? WHERE hub=? AND uid=?"
        db.execute(
            sql.replace("?", "%s") if self.hub.dsn else sql,
            (status, json.dumps(req), self.hub.id, req["uid"]),
        )

    def _paths(self, req, inbox):
        paths = {}
        if req["server"]:
            paths["inbox"] = inbox / _name(req["name"])
        paths["intake"] = self.hub.root / "intake" / req["source"] / "original"
        return paths

    def _inspect(self, db, req, inbox):
        if not 0 <= time.time() - req["at"] < 120:
            raise ValueError("Confirmation expired")
        row = self._approved(db, req)
        self.hub._verify(req["sha256"])
        if req["server"] != (row["origin"] == "server"):
            raise ValueError("Source changed")
        checks = {}
        for target, path in self._paths(req, inbox).items():
            if target == "inbox" and "remaining" in req:
                if not absent(path):
                    raise ValueError("Download path was reused")
                continue
            checks[target] = identity(path, req["source"])
        if "remaining" in req and checks["intake"] != req["remaining"]:
            raise ValueError("Remaining file changed")
        return checks

    def _interrupted(self, db, req, inbox):
        """Describe actual paths. Never infer who removed a file or automatically retry."""
        present = {}
        for key, path in self._paths(req, inbox).items():
            try:
                present[key] = (
                    "absent"
                    if absent(path)
                    else (
                        "unchanged"
                        if identity(path, req["source"]) == req["identities"].get(key)
                        else "changed"
                    )
                )
            except (OSError, ValueError):
                present[key] = "unknown"
        req["observed"] = present
        if present == {"inbox": "absent", "intake": "unchanged"}:
            self._record(db, req, "partial", "Download absent. Review the remaining intake copy.")
        elif all(v == "unchanged" for v in present.values()):
            self._record(db, req, "blocked", "Files retained. Verify and confirm again.")
        else:
            self._record(
                db,
                req,
                "review",
                "Interrupted removal. Inspect the recorded paths before continuing.",
            )

    def recover(self, inbox):
        """Called on worker startup. Never consume a pre-restart confirmation."""
        with self.hub.write() as db:
            jobs = self.sql(
                db,
                "SELECT status,request FROM libsync_cleanup WHERE hub=? AND status IN ('pending','checking')",
            ).fetchall()
            for status, raw in jobs:
                req = json.loads(raw)
                if status == "checking" or "remaining" in req:
                    self._interrupted(db, req, inbox)
                else:
                    self._record(db, req, "blocked", "Worker restarted. Confirm again.")

    def process(self, inbox):
        with self.hub._db() as db:
            if not self.sql(
                db, "SELECT 1 FROM libsync_cleanup WHERE hub=? AND status='pending' LIMIT 1"
            ).fetchone():
                return False
        with self.hub.write() as db:
            row = self.sql(
                db, "SELECT request FROM libsync_cleanup WHERE hub=? AND status='pending' LIMIT 1"
            ).fetchone()
            if not row:
                return False
            req = json.loads(row[0])
            try:
                req["identities"] = self._inspect(db, req, inbox)
            except (ValueError, KeyError, OSError, TypeError, Problem):
                if "remaining" in req:
                    self._interrupted(db, req, inbox)
                else:
                    self._record(
                        db,
                        req,
                        "blocked",
                        "Evidence expired or files changed. Inspect before retrying.",
                    )
                return True
            self._record(db, req, "checking")
        # The claim and identities survive even if the process dies inside the next transaction.
        with self.hub.write() as db:
            row = self.sql(
                db,
                "SELECT request FROM libsync_cleanup WHERE hub=? AND uid=? AND status='checking'",
                req["uid"],
            ).fetchone()
            if not row or json.loads(row[0])["attempt"] != req["attempt"]:
                return False
            try:
                if self._inspect(db, req, inbox) != req["identities"]:
                    raise ValueError
                paths = self._paths(req, inbox)
                for target, expected in req["identities"].items():
                    path = paths[target]
                    if identity(path) != expected or not 0 <= time.time() - req["at"] < 120:
                        raise ValueError
                    path.unlink()
                    _sync_dir(path.parent)
                self._record(db, req, "removed")
            except (ValueError, KeyError, OSError, TypeError, Problem):
                self._interrupted(db, req, inbox)
        return True


def public_job(status, req):
    return dict(
        status=status,
        reason=req.get("reason", ""),
        observed=req.get("observed", {}),
        retry=req.get("attempt") if status == "partial" else None,
    )


def absent(path):
    if path.parent.resolve(strict=True) != path.parent:
        raise ValueError
    try:
        path.lstat()
    except FileNotFoundError:
        return True
    return False


def identity(path, sha=None):
    if path.parent.resolve(strict=True) != path.parent:
        raise ValueError
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError
    if sha and digest(path) != sha:
        raise ValueError
    return [info.st_dev, info.st_ino, info.st_ctime_ns, info.st_size]


if __name__ == "__main__":
    worker = Cleanup(Hub(Path("/data"), os.environ["LIBSYNC_DSN"]))
    worker.recover(Path("/inbox"))
    while True:
        if not worker.process(Path("/inbox")):
            time.sleep(5)
