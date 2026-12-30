"""Additive hub migrations. The laptop workspace has a separate format."""

import hashlib
import json
import re

# Keep released definitions immutable, including the legacy nullable columns.
BASE = {
    "libsync_revisions": "revision BIGINT PRIMARY KEY, hub TEXT NOT NULL, at TEXT NOT NULL, device TEXT NOT NULL, summary TEXT NOT NULL, tracks TEXT NOT NULL",
    "libsync_intake": "hub TEXT NOT NULL, id TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(hub,id)",
    "libsync_transfer_hints": "hub TEXT NOT NULL, transfer TEXT NOT NULL, spotify TEXT NOT NULL, created BIGINT NOT NULL, PRIMARY KEY(hub,transfer)",
    "libsync_prep": "hub TEXT NOT NULL, generation BIGINT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(hub,generation)",
    "libsync_cleanup": "hub TEXT NOT NULL, uid TEXT NOT NULL, status TEXT NOT NULL, request TEXT NOT NULL, PRIMARY KEY(hub,uid)",
    "spotify_control": "hub TEXT PRIMARY KEY, payload TEXT NOT NULL",
    "spotify_snapshots": "hub TEXT, playlist TEXT, version TEXT, fetched BIGINT, items TEXT, PRIMARY KEY(hub,playlist)",
}
RECONCILIATION = {
    "libsync_plans": "hub TEXT NOT NULL, id TEXT NOT NULL, status TEXT NOT NULL, created TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(hub,id)",
    "libsync_baselines": "hub TEXT NOT NULL, uid TEXT NOT NULL, field TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(hub,uid,field)",
}
COMMANDS = {
    "libsync_commands": "hub TEXT NOT NULL, revision BIGINT NOT NULL, kind TEXT NOT NULL, target BIGINT NOT NULL, PRIMARY KEY(hub,revision)",
}
PLAYLISTS = {
    "libsync_playlists": "hub TEXT NOT NULL, revision BIGINT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(hub,revision)",
}
LEDGER = "version BIGINT PRIMARY KEY, checksum TEXT NOT NULL"


def field(pg: bool, key: str) -> str:
    if not re.fullmatch(r"[a-zA-Z]+(?:\.[a-zA-Z]+)*", key):
        raise ValueError("Invalid JSON path")
    if pg:
        return "(payload::json #>> '{" + key.replace(".", ",") + "}')"
    return f"json_extract(payload,'$.{key}')"


def migrations(pg):
    return (
        tuple(f"CREATE TABLE IF NOT EXISTS {name} ({ddl})" for name, ddl in BASE.items()),
        (
            f"CREATE INDEX libsync_arrivals ON libsync_intake (hub, {field(pg, 'state')}, {field(pg, 'at')}, id)",
        ),
        tuple(f"CREATE TABLE IF NOT EXISTS {name} ({ddl})" for name, ddl in RECONCILIATION.items()),
        tuple(f"CREATE TABLE IF NOT EXISTS {name} ({ddl})" for name, ddl in COMMANDS.items()),
        tuple(f"CREATE TABLE IF NOT EXISTS {name} ({ddl})" for name, ddl in PLAYLISTS.items()),
    )


def check_table(db, pg, name, ddl):
    columns, _, key = ddl.partition(", PRIMARY KEY(")
    expected = []
    pk = key[:-1].split(",") if key else []
    for part in columns.split(", "):
        col, kind, *rest = part.split()
        if rest == ["PRIMARY", "KEY"]:
            pk.append(col)
        expected.append((col, kind, rest == ["NOT", "NULL"] or (pg and col in pk)))
    if pg:
        actual = db.execute(
            """
            SELECT attname, upper(format_type(atttypid,atttypmod)), attnotnull
            FROM pg_attribute WHERE attrelid=%s::regclass AND attnum>0 AND NOT attisdropped ORDER BY attnum
        """,
            (name,),
        ).fetchall()
        actual_pk = [
            r[0]
            for r in db.execute(
                """
            SELECT a.attname FROM pg_index i, unnest(i.indkey) WITH ORDINALITY k(num,seq), pg_attribute a
            WHERE i.indrelid=%s::regclass AND i.indisprimary AND a.attrelid=i.indrelid AND a.attnum=k.num
            ORDER BY k.seq
        """,
                (name,),
            )
        ]
    else:
        info = db.execute(f"PRAGMA table_info({name})").fetchall()
        actual = [(r[1], r[2].upper(), bool(r[3])) for r in info]
        actual_pk = [r[1] for r in sorted(info, key=lambda r: r[5]) if r[5]]
    if actual != expected or actual_pk != pk:
        raise ValueError(f"Unexpected table shape for {name}. Inspect an isolated restore.")


def migrate(db, pg):
    """Serialize startup. Caller commits the schema and identity check together."""
    db.execute("SELECT pg_advisory_xact_lock(1723488119)" if pg else "BEGIN IMMEDIATE")
    db.execute(f"CREATE TABLE IF NOT EXISTS libsync_schema ({LEDGER})")
    check_table(db, pg, "libsync_schema", LEDGER)
    steps = migrations(pg)
    stored = db.execute("SELECT version,checksum FROM libsync_schema ORDER BY version").fetchall()
    if [v for v, _ in stored] != list(range(1, len(stored) + 1)) or len(stored) > len(steps):
        raise ValueError("Unknown hub schema version")
    for n, sql in enumerate(steps, 1):
        checksum = hashlib.sha256("\n".join(sql).encode()).hexdigest()
        if n <= len(stored):
            if stored[n - 1][1] != checksum:
                raise ValueError("Changed hub migration checksum")
        else:
            if n == 2:
                for key, payload in db.execute("SELECT id,payload FROM libsync_intake"):
                    row = json.loads(payload)
                    if (
                        row["id"] != key
                        or row["state"]
                        not in {"review", "error", "waiting", "dismissed", "admitted"}
                        or not isinstance(row["at"], str)
                    ):
                        raise ValueError("Invalid intake receipt")
            for statement in sql:
                db.execute(statement)
            db.execute(
                "INSERT INTO libsync_schema VALUES (%s,%s)"
                if pg
                else "INSERT INTO libsync_schema VALUES (?,?)",
                (n, checksum),
            )
        if n == 5:
            for name, ddl in PLAYLISTS.items():
                check_table(db, pg, name, ddl)
        if n == 4:
            for name, ddl in COMMANDS.items():
                check_table(db, pg, name, ddl)
        if n == 3:
            for name, ddl in RECONCILIATION.items():
                check_table(db, pg, name, ddl)
        if n == 1:
            for name, ddl in BASE.items():
                check_table(db, pg, name, ddl)
    if pg:
        found = db.execute("SELECT to_regclass('libsync_arrivals')").fetchone()[0]
    else:
        found = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name='libsync_arrivals' AND tbl_name='libsync_intake'"
        ).fetchone()
    if not found:
        raise ValueError("Missing intake index")
