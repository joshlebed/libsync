"""Manual hardware observations, bound to one signed native track on one Mac."""

import hashlib
import json

PLAYERS = ("CDJ-2000NXS", "CDJ-3000")
OFFLINE = "Offline playback"
EXPORT = "USB export"
RETURN = "USB cue return"


def _digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _keys(receipt):
    return dict(
        track=receipt["trackDigest"],
        device=receipt["device"],
        native=receipt["id"],
        tempo=_digest(receipt["tempo"]),
        cues=_digest(receipt["cues"]),
        fields=_digest([receipt["fields"], receipt["playlists"]]),
    )


def report(ledger, device, uid, receipt):
    if not receipt or not receipt.get("trackDigest"):
        return {}
    prior = ledger.get("trials", {}).get(device, {}).get(uid, {})
    keys = _keys(receipt)
    identical = prior.get("keys") == keys
    same_track = all(prior.get("keys", {}).get(k) == v for k, v in keys.items() if k != "cues")
    tested = prior.get("checks", {})
    returned = prior.get("returned", {})
    return dict(
        checks=tested if identical else {},
        canReturn=bool(
            same_track
            and not identical
            and all(p in tested for p in PLAYERS)
            and receipt["xml"] != prior["xml"]
            and receipt["cues"]
        ),
        returned=returned.get("at") if returned.get("keys") == keys else None,
    )


def record(ledger, device, uid, receipt, body, now):
    if body.get("confirmed") is not True or body.get("xml") != receipt["xml"]:
        raise ValueError("Check the physical result against the current export")
    target = body.get("test")
    current = report(ledger, device, uid, receipt)
    trials = ledger.setdefault("trials", {}).setdefault(device, {})
    if target == RETURN:
        if not current.get("canReturn"):
            raise ValueError(
                "Publish a changed cue from the tested USB before confirming its return"
            )
        prior = trials[uid]
        trials[uid] = dict(
            keys=_keys(receipt),
            xml=receipt["xml"],
            checks={},
            returned=dict(
                at=now, keys=_keys(receipt), fromXml=prior["xml"], checks=prior["checks"]
            ),
        )
        return
    if not receipt.get("signoff") or target not in (OFFLINE, EXPORT, *PLAYERS):
        raise ValueError("Sign off this track and select an offline or player check")
    if current.get("canReturn"):
        # A player test for a new cue set supersedes the unconfirmed prior attempt only explicitly.
        if body.get("restart") is not True:
            raise ValueError("Confirm the returned cue or explicitly start a new test")
    result = dict(at=now, revision=body["revision"])
    if target != OFFLINE:
        if OFFLINE not in current["checks"]:
            raise ValueError("Check playback offline on this Mac first")
        if not receipt["tempo"]:
            raise ValueError("Inspect an export with beatgrid information before testing players")
        usb = body.get("usb")
        if not _label(usb):
            raise ValueError("Name the spare USB and set")
        result["usb"] = usb
        if target in PLAYERS:
            exported = current["checks"].get(EXPORT)
            if not exported or exported["usb"] != usb:
                raise ValueError("Record the export on this USB first")
            if not _label(body.get("firmware")):
                raise ValueError("Record player firmware or enter unknown")
            result.update(firmware=body["firmware"], exported=exported["at"])
        else:
            # A new export starts a new pair of deck checks, even for a reused USB.
            current["checks"] = {OFFLINE: current["checks"][OFFLINE]}
    previous = trials.get(uid, {})
    trials[uid] = dict(
        keys=_keys(receipt), xml=receipt["xml"], checks={**current["checks"], target: result}
    )
    if current.get("returned"):
        trials[uid]["returned"] = previous["returned"]


def _label(value):
    return (
        isinstance(value, str)
        and value == value.strip()
        and 0 < len(value) <= 100
        and all(ord(c) >= 32 for c in value)
    )


def playlists(export):
    from libsync.exchange import INBOX, playlist_key

    return [
        dict(parts=p["parts"], count=len(p["ids"]))
        for key, p in export["lists"].items()
        if key != playlist_key(INBOX)
    ]


def preflight(state, export, parts, folder, ready):
    """Use collection order, checking only known catalog files inside the attached folder."""
    from libsync.exchange import INBOX, digest, normalized, playlist_key

    key = playlist_key(parts)
    if key == playlist_key(INBOX) or key not in export["lists"]:
        raise ValueError("Choose an exported playlist outside Staging")
    lookup = {
        normalized(str(folder / t["name"])): uid
        for uid, t in state["tracks"].items()
        if t["name"].lower().endswith(".mp3") and t["tags"].get("review") in (None, "approved")
    }
    rows = []
    checked = {}
    for tid in export["lists"][key]["ids"]:
        entry = export["tracks"][tid]
        location = normalized(entry["path"] or "")
        uid = lookup.get(location)
        problems = []
        name = entry["attrs"].get("Name") or "Native #" + tid
        if not uid:
            problems.append("Outside managed MP3s")
        elif len(export["paths"].get(location, [])) != 1:
            problems.append("Ambiguous native location")
        else:
            item = state["tracks"][uid]
            name = item["name"]
            path = folder / name
            if uid not in checked:
                checked[uid] = (
                    path.parent == folder
                    and not path.is_symlink()
                    and path.is_file()
                    and digest(path) == item["sha256"]
                )
            if not checked[uid]:
                problems.append("Missing or changed MP3")
            if uid not in ready:
                problems.append("No current sign-off")
        if not entry["tempo"]:
            problems.append("No grid exported")
        late = sorted(
            {chr(65 + int(c["Num"])) for c in entry["cues"] if c.get("Num") in "3 4 5 6 7".split()}
        )
        rows.append(dict(name=name, issues=problems, late=late))
    return dict(rows=rows, revision=state["revision"], xml=export["sha256"])
