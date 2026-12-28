"""Manual hardware observations, bound to one signed native track on one Mac."""

import hashlib
import json

PLAYERS = ("CDJ-2000NXS", "CDJ-3000")
OFFLINE = "Offline playback"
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
    if not receipt.get("signoff") or target not in (OFFLINE, *PLAYERS):
        raise ValueError("Sign off this track and select an offline or player check")
    if current.get("canReturn"):
        # A player test for a new cue set supersedes the unconfirmed prior attempt only explicitly.
        if body.get("restart") is not True:
            raise ValueError("Confirm the returned cue or explicitly start a new test")
    if target in PLAYERS and OFFLINE not in current["checks"]:
        raise ValueError("Check playback offline on this Mac first")
    if target in PLAYERS and not receipt["tempo"]:
        raise ValueError("Inspect an export with beatgrid information before testing players")
    previous = trials.get(uid, {})
    trials[uid] = dict(
        keys=_keys(receipt), xml=receipt["xml"], checks={**current["checks"], target: now}
    )
    if current.get("returned"):
        trials[uid]["returned"] = previous["returned"]
