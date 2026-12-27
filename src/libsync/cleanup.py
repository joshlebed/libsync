"""Narrow lossless cleanup. Only explicit, recent Mac confirmations become jobs."""

import json
import os
import stat
import time
from pathlib import Path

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

    def request(self, data):
        try:
            with self.hub._db() as db:
                self.hub._lock(db)
                self._approved(db, data)
                self.sql(
                    db,
                    """INSERT INTO libsync_cleanup VALUES (?,?,'pending',?)
                    ON CONFLICT(hub,uid) DO UPDATE SET request=excluded.request,status='pending'
                    WHERE libsync_cleanup.status='blocked'""",
                    data["uid"],
                    json.dumps({**data, "at": time.time()}),
                )
            return {"requested": True}
        except (KeyError, TypeError) as exc:
            raise ValueError("Invalid cleanup proof") from exc

    def process(self, inbox):
        """Hold the library revision steady and validate all files before removing any."""
        with self.hub._db() as db:
            found = self.sql(
                db, "SELECT uid FROM libsync_cleanup WHERE hub=? AND status='pending' LIMIT 1"
            ).fetchone()
        if not found:
            return False
        uid = found[0]
        with self.hub._db() as db:
            self.hub._lock(db)
            result = self.sql(
                db,
                "SELECT request FROM libsync_cleanup WHERE hub=? AND uid=? AND status='pending'",
                uid,
            ).fetchone()
            if not result:
                return False
            request = json.loads(result[0])
            try:
                if not 0 <= time.time() - request["at"] < 120:
                    raise ValueError
                row = self._approved(db, request)
                key = row["id"]
                self.hub._verify(request["sha256"])
                source = self.hub.root / "intake" / key / "original"
                paths = [source]
                if row["origin"] == "server":
                    paths.append(inbox / _name(row["name"]))
                checks = []
                for path in paths:
                    if path.parent.resolve() != path.parent or path.is_symlink():
                        raise ValueError
                    info = path.lstat()
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or digest(path) != key:
                        raise ValueError
                    checks.append((path, info))
                for path, info in checks:
                    now = path.lstat()
                    if not os.path.samestat(info, now) or now.st_ctime_ns != info.st_ctime_ns:
                        raise ValueError
                for path, info in reversed(checks):
                    if not os.path.samestat(path.lstat(), info):
                        raise ValueError
                    path.unlink()
                    _sync_dir(path.parent)
                status = "removed"
            except (ValueError, KeyError, OSError, TypeError, Problem):
                status = "blocked"
            sql = "UPDATE libsync_cleanup SET status=? WHERE hub=? AND uid=?"
            db.execute(sql.replace("?", "%s") if self.hub.dsn else sql, (status, self.hub.id, uid))
            return True


if __name__ == "__main__":
    worker = Cleanup(Hub(Path("/data"), os.environ["LIBSYNC_DSN"]))
    while True:
        if not worker.process(Path("/inbox")):
            time.sleep(5)
