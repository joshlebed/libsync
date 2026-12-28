"""A reviewed decision binds input evidence, intended values and independently checked effects."""

import json
from datetime import UTC, datetime
from uuid import uuid4

from libsync import library_state, observation_store, reconcile, retag
from libsync.hub import Problem
from libsync.prep import Prep, track_digest
from libsync.projection import labels

MAX_FIELDS = 100


def now():
    return datetime.now(UTC).isoformat()


def _conflict(message="Sources changed. Inspect and preview again."):
    raise Problem(409, message)


def _context(hub, db, ids):
    state = hub._state(db)
    ledger = Prep(hub)._latest(db)
    if not ids <= state["tracks"].keys():
        _conflict("A track is no longer in the catalog.")
    view = library_state.project(hub, state, ledger, observation_store.load(hub), ids)
    reviews = {}
    for track in view["tracks"]:
        uid = track["uid"]
        history = {
            field: json.loads(raw)
            for field, raw in hub.sql(
                db, "SELECT field,payload FROM libsync_baselines WHERE hub=? AND uid=?", hub.id, uid
            )
        }
        reviews[uid] = reconcile.review(track, view["devices"], view["revision"], history)
    return state, ledger, reviews


def _spec(hub, db, choices):
    if not isinstance(choices, list) or not 1 <= len(choices) <= MAX_FIELDS:
        raise ValueError("Review 1–100 fields at a time")
    seen = set()
    for item in choices:
        if not isinstance(item, dict) or item.keys() != {"uid", "field", "stamp", "mode", "value"}:
            raise ValueError("Invalid selection")
        pair = item["uid"], item["field"]
        if not all(isinstance(k, str) for k in pair) or pair in seen:
            raise ValueError("Select each field only once")
        seen.add(pair)
        reconcile.validate_choice(item["field"], item["mode"], item["value"])
    ids = {u for u, _ in seen}
    state, ledger, tracks = _context(hub, db, ids)
    if ledger["offered"]:
        _conflict("Finish or cancel the handoff before reconciling.")
    for (row,) in hub.sql(
        db, "SELECT payload FROM libsync_plans WHERE hub=? AND status='waiting'", hub.id
    ):
        if ids.intersection(json.loads(row)["tracks"]):
            _conflict("Finish or close the earlier plan for this track first.")
    for item in choices:
        t = tracks[item["uid"]]
        if t["stamp"] != item["stamp"]:
            _conflict()
        field = t["fields"][item["field"]]
        if field["kind"] in ("incomplete", "unknown"):
            raise ValueError("Check missing, stale or ambiguous sources first.")
        if item["mode"] in ("mp3", "all") and (
            not t["devices"]
            or any(
                d["file"] != t["sha256"] or d["checkpoint"] != state["revision"]
                for d in t["devices"].values()
            )
        ):
            raise ValueError("Sync and scan matching MP3s on every Mac first.")
        if item["mode"] in ("native", "all") and not any(
            k.startswith("XML · ") and r["identity"] for k, r in field["sources"].items()
        ):
            raise ValueError("Inspect a matching Rekordbox XML first.")
    for uid, track in tracks.items():
        track["fields"] = {key: row for key, row in track["fields"].items() if (uid, key) in seen}
    return state, dict(
        version=1,
        hub=hub.id,
        revision=state["revision"],
        generation=ledger["generation"],
        tracks=tracks,
        choices=choices,
    )


def _get(hub, db, key):
    if not isinstance(key, str):
        raise ValueError("Choose a plan")
    row = hub.sql(
        db, "SELECT payload FROM libsync_plans WHERE hub=? AND id=?", hub.id, key
    ).fetchone()
    if not row:
        raise Problem(404, "Unknown review plan")
    return json.loads(row[0])


def _save(hub, db, plan):
    hub.sql(
        db,
        """INSERT INTO libsync_plans (hub,id,status,created,payload) VALUES (?,?,?,?,?)
        ON CONFLICT (hub,id) DO UPDATE SET status=excluded.status,payload=excluded.payload""",
        hub.id,
        plan["id"],
        plan["status"],
        plan["created"],
        json.dumps(plan),
    )
    return plan


def _preview(hub, choices):
    with hub.write() as db:
        _, spec = _spec(hub, db, choices)
        plan = dict(
            **spec, id=str(uuid4()), digest=track_digest(spec), status="preview", created=now()
        )
        return _save(hub, db, plan)


def _bound(hub, db, key, digest):
    plan = _get(hub, db, key)
    if digest != plan["digest"]:
        _conflict("Review the exact plan before approving.")
    if plan["status"] == "closed":
        _conflict("Plan closed")
    if plan["status"] != "preview":
        return plan, None
    state, spec = _spec(hub, db, plan["choices"])
    if track_digest(spec) != digest:
        _conflict()
    return plan, state


def _approve(hub, key, digest):
    # Render outside the writer lock. Orphaned content-addressed blobs are harmless on retry.
    with hub.snapshot() as db:
        plan, state = _bound(hub, db, key, digest)
    if state is None:
        return plan
    edits = {}
    for c in plan["choices"]:
        if c["mode"] in ("mp3", "all"):
            edits.setdefault(c["uid"], {})[c["field"]] = c["value"]
    audio = {
        uid: retag.derivative(hub, uid, state["tracks"][uid], fields)
        for uid, fields in edits.items()
    }
    with hub.write() as db:
        plan, state = _bound(hub, db, key, digest)
        if state is None:
            return plan
        for c in plan["choices"]:
            if c["mode"] in ("keep", "native"):
                continue
            tags = state["tracks"][c["uid"]]["tags"]
            if c["field"] == "comments":
                tags.setdefault("labels", labels(tags))
            tags[c["field"]] = c["value"]
        for uid, new in audio.items():
            track = state["tracks"][uid]
            if new != track["sha256"]:
                retag.install_hash(hub, db, uid, track, new)
        result = hub.append_revision(db, {**state, "device": "libsync reconciliation"})
        plan.update(
            status="waiting",
            approved=now(),
            revisionAfter=result["revision"],
            targets={
                uid: dict(
                    sha256=result["tracks"][uid]["sha256"],
                    fingerprint=track_digest(result["tracks"][uid]),
                )
                for uid in plan["tracks"]
            },
        )
        return _save(hub, db, plan)


def _progress(plan, tracks):
    """Re-read every target. Never replay a write to recover an uncertain outcome."""
    steps = {}
    for uid, target in plan["targets"].items():
        track = tracks[uid]
        before = plan["tracks"][uid]
        steps[uid] = pending = []
        for name, prior in before["devices"].items():
            device = track["devices"].get(name)
            if not device:
                pending.append(name + " · missing scan")
                continue
            if plan["revisionAfter"] != plan["revision"] and (
                device["scan"] == prior["scan"]
                or device["checkpoint"] is None
                or device["checkpoint"] < plan["revisionAfter"]
                or device["file"] != target["sha256"]
            ):
                pending.append(name + " · sync, then scan files")
        for choice in plan["choices"]:
            if choice["uid"] != uid:
                continue
            key = choice["field"]
            field = track["fields"][key]
            previous = before["fields"][key]
            if previous["base"] != field["base"]:
                pending.append(key + " · baseline changed")
            for source, old in previous["sources"].items():
                new = field["sources"].get(source)
                if old["status"] == "unknown":
                    continue
                native = source.startswith("XML · ")
                file = source.startswith("ID3 · ")
                expected = (
                    choice["mode"] in ("native", "all")
                    and native
                    or choice["mode"] in ("mp3", "all")
                    and file
                )
                if (
                    not new
                    or new["status"] in ("stale", "missing", "unknown", "ambiguous", "unreadable")
                    or new["identity"] != old["identity"]
                ):
                    pending.append(source + " · rescan " + key)
                elif expected:
                    wanted = choice["value"]
                    if native:
                        name = source.removeprefix("XML · ")
                        if track["devices"][name]["xml"] == before["devices"][name]["xml"]:
                            pending.append(source + " · inspect a new export")
                    if native and new["status"] == "absent" and not wanted:
                        pending.append(source + " · XML cannot confirm clearing " + key)
                    elif (new["value"] or "") != wanted:
                        pending.append(source + " · check " + key)
                elif source != "catalog" and new != old:
                    pending.append(source + " · unexpected edit to " + key)
    return steps


def _verify(hub, key, action):
    with hub.snapshot() if action == "open" else hub.write() as db:
        plan = _get(hub, db, key)
        if plan["status"] != "waiting":
            return plan
        state = hub._state(db)
        if any(
            uid not in state["tracks"]
            or track_digest(state["tracks"][uid]) != target["fingerprint"]
            for uid, target in plan["targets"].items()
        ):
            return dict(
                plan,
                steps={
                    uid: ["Catalog entry changed. Close this plan and review again."]
                    for uid in plan["tracks"]
                },
            )
        state, _, tracks = _context(hub, db, set(plan["tracks"]))
        steps = _progress(plan, tracks)
        evidence = {uid: t["devices"] for uid, t in tracks.items()}
        if action == "open":
            return dict(plan, steps=steps)
        # A saved partial check survives a lost cache or restart. Always re-read on resume.
        plan["lastCheck"] = dict(
            at=now(), revision=state["revision"], steps=steps, devices=evidence
        )
        if action == "recheck" or any(steps.values()):
            _save(hub, db, plan)
            return dict(plan, steps=steps)
        for choice in plan["choices"]:
            uid, key = choice["uid"], choice["field"]
            sources = tracks[uid]["fields"][key]["sources"]
            # Unknown channels have no baseline. Their first observation needs review.
            prior = plan["tracks"][uid]["fields"][key]["sources"]
            base = dict(
                plan=plan["id"],
                revision=state["revision"],
                at=now(),
                sources={s: sources[s] for s, row in prior.items() if row["status"] != "unknown"},
            )
            hub.sql(
                db,
                """INSERT INTO libsync_baselines VALUES(?,?,?,?)
                ON CONFLICT (hub,uid,field) DO UPDATE SET payload=excluded.payload""",
                hub.id,
                uid,
                key,
                json.dumps(base),
            )
        plan.update(
            status="verified",
            verified=now(),
            verifiedRevision=state["revision"],
            confirmed={
                uid: {key: t["fields"][key]["sources"] for key in plan["tracks"][uid]["fields"]}
                for uid, t in tracks.items()
            },
        )
        return _save(hub, db, plan)


def dispatch(hub, body):
    if not isinstance(body, dict):
        raise ValueError("Expected a review action")
    action = body.get("action")
    key = body.get("id")
    if action == "inspect" and isinstance(body.get("uid"), str):
        with hub.snapshot() as db:
            uid = body["uid"]
            return _context(hub, db, {uid})[2][uid]
    if action == "list":
        with hub.snapshot() as db:
            rows = hub.sql(
                db,
                """SELECT id,status,created FROM libsync_plans WHERE hub=?
                ORDER BY CASE WHEN status='waiting' THEN 0 WHEN status='preview' THEN 1 ELSE 2 END,created DESC""",
                hub.id,
            )
            return dict(plans=[dict(id=k, status=s, created=at) for k, s, at in rows])
    if action == "preview":
        return _preview(hub, body.get("choices"))
    if action == "approve":
        return _approve(hub, key, body.get("digest"))
    if action in ("open", "recheck", "verify"):
        return _verify(hub, key, action)
    if action == "close":
        with hub.write() as db:
            plan = _get(hub, db, key)
            if plan["status"] not in ("preview", "waiting") or plan["status"] != body.get("status"):
                _conflict("Check the current plan status.")
            plan.update(status="closed", closed=now())
            return _save(hub, db, plan)
    raise ValueError("Unknown review action")
