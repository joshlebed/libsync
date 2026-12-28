"""Receipt queries. Callers supply the transaction for cross-table consistency."""

import json

from libsync.drafts import encode
from libsync.hub import DIGEST, Problem
from libsync.schema import field


class IntakeStore:
    def __init__(self, hub):
        self.hub = hub
        self.state = field(bool(hub.dsn), "state")
        self.arrival = field(bool(hub.dsn), "at")

    def rows(self, db, ids=None, *, lock=False):
        query = "SELECT id,payload FROM libsync_intake WHERE hub=?"
        args = [self.hub.id]
        if ids is not None:
            if not ids:
                return {}
            if any(not isinstance(k, str) or not DIGEST.fullmatch(k) for k in ids):
                raise ValueError("Invalid receipt ID")
            query += " AND id IN (" + ",".join("?" for _ in ids) + ")"
            args.extend(ids)
        if lock and self.hub.dsn:
            query += " ORDER BY id FOR UPDATE"
        return {k: json.loads(raw) for k, raw in self.hub.sql(db, query, *args)}

    def next_waiting(self, db):
        query = f"SELECT payload FROM libsync_intake WHERE hub=? AND {self.state}='waiting' ORDER BY {self.arrival},id LIMIT 1"
        row = self.hub.sql(db, query, self.hub.id).fetchone()
        return json.loads(row[0]) if row else None

    def count(self, db, managed):
        query = f"SELECT COUNT(*) FROM libsync_intake WHERE hub=? AND {self.state} IN ('review','error','waiting')"
        args = [self.hub.id]
        if managed:
            # A pre-atomic admission can have a lagging intake row.
            if self.hub.dsn:
                query += " AND id <> ALL(?::text[])"
                args.append(list(managed))
            else:
                query += " AND id NOT IN (SELECT value FROM json_each(?))"
                args.append(json.dumps(list(managed)))
        return self.hub.sql(db, query, *args).fetchone()[0]

    def links(self, db):
        uri = field(bool(self.hub.dsn), "draft.spotify")
        query = f"SELECT {uri},id FROM libsync_intake WHERE hub=? AND {self.state}='review'"
        return {
            url: key
            for url, key in self.hub.sql(db, query, self.hub.id)
            if url and url.startswith("spotify:track:")
        }

    def transfers(self, db):
        primary = field(bool(self.hub.dsn), "transfer")
        aliases = field(bool(self.hub.dsn), "aliases")
        query = f"SELECT id,{self.state},{primary},{aliases} FROM libsync_intake WHERE hub=?"
        return {
            transfer: {"id": key, "state": state}
            for key, state, first, others in self.hub.sql(db, query, self.hub.id)
            for transfer in (first, *(json.loads(others) if others else ()))
            if transfer
        }

    def donors(self, db, rows):
        batches = sorted({r["batch"] for r in rows.values() if r.get("batch")})
        if not batches:
            return {}
        group = field(bool(self.hub.dsn), "batch")
        marks = ",".join("?" for _ in batches)
        query = f"SELECT id,payload FROM libsync_intake WHERE hub=? AND {self.state}='review' AND {group} IN ({marks})"
        return {
            key: json.loads(raw)
            for key, raw in self.hub.sql(db, query, self.hub.id, *batches)
            if key not in rows
        }

    def save(self, db, updated, *, new):
        if new:
            sql = "INSERT INTO libsync_intake (payload,hub,id) VALUES(?,?,?) ON CONFLICT DO NOTHING"
        else:
            sql = "UPDATE libsync_intake SET payload=? WHERE hub=? AND id=?"
        if self.hub.sql(db, sql, encode(updated), self.hub.id, updated["id"]).rowcount != 1:
            raise Problem(409, "Intake changed. Refresh staging.")

    def remember(self, transfer, uri, now, cutoff):
        insert = """INSERT INTO libsync_transfer_hints VALUES(?,?,?,?)
                    ON CONFLICT(hub,transfer) DO NOTHING"""
        prune = "DELETE FROM libsync_transfer_hints WHERE hub=? AND created<?"
        with self.hub._db() as db:
            self.hub.sql(db, prune, self.hub.id, cutoff)
            return self.hub.sql(db, insert, self.hub.id, transfer, uri, now).rowcount == 1

    def hints(self, db, cutoff):
        query = "SELECT transfer,spotify FROM libsync_transfer_hints WHERE hub=? AND created>=?"
        return dict(self.hub.sql(db, query, self.hub.id, cutoff))
