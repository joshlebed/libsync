"""Live catalog views. Never infer native intelligent rules from XML membership."""

import math
import os
import re
import unicodedata

TEXT = {"title", "artist", "album", "genre", "label", "labels", "comments", "key", "prep"}
NUMBER = {"year", "bpm", "rating", "duration", "plays"}


# Imported archives can contain older libsync-only predicates. Keep evaluating
# them, but only offer conditions with a lossless native representation.
NATIVE_TEXT = {"artist", "title", "album", "genre", "label", "key", "comments"}
NATIVE_NUMBER = {"year", "duration", "plays"}


def extended_rules():
    return os.getenv("LIBSYNC_EXTENDED_RULES") == "1"


def requires_upgrade(rule):
    # The first version 3 reader could only handle these native operators.
    return any(row["op"] not in ("is", "contains", "excludes") for row in rule["conditions"])


UPGRADE = "Upgrade all Mac helpers before enabling extended playlist conditions."


def check_native(rule):
    check(rule)
    for row in rule["conditions"]:
        field, value = row["field"], row["value"]
        if field not in NATIVE_TEXT | NATIVE_NUMBER or row["op"] in {"min", "max"}:
            raise ValueError("This rule has no supported Rekordbox equivalent.")
        if re.search(r"[\x00-\x1f]", value) or value != value.strip():
            raise ValueError("Remove control characters or spaces at the ends of the condition.")
        if field in NATIVE_NUMBER and (
            not re.fullmatch("[0-9]{1,9}", value) or field == "year" and int(value) > 9999
        ):
            raise ValueError("Use a whole number in the supported range.")


def _number(value):
    try:
        result = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def check(rule):
    if (
        not isinstance(rule, dict)
        or set(rule) != {"match", "conditions"}
        or rule["match"] not in ("all", "any")
        or not isinstance(rule["conditions"], list)
        or not 1 <= len(rule["conditions"]) <= 10
    ):
        raise ValueError("Use one to ten conditions")
    for row in rule["conditions"]:
        if not isinstance(row, dict) or set(row) != {"field", "op", "value"}:
            raise ValueError("Invalid condition")
        field, op, value = row["field"], row["op"], row["value"]
        if not isinstance(value, str) or not value.strip() or len(value) > 160 or "\0" in value:
            raise ValueError("Enter a value for every condition")
        if not isinstance(field, str):
            raise ValueError("Choose a condition field")
        if field in NUMBER:
            if op not in ("is", "min", "max", "gt", "lt", "neq") or _number(value) is None:
                raise ValueError(f"Use a number for {field}")
        elif field not in TEXT or op not in ("is", "contains", "excludes", "starts", "ends", "neq"):
            raise ValueError("Unsupported condition")


def _fold(text):
    return unicodedata.normalize("NFC", text.strip().casefold())


def _matches(tags, field, op, value):
    raw = tags.get(field, "")
    if field in NUMBER:
        a, b = _number(raw), _number(value)
        if a is None or b is None:
            return False
        return {
            "min": a >= b,
            "max": a <= b,
            "is": a == b,
            "neq": a != b,
            "gt": a > b,
            "lt": a < b,
        }[op]
    text, query = _fold(raw), _fold(value)
    if op == "is":
        return query in map(_fold, text.split(",")) if field == "labels" else text == query
    if op == "neq":
        return text != query
    if op == "starts":
        return text.startswith(query)
    if op == "ends":
        return text.endswith(query)
    return (query in text) == (op == "contains")


def members(rule, tracks):
    check(rule)
    combine = all if rule["match"] == "all" else any
    return [
        uid
        for uid, track in tracks.items()
        if track["tags"].get("review") not in ("pending", "dismissed")
        and combine(_matches(track["tags"], **row) for row in rule["conditions"])
    ]
