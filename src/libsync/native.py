"""Local assisted interchange and opt-in, reviewed edits to a closed native database."""

import hashlib
import json
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path

from libsync import performance, rule_store
from libsync.durable import publish
from libsync.exchange import (
    INBOX,
    digest,
    inspect_export,
    library_index,
    normalized,
    observation_diff,
    parse_export,
    playlist_key,
)
from libsync.hub import DIGEST
from libsync.import_jobs import Imports
from libsync.native_filing import Filing
from libsync.prep import receipt_current, same_observation
from libsync.rule_refresh import Refresh, check_results


def approved(state):
    return {
        k: v
        for k, v in state["tracks"].items()
        if v["tags"].get("receipt") and v["tags"].get("review") in (None, "approved")
    }


def _expected(t):
    return {playlist_key(p) for p in json.loads(t["tags"]["filing"])}


def _gaps(row, item):
    if row["state"] != "present":
        return [row["state"]]
    tags = item["tags"]
    issues = []
    known = {playlist_key(p) for p in row["playlists"]}
    expected = _expected(item)
    for key in ("artist", "title"):
        if row["fields"][key] != tags[key]:
            issues.append(key + " differs")
    for parts in expected - known:
        issues.append("missing " + " / ".join(parts))
    if playlist_key(INBOX) in known - expected:
        issues.append("still in staging")
    return issues


class Native:
    def __init__(self, client):
        self.client = client
        self.root = client.root / "rekordbox"
        self.lock = threading.Lock()
        self.rules = Refresh(client, self.root)
        self.filing = Filing(client, self.root)
        self.baseline = None
        self.pending = None
        self.plan = None
        self.out = None
        self.imports = Imports(self.root)
        self.playlists = []
        # None means no local observation this session. An empty dict means none matched.
        self.inspected = None

    def _matches_export(self, uid, receipt):
        return self.inspected is None or (
            uid in self.inspected and same_observation(receipt, self.inspected[uid])
        )

    def _secure(self):
        self.root.mkdir(mode=0o700, exist_ok=True)
        if self.root.is_symlink() or self.root.stat().st_mode & 0o077:
            raise ValueError("Use a private Rekordbox workspace")

    def _context(self):
        data = self.client.read()
        if data["pending"]:
            raise ValueError("Complete your interrupted sync first.")
        remote = self.client.request("GET", "/state").json()
        self.client.check_lineage(data["state"], remote)
        ledger = self.client.request("GET", "/prep").json()
        return data, remote, ledger

    def status(self):
        data, state, ledger = self._context()
        records = []
        here = data["device"]
        synced = data["state"] == state
        warning = ""
        try:
            resume, batch = self.imports.describe(here, state, ledger)
        except (OSError, ValueError, KeyError, TypeError):
            resume = batch = None
            warning = (
                "Last batch failed its integrity check. Do not import it. Inspect a fresh export."
            )
        self.out = Path(batch["directory"]) if batch else None
        baseline = hashlib.sha256(self.baseline).hexdigest() if self.baseline else ""
        for uid, t in sorted(
            approved(state).items(),
            key=lambda pair: pair[1]["tags"].get("admitted", ""),
            reverse=True,
        ):
            local = (data["state"] or {}).get("tracks", {}).get(uid)
            native = ledger["devices"].get(here, {}).get(uid)
            other = ledger["published"].get(uid)
            current = bool(
                native
                and local
                and local["sha256"] == t["sha256"]
                and receipt_current(native, t, state["revision"])
                and self._matches_export(uid, native)
                and native["sha256"] == t["sha256"]
                and not _gaps(native, t)
                and other
                and native["preparation"] == other["preparation"]
            )
            records.append(
                dict(
                    uid=uid,
                    receipt=t["tags"]["receipt"],
                    name=t["name"],
                    playlists=json.loads(t["tags"]["filing"]),
                    local=bool(local and local["sha256"] == t["sha256"]),
                    verified=current,
                    ready=bool(
                        current
                        and native.get("signoff")
                        and local == t
                        and ledger["active"] == here
                    ),
                    trials=performance.report(ledger, here, uid, native)
                    if current and ledger["active"] == here
                    else {},
                    canTest=bool(
                        current
                        and synced
                        and baseline
                        and native["xml"] == baseline
                        and ledger["active"] == here
                        and t["tags"]["prep"] == "filed"
                    ),
                    canCheck=bool(
                        current
                        and synced
                        and t["tags"]["prep"] == "filed"
                        and ledger["active"] == here
                    ),
                    spotify=t["tags"].get("spotify", ""),
                    native=native["id"] if native else "",
                    late=native["late"] if native else [],
                    marks=len(native["cues"]) if native else 0,
                    segments=len(native["tempo"]) if native else 0,
                    at=native["at"] if native else "",
                    source=other and other["device"],
                    cleanupIssue=ledger.get("cleanupIssues", {}).get(uid),
                    cleanupDetail=ledger.get("cleanupDetails", {}).get(uid, {}),
                    cleanup=ledger.get("cleanup", {}).get(uid, t["tags"].get("cleanup")),
                    sourceName=t["tags"].get("sourceName", ""),
                    fromServer=t["tags"].get("sourceOrigin") == "server",
                    removable=bool(
                        current
                        and uid not in ledger.get("cleanupIssues", {})
                        and ledger.get("cleanup", {}).get(uid) in (None, "partial", "blocked")
                        and native["revision"] == state["revision"]
                        and not native.get("sourceReferenced", True)
                        and ledger["active"] == here
                        and synced
                        and baseline
                        and native["xml"] == baseline
                    ),
                    prep=t["tags"].get("prep"),
                )
            )
        return dict(
            device=here,
            active=ledger["active"],
            offered=ledger["offered"],
            generation=ledger["generation"],
            hub=state["hub"],
            revision=state["revision"],
            synced=synced,
            ruleAccess=rule_store.configured(),
            entries=records,
            baseline=baseline,
            package=self.out.name if self.out else "",
            recovery=resume if synced and self.baseline is None else None,
            importWarning=warning,
            batchIds=list(batch["tracks"]) if batch else [],
            playlists=self.playlists if baseline else [],
            needsImport=bool(batch and (batch["new"] or batch["playlists"])),
            canOffer=bool(
                baseline
                and synced
                and ledger["published"]
                and all(
                    r["xml"] == baseline
                    and r["revision"] == state["revision"]
                    and self._matches_export(uid, r)
                    for uid, r in ledger["published"].items()
                )
            ),
        )

    def observe(self, raw):
        with self.lock:
            self.plan = self.pending = self.baseline = None
            self.inspected = {}
            observed = parse_export(raw)
            if observed["product"].lower() != "rekordbox":
                raise ValueError(
                    "Choose a fresh native Rekordbox collection export, not an import package."
                )
            data, state, ledger = self._context()
            tracks = approved(state)
            report = {}
            evidence = {}
            prior = ledger["devices"].get(data["device"], {})
            local = (data["state"] or {}).get("tracks", {})
            ids = [
                uid
                for uid, t in tracks.items()
                if uid in local and local[uid]["sha256"] == t["sha256"]
            ]
            scan = inspect_export(state, self.client.music, ids, observed)["tracks"] if ids else {}
            names = {
                normalized(Path(r["path"]).name)
                for r in observed["tracks"].values()
                if r.get("path")
            }
            for uid, t in tracks.items():
                row = scan.get(uid, {"state": "sync first"})
                issues = _gaps(row, t)
                present = row["state"] == "present"
                if present and uid in prior and prior[uid]["id"] != row["id"]:
                    issues.append("native track ID changed")
                previous = ledger["published"].get(uid)
                mismatch = present and previous and previous["preparation"] != row["preparation"]
                if mismatch and previous["device"] != data["device"]:
                    issues.append("cue or grid conflict")
                summary = dict(
                    name=t["name"],
                    issues=issues,
                    expected={key: t["tags"][key] for key in ("artist", "title")},
                    previousMarks=len(previous["cues"]) if previous else 0,
                    previousSegments=len(previous["tempo"]) if previous else 0,
                    marks=row.get("marks", 0),
                    loops=row.get("loops", 0),
                    segments=row.get("tempo", 0),
                    late=row.get("late", []),
                    changed=bool(mismatch),
                    playlists=row.get("playlists", []),
                    id=row.get("id", ""),
                    fields=row.get("fields", {}),
                )
                report[uid] = summary
                if issues:
                    continue
                source = observed["tracks"][row["id"]]
                evidence[uid] = {
                    **row,
                    "xml": observed["sha256"],
                    "sourceReferenced": normalized(t["tags"].get("sourceName", "")) in names,
                    "sha256": t["sha256"],
                    "cues": source["cues"],
                    "tempo": source["tempo"],
                }
            desired = {
                playlist_key(p["parts"]): p["ids"]
                for p in library_index(state, {}).get("playlists", [])
            }
            for key, playlist in observed["lists"].items():
                # Only compare the relative order of managed receipts. Other native items are independent.
                selected = [
                    uid
                    for uid in desired.get(key, [])
                    if uid in evidence and key in _expected(tracks[uid])
                ]
                positions = [playlist["ids"].index(evidence[uid]["id"]) for uid in selected]
                for uid in selected:
                    if (
                        positions != sorted(positions)
                        or playlist["ids"].count(evidence[uid]["id"]) != 1
                    ):
                        report[uid]["issues"].append(
                            "duplicate or different order in " + " / ".join(key)
                        )
                        del evidence[uid]
            self._secure()
            previous_file = self.root / "last-verified.xml"
            # A verified publish can outlive its local pointer update.
            if prior:
                latest = max(prior.values(), key=lambda r: r["at"])["xml"]
                if not isinstance(latest, str) or not DIGEST.fullmatch(latest):
                    raise ValueError("Invalid verified XML identity. Reinspect the export.")
                saved = self.root / (latest + ".xml")
                if (
                    saved.is_file()
                    and not saved.is_symlink()
                    and digest(saved) == latest
                    and (
                        not previous_file.is_file()
                        or previous_file.is_symlink()
                        or digest(previous_file) != latest
                    )
                ):
                    publish(previous_file, saved.read_bytes())
            diff = None
            if previous_file.is_file() and not previous_file.is_symlink():
                diff = observation_diff(parse_export(previous_file.read_bytes()), observed)
            self.baseline = raw
            self.playlists = performance.playlists(observed)
            self.inspected = evidence
            token = secrets.token_urlsafe(24)
            self.pending = (token, time.monotonic() + 1800, state, ledger["generation"], evidence)
            return dict(
                tracks=report,
                valid=list(evidence),
                outstanding=sorted(ledger["published"].keys() - evidence.keys()),
                generation=ledger["generation"],
                revision=state["revision"],
                token=token,
                xml=observed["sha256"],
                total=len(observed["tracks"]),
                playlists=len(observed["lists"]),
                ruleResults=check_results(state, observed),
                diff=diff,
            )

    def _submit(self, data, state, ledger, action, **extra):
        payload = dict(
            device=data["device"],
            hub=state["hub"],
            revision=state["revision"],
            generation=ledger["generation"],
            action=action,
            **extra,
        )
        return self.client.request("POST", "/prep", json=payload).json()

    def _current(self, body):
        data, state, ledger = self._context()
        if (
            body.get("generation") != ledger["generation"]
            or body.get("revision") != state["revision"]
            or body.get("hub") != state["hub"]
        ):
            raise ValueError("Review the current library first.")
        return data, state, ledger

    def _publish(self, body, action):
        data, state, ledger = self._current(body)
        if state != data["state"]:
            raise ValueError("Sync and verify again.")
        if not self.pending or self.pending[0] != body.get("token"):
            raise ValueError("Inspect a new native export first.")
        _, expires, remote, generation, rows = self.pending
        if (
            not rows
            or generation != ledger["generation"]
            or state != remote
            or time.monotonic() > expires
        ):
            raise ValueError("Stale or empty native observation. Inspect again.")
        if action == "accept" and (
            not body.get("nativeChecked") or ledger["published"].keys() - rows.keys()
        ):
            raise ValueError("Resolve differences and check native-only data first.")
        self.client._check_folder(data)
        for uid, row in rows.items():
            t = state["tracks"][uid]
            path = self.client.music / t["name"]
            if path.is_symlink() or digest(path) != row["sha256"]:
                raise ValueError("Audio changed. Sync again.")
        self._secure()
        key = hashlib.sha256(self.baseline).hexdigest()
        checkpoint = self.root / (key + ".xml")
        publish(checkpoint, self.baseline, immutable=True)
        self._submit(
            data,
            state,
            ledger,
            action,
            tracks=rows,
            nativeChecked=body.get("nativeChecked") is True,
        )
        publish(self.root / "last-verified.xml", self.baseline)
        self.pending = self.plan = None
        return dict(verified=len(rows))

    def _download_plan(self, body):
        data, state, ledger = self._current(body)
        device = data["device"]
        if not (ledger["active"] == device or (ledger["offered"] and ledger["offered"] != device)):
            raise ValueError("Claim this Mac or wait for handoff first.")
        selected = body.get("ids")
        tracks = approved(state)
        if (
            not isinstance(selected, list)
            or not selected
            or not set(selected) <= tracks.keys()
            or len(selected) != len(set(selected))
        ):
            raise ValueError("Choose approved tracks")
        export = parse_export(self.baseline)
        preview = self.client.preview()
        if preview["revision"] != state["revision"]:
            raise ValueError("The catalog changed.")
        names = {t["name"] for t in tracks.values()}
        if (
            any(
                row["kind"] not in ("download", "tags")
                or row["default"] != "server"
                or row["name"] not in names
                for row in preview["items"]
            )
            or data["tags"]
        ):
            raise ValueError("Other changes need review. Use Sync first.")
        operations = []
        for uid in selected:
            track = tracks[uid]
            path = self.client.music / track["name"]
            ids = export["paths"].get(normalized(str(path)), [])
            if len(ids) > 1:
                raise ValueError("Resolve duplicate native paths before import.")
            wanted = json.loads(track["tags"]["filing"])
            existing = [p["parts"] for p in export["lists"].values() if ids and ids[0] in p["ids"]]
            operations.append(
                dict(
                    name=track["name"],
                    path=str(path),
                    new=not ids,
                    add=[p for p in wanted if p not in existing],
                    review=[p for p in existing if p not in wanted],
                    markers=bool(not ids and uid in ledger["published"]),
                )
            )
        self.plan = (
            preview["token"],
            time.monotonic() + 1800,
            state,
            ledger["generation"],
            tuple(selected),
        )
        return dict(changes=preview["items"], token=preview["token"], items=operations)

    def _apply(self, body):
        data, state, ledger = self._current(body)
        if not self.plan or self.plan[0] != body.get("token"):
            raise ValueError("Preview the import first")
        token, expires, remote, generation, ids = self.plan
        if generation != ledger["generation"] or state != remote or time.monotonic() > expires:
            raise ValueError("Preview expired")
        preview = getattr(self.client, "_preview", None)
        if not preview or token != preview[0]:
            raise ValueError("Sync preview changed")
        self._secure()
        with self.client.locked():
            key = self.imports.begin(data["device"], state, ledger, ids, self.baseline)
        self.pending = self.plan = None
        if remote != data["state"] or preview[3]:
            self.client.apply(token, {i["id"]: i["default"] for i in preview[3]})
        if self.client.read()["state"] != state:
            raise ValueError("Library changed during sync")
        return self._finish_import(body, key)

    def _finish_import(self, body, key):
        self._secure()
        with self.client.locked():
            data, state, ledger = self._current(body)
            if data["state"] != state or data["tags"]:
                raise ValueError("Sync and review this import again.")
            self.client._check_folder(data)
            result = self.imports.finish(key, data["device"], state, ledger, self.client.music)
        self.out = Path(result["directory"])
        if result["new"] or result["playlists"]:
            # Do not prepare a second set of additions against the pre-import XML.
            self.baseline = None
        return result

    def action(self, body):
        with self.lock:
            action = body.get("action")
            if action == "status":
                return self.status()
            if action in ("rulePreview", "ruleApply", "filePreview", "fileApply"):
                with self.client.locked():
                    self._secure()
                    data, state, ledger = self._current(body)
                    if ledger["active"] not in ("", data["device"]) or ledger["offered"]:
                        raise ValueError("Finish handoff or refresh on the active Mac.")
                    try:
                        if action.startswith("file"):
                            result = self.filing.review(body, state, data, approved(state))
                        else:
                            result = self.rules.review(body, state)
                    except ImportError:
                        raise ValueError(
                            "Install the optional Rekordbox connector on this Mac."
                        ) from None
                    if action in ("ruleApply", "fileApply"):
                        self.baseline = self.plan = self.pending = None
                    return result
            if action == "plan":
                if (
                    not self.baseline
                    or body.get("baseline") != hashlib.sha256(self.baseline).hexdigest()
                ):
                    raise ValueError("Inspect a fresh native XML before preparing the batch.")
                return self._download_plan(body)
            if action == "resumeImport":
                if self.baseline is not None:
                    raise ValueError("New inspection available. Preview again.")
                return self._finish_import(body, body.get("key"))
            if action == "prepare":
                return self._apply(body)
            if (
                action == "reveal"
                and sys.platform == "darwin"
                and self.out
                and body.get("package") == self.out.name
                and self.out.parent == self.root
                and not self.out.is_symlink()
            ):
                data, state, ledger = self._current(body)
                _, batch = self.imports.describe(data["device"], state, ledger)
                if not batch or Path(batch["directory"]) != self.out:
                    raise ValueError("The import package changed")
                subprocess.run(["/usr/bin/open", str(self.out)], check=True, timeout=10)
                return {}
            if action in ("verify", "accept"):
                if not self.pending:
                    raise ValueError("Inspect a fresh native export first.")
                return self._publish(body, action)
            data, state, ledger = self._current(body)
            if action in ("offer", "cleanup", "check", "trial", "preflight") and body.get(
                "baseline"
            ) != (hashlib.sha256(self.baseline).hexdigest() if self.baseline else ""):
                raise ValueError("The inspected export changed. Refresh and review the tracks.")
            if action == "preflight":
                if not self.baseline or state != data["state"]:
                    raise ValueError("Sync and inspect a fresh collection before reviewing a set")
                with self.client.locked():
                    self.client._check_folder(data)
                    status = self.status()
                    ready = {e["uid"] for e in status["entries"] if e["ready"] and e["canTest"]}
                    report = performance.preflight(
                        state,
                        parse_export(self.baseline),
                        body.get("playlist"),
                        self.client.music,
                        ready,
                    )
                    self._current(body)
                    return report
            if action == "cleanup":
                uid = body.get("uid")
                if (
                    uid not in approved(state)
                    or data["state"] != state
                    or not self.baseline
                    or not self.inspected
                    or uid not in self.inspected
                    or body.get("confirmed") is not True
                    or uid in ledger.get("cleanupIssues", {})
                ):
                    raise ValueError("Verify the current export before cleanup")
                track = state["tracks"][uid]
                self.client._check_folder(data)
                for path in (
                    self.client.music / track["name"],
                    self.client.root / "blobs" / track["sha256"],
                ):
                    if path.is_symlink() or digest(path) != track["sha256"]:
                        raise ValueError("Local MP3 verification failed")
                job = dict(
                    uid=uid,
                    hub=state["hub"],
                    revision=state["revision"],
                    generation=ledger["generation"],
                    source=track["tags"]["receipt"],
                    retry=body.get("retry"),
                    sha256=track["sha256"],
                    name=track["tags"]["sourceName"],
                    device=data["device"],
                    xml=hashlib.sha256(self.baseline).hexdigest(),
                )
                return self.client.request("POST", "/prep/cleanup", json=job).json()
            if action == "trial":
                uid = body.get("uid")
                receipt = ledger["devices"].get(data["device"], {}).get(uid)
                if (
                    data["state"] != state
                    or not self.baseline
                    or not receipt
                    or receipt["xml"] != body["baseline"]
                    or not self._matches_export(uid, receipt)
                ):
                    raise ValueError("Inspect and publish a fresh matching export before testing")
                self.client._check_folder(data)
                track = state["tracks"][uid]
                for path in (
                    self.client.music / track["name"],
                    self.client.root / "blobs" / track["sha256"],
                ):
                    if path.is_symlink() or digest(path) != track["sha256"]:
                        raise ValueError("Local audio or recovery copy changed")
                self._submit(
                    data,
                    state,
                    ledger,
                    action,
                    uid=uid,
                    xml=receipt["xml"],
                    test=body.get("test"),
                    usb=body.get("usb"),
                    firmware=body.get("firmware"),
                    confirmed=body.get("confirmed"),
                    restart=body.get("restart"),
                )
            elif action == "check":
                uid = body.get("uid")
                if uid not in approved(state) or data["state"] != state:
                    raise ValueError("Sync before checking prep.")
                native = ledger["devices"].get(data["device"], {}).get(uid)
                if not native or not self._matches_export(uid, native):
                    raise ValueError("Verify the latest native export before signing off.")
                track = state["tracks"][uid]
                self.client._check_folder(data)
                path = self.client.music / track["name"]
                if path.is_symlink() or digest(path) != track["sha256"]:
                    raise ValueError("Working audio changed")
                self._submit(data, state, ledger, action, uid=uid, checks=body.get("checks"))
            elif action in ("claim", "cancel", "release"):
                self._submit(data, state, ledger, action)
            elif action == "offer" and body.get("nativeChecked") is True:
                if not self.baseline or data["state"] != state:
                    raise ValueError("Sync and verify the current export first.")
                checkpoint = hashlib.sha256(self.baseline).hexdigest()
                if not ledger["published"] or any(
                    r["xml"] != checkpoint
                    or r["revision"] != state["revision"]
                    or not self._matches_export(uid, r)
                    for uid, r in ledger["published"].items()
                ):
                    raise ValueError("Verify all published tracks from this export before handoff.")
                self.client._check_folder(data)
                for uid in ledger["published"]:
                    track = state["tracks"][uid]
                    path = self.client.music / track["name"]
                    if path.is_symlink() or digest(path) != track["sha256"]:
                        raise ValueError(
                            "Working audio changed before handoff. Sync and inspect again."
                        )
                self._submit(data, state, ledger, action, checkpoint=checkpoint)
            else:
                raise ValueError("Check native backup and current device first.")
            return {}
