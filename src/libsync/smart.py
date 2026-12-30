"""Live catalog views. Never infer native intelligent rules from XML membership."""

import math
import unicodedata

TEXT = {"title", "artist", "album", "genre", "label", "labels", "comments", "key", "prep"}
NUMBER = {"year", "bpm", "rating", "duration", "plays"}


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
            if op not in ("is", "min", "max") or _number(value) is None:
                raise ValueError(f"Use a number for {field}")
        elif field not in TEXT or op not in ("is", "contains", "excludes"):
            raise ValueError("Unsupported condition")


def _fold(text):
    return unicodedata.normalize("NFC", text.strip().casefold())


def _matches(tags, field, op, value):
    raw = tags.get(field, "")
    if field in NUMBER:
        a, b = _number(raw), _number(value)
        if a is None or b is None:
            return False
        return {"min": a >= b, "max": a <= b, "is": a == b}[op]
    text, query = _fold(raw), _fold(value)
    if op == "is":
        return query in map(_fold, text.split(",")) if field == "labels" else text == query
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
