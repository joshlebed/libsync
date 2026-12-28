"""Replaceable, private observations. These never participate in catalog or prep writes."""

import hashlib
import json
from datetime import UTC, datetime

from libsync.durable import publish
from libsync.exchange import XML_FIELDS, playlist_key
from libsync.hub import DIGEST, Problem
from libsync.intake_audio import FRAMES

LIMIT = 24 * 1024**2


def _check(ok):
    if not ok:
        raise ValueError("Invalid device observation")


def _keys(row, names):
    _check(isinstance(row, dict) and row.keys() == set(names.split()))


def _number(n):
    _check(type(n) is int and 0 <= n < 2**53)


def _name(name):
    _check(isinstance(name, str) and 0 < len(name) <= 255 and not any(c in name for c in "/\\\0"))


def _fields(fields, allowed):
    _check(isinstance(fields, dict) and not fields.keys() - allowed)
    _check(all(isinstance(val, str) and len(val) <= 16384 for val in fields.values()))


def validate(report):
    _keys(report, "version hub device revision checkpoint lastSync files changes xml")
    _check(type(report["version"]) is int and report["version"] == 1)
    _name(report["device"])
    _check(report["device"].strip() and len(report["device"]) <= 64)
    _number(report["revision"])
    if report["checkpoint"] is not None:
        _number(report["checkpoint"])
        _check(report["checkpoint"] <= report["revision"])
    if report["lastSync"] is not None:
        _check(datetime.fromisoformat(report["lastSync"]).tzinfo is not None)
    _check(isinstance(report["files"], dict) and isinstance(report["changes"], list))
    for name, item in report["files"].items():
        _name(name)
        _keys(item, "sha256 tags")
        _check(DIGEST.fullmatch(item["sha256"]))
        tags = item["tags"]
        if tags is not None:
            _keys(tags, "art fields")
            _check(tags["art"] == "" or DIGEST.fullmatch(tags["art"]))
            _fields(tags["fields"], FRAMES.keys())
    for item in report["changes"]:
        _keys(item, "name kind decision direction field")
        _check(item["direction"] in ("local", "server", ""))
        _check(isinstance(item["field"], str) and len(item["field"]) <= 256)
        _name(item["name"])
        _check(
            type(item["decision"]) is bool
            and item["kind"]
            in {"upload", "download", "delete", "replace", "rename", "conflict", "tags"}
        )
    xml = report["xml"]
    if xml is None:
        return
    _keys(xml, "sha256 total tracks unmatched")
    _check(DIGEST.fullmatch(xml["sha256"]))
    _number(xml["total"])
    _check(isinstance(xml["tracks"], dict) and isinstance(xml["unmatched"], list))
    for name in xml["unmatched"]:
        _name(name)
    for name, row in xml["tracks"].items():
        _name(name)
        if row is None:
            continue
        _keys(row, "id fields marks segments prep lists")
        _check(row["id"].isdigit() and len(row["id"]) <= 32 and DIGEST.fullmatch(row["prep"]))
        _number(row["marks"])
        _number(row["segments"])
        _fields(row["fields"], XML_FIELDS.keys() | {"rating"})
        _check(isinstance(row["lists"], list))
        for entry in row["lists"]:
            _check(isinstance(entry, list) and len(entry) == 2)
            playlist_key(entry[0])
            _number(entry[1])


def _read(path, hub_id):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 2 * LIMIT:
        raise ValueError("Invalid scan cache")
    record = json.loads(path.read_bytes())
    if record["hub"] != hub_id or record["version"] != 1:
        raise ValueError("Scan belongs to another library or release")
    return record


def save(hub, report):
    try:
        validate(report)
    except (TypeError, AttributeError, OverflowError) as error:
        raise ValueError("Invalid scan") from error
    directory = hub.root / "observations"
    key = hashlib.sha256(report["device"].encode()).hexdigest()
    path = directory / (key + ".json")
    with hub.write() as db:
        current = hub._state(db)
        latest = current["revision"]
        if report["hub"] != hub.id or report["revision"] != latest:
            raise Problem(409, "Library changed. Scan again.")
        directory.mkdir(mode=0o700, exist_ok=True)
        _check(not directory.is_symlink())
        at = datetime.now(UTC).isoformat()
        # Derive identity bindings on the hub. Never attribute a historical
        # observation to a new track that reused the filename.
        names = {uid: t["name"] for uid, t in current["tracks"].items()}
        record = dict(report, at=at, names=names)
        if record["xml"] is not None:
            record["xml"] = dict(record["xml"], at=at, revision=latest, names=names)
        elif path.exists():
            record["xml"] = _read(path, hub.id)["xml"]
        encoded = json.dumps(record, ensure_ascii=False).encode()
        _check(len(encoded) <= 2 * LIMIT)
        publish(path, encoded)
    return dict(
        device=record["device"],
        at=at,
        files=len(report["files"]),
        changes=len(report["changes"]),
        inspected=report["xml"] is not None,
    )


def load(hub):
    directory = hub.root / "observations"
    if directory.is_symlink():
        raise ValueError("Invalid scan directory")
    return sorted((_read(p, hub.id) for p in directory.glob("*.json")), key=lambda r: r["device"])
