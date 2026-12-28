"""Read-only recovery report. Never open a writer, initialize a provider or attempt repairs."""

import argparse
import json
import os
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from libsync.durable import replacement_path
from libsync.exchange import digest
from libsync.hub import DIGEST, _check_catalog, _validate
from libsync.records import Admission


def audit(db, root, *, deep=False):
    hub = (root / "hub-id").read_text()
    issues = []

    def issue(reason, key=""):
        issues.append({"reason": reason, "id": key})

    def verify(path, expected, kind, key):
        try:
            if not DIGEST.fullmatch(expected) or path.is_symlink() or not path.is_file():
                issue("missing " + kind, key)
            elif deep and digest(path) != expected:
                issue("changed " + kind, key)
        except (OSError, ValueError):
            issue("unreadable " + kind, key)

    blobs = set()
    history = {}
    tracks = {}
    revision = -1
    for ident, rev, raw in db.execute(
        "SELECT hub,revision,tracks FROM libsync_revisions ORDER BY revision"
    ):
        if ident != hub or rev != revision + 1:
            raise ValueError("Inconsistent hub or revision history")
        revision = rev
        tracks = json.loads(raw)
        _validate(tracks)
        if rev == 1 and (root / "catalog.json").exists():
            _check_catalog(json.loads((root / "catalog.json").read_bytes()), tracks)
        for uid, t in tracks.items():
            blobs.add(t["sha256"])
            if key := t["tags"].get("receipt"):
                history.setdefault(key, set()).add(uid)
    if revision < 0:
        raise ValueError("Empty history")
    for sha in sorted(blobs):
        verify(root / "blobs" / sha, sha, "blob", sha)
    unreferenced = sum(1 for p in (root / "blobs").iterdir() if p.name not in blobs)
    rows = {}
    for ident, key, raw in db.execute("SELECT hub,id,payload FROM libsync_intake"):
        if ident != hub or not DIGEST.fullmatch(key):
            raise ValueError("Unexpected receipt identity")
        rows[key] = json.loads(raw)
    jobs = {
        k: v
        for ident, k, v in db.execute("SELECT hub,uid,status FROM libsync_cleanup")
        if ident == hub
    }
    for uid, status in jobs.items():
        if status in ("checking", "partial", "review", "pending"):
            issue("unresolved cleanup", uid)
    for key, uids in history.items():
        if len(uids) > 1:
            issue("ambiguous admission", key)
        for uid in uids:
            if uid not in tracks:
                issue("archived admission", key)
            elif tracks[uid]["tags"].get("receipt") != key:
                issue("changed receipt", key)
            elif key not in rows:
                issue("missing receipt", key)
            elif not Admission(uid, key, tracks[uid]["sha256"]).matches(rows[key]):
                issue("stale approval", key)
    for key, row in rows.items():
        folder = root / "intake" / key
        if folder.is_symlink() or row["id"] != key:
            issue("invalid receipt", key)
            continue
        if row["state"] == "admitted" and row.get("uid") not in history.get(key, set()):
            issue("orphan approval", key)
        if jobs.get(row.get("uid")) != "removed":
            verify(folder / "original", key, "source", key)
        if meta := row.get("meta"):
            verify(folder / "preview.mp3", meta["preview"], "preview", key)
            if meta.get("cover"):
                verify(folder / "front.jpg", meta["cover"], "cover", key)
        if row.get("replacement"):
            try:
                replacement_path(folder, row["replacement"])
            except (ValueError, OSError):
                issue("invalid artwork", key)
    ledger = db.execute(
        "SELECT payload FROM libsync_prep ORDER BY generation DESC LIMIT 1"
    ).fetchone()
    if ledger:
        for uid in json.loads(ledger[0])["published"].keys() - tracks.keys():
            issue("stranded prep", uid)
    return dict(
        hub=hub,
        revision=revision,
        tracks=len(tracks),
        blobs=len(blobs),
        unreferenced=unreferenced,
        receipts=Counter(r["state"] for r in rows.values()),
        issues=issues,
        deep=deep,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("/data"))
    parser.add_argument(
        "--deep", action="store_true", help="Rehash audio, including historical blobs"
    )
    args = parser.parse_args()
    if dsn := os.getenv("LIBSYNC_DSN"):
        import psycopg

        db = psycopg.connect(dsn, options="-c default_transaction_read_only=on")
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    else:
        db = sqlite3.connect((args.root / "hub.sqlite").resolve().as_uri() + "?mode=ro", uri=True)
        db.execute("BEGIN")
    with closing(db):
        report = audit(db, args.root, deep=args.deep)
        print(json.dumps(report, sort_keys=True))
        return bool(report["issues"])


if __name__ == "__main__":
    raise SystemExit(main())
