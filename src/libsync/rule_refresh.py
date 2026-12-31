"""Three-way comparison for one Mac. A refresh never guesses a rename or a deletion."""

import json
import secrets
import time

from libsync import smart
from libsync.durable import publish
from libsync.exchange import XML_FIELDS, playlist_key
from libsync.rule_store import RuleStore


def check_results(state, observed):
    """Evaluate on the exported track fields, so catalog drift cannot mask a rule difference."""
    definitions = state.get("layout", {}).get("smart", [])
    if not definitions:
        return []
    fields = {**XML_FIELDS, "duration": "TotalTime", "plays": "PlayCount", "key": "Tonality"}
    tracks = {
        uid: dict(tags={k: entry["attrs"].get(v, "") for k, v in fields.items()})
        for uid, entry in observed["tracks"].items()
    }
    result = []
    for item in definitions:
        try:
            smart.check_native(item["rule"])
        except ValueError:
            continue
        parts = item["parts"]
        actual = observed["lists"].get(playlist_key(parts))
        if actual is None:
            result.append(dict(parts=parts, status="missing"))
            continue
        expected = set(smart.members(item["rule"], tracks))
        present = set(actual["ids"])
        missing, extra = sorted(expected - present), sorted(present - expected)
        duplicates = len(actual["ids"]) - len(present)
        result.append(
            dict(
                parts=parts,
                status="different" if missing or extra or duplicates else "match",
                count=len(present),
                missing=len(missing),
                extra=len(extra),
                duplicates=duplicates,
                missingIds=missing[:20],
                extraIds=extra[:20],
            )
        )
    return result


def _index(rows):
    result = {}
    for item in rows:
        k = playlist_key(item["parts"])
        if k in result:
            raise ValueError("Resolve duplicate playlist names before refreshing.")
        result[k] = item
    return result


def compare(catalog, native, previous):
    shared = _index(
        catalog["playlists"]
        + catalog.get("smart", [])
        + [dict(parts=p) for p in catalog["folders"]]
    )
    baseline = _index(previous)
    moved = {row["uuid"]: k for k, row in baseline.items()}
    keys = {k for k, item in native.items() if item["kind"] == 4} | {
        k for k, item in shared.items() if "rule" in item
    }
    rows = []
    for k in sorted(keys):
        local = native.get(k, {})
        hub = shared.get(k, {})
        prior = baseline.get(k, {})
        a, b = local.get("rule"), hub.get("rule")
        parts = (local or hub)["parts"]
        row = dict(parts=parts, rekordbox=a, libsync=b, choices=[], suggest="", reason="")
        rows.append(row)
        if local.get("blocked"):
            row["reason"] = "Unsupported native rule or index. Kept unchanged."
        elif local and hub and local["parts"] != hub["parts"]:
            row["reason"] = "Check spelling and capitalization on both sides."
        elif local and local["kind"] != 4:
            row["reason"] = "A regular playlist or folder already uses this name in Rekordbox."
        elif (
            prior
            and (not a or not b or prior["uuid"] != local.get("uuid"))
            or local.get("uuid") in moved
            and moved[local["uuid"]] != k
        ):
            row["reason"] = (
                "Previously linked playlist moved, disappeared or changed identity. Review separately."
            )
        elif a and hub and not b:
            if "ids" in hub:
                row.update(
                    choices=["adopt"],
                    reason=f"Replace the imported list of {len(hub['ids'])} entries with this rule? Linked or edited lists stay protected.",
                )
            else:
                row["reason"] = "This name is a folder in libsync."
        elif len(k) > 1 and (
            native.get(k[:-1], {}).get("kind") != 1 or list(parts[:-1]) not in catalog["folders"]
        ):
            row["reason"] = "Create the same folder on both sides first."
        elif not a:
            row.update(choices=["push"], suggest="push")
        elif not b:
            row.update(choices=["pull"], suggest="pull")
        elif a == b:
            rows.pop()
        elif prior and prior["rule"] == a:
            row.update(choices=["push"], suggest="push")
        elif prior and prior["rule"] == b:
            row.update(choices=["pull"], suggest="pull")
        else:
            row.update(
                choices=["pull", "push"], reason="Different rules. Choose which one to keep."
            )
        if a and not catalog.get("extendedRules") and smart.requires_upgrade(a):
            if set(row["choices"]) & {"pull", "adopt"}:
                choices = [choice for choice in row["choices"] if choice == "push"]
                row.update(choices=choices, suggest="", reason=smart.UPGRADE)
        if b:
            try:
                smart.check_native(b)
            except ValueError:
                row.update(
                    choices=[],
                    suggest="",
                    reason="Existing libsync rule has no supported native equivalent.",
                )
    return rows


class Refresh:
    """Called under the local sync lock. All rule data is rebuilt from trusted sources."""

    def __init__(self, client, workspace):
        self.client = client
        self.workspace = workspace
        self.path = workspace / "rule-baseline.json"
        self.pending = None

    def _edit(self, command):
        return self.client.request("POST", "/edit", headers={"X-libsync": "1"}, json=command).json()

    def _catalog(self, revision):
        catalog = self.client.request("GET", "/catalog").json()
        if catalog["revision"] != revision:
            raise ValueError("Library changed. Refresh again.")
        return catalog

    def _check_handoff(self, generation):
        if self.client.request("GET", "/prep").json()["generation"] != generation:
            raise ValueError("Prep ownership changed. Review on the active Mac.")

    def _remember(self, identity, previous, native, shared, rows):
        # Only confirmed equality can establish a common ancestor. A moved,
        # unsupported or replaced playlist must never silently acquire a link.
        linked = _index(previous)
        blocked = {playlist_key(r["parts"]) for r in rows if not r["choices"]}
        for k, item in native.items():
            if (
                item.get("rule")
                and item["rule"] == shared.get(k, {}).get("rule")
                and item["parts"] == shared[k]["parts"]
                and k not in blocked
            ):
                linked[k] = dict(parts=item["parts"], uuid=item["uuid"], rule=item["rule"])
        entries = list(linked.values())
        if entries != previous:
            publish(self.path, json.dumps(dict(identity=identity, entries=entries)).encode())

    def review(self, body, state):
        store = RuleStore(self.workspace)
        stamp = store.stamp()
        catalog = self._catalog(state["revision"])
        identity = [state["hub"], str(store.root)]
        baseline = json.loads(self.path.read_bytes()) if self.path.exists() else {}
        previous = baseline.get("entries", []) if baseline.get("identity") == identity else []
        with store.stage(stamp) as (_, native):
            rows = compare(catalog, native, previous)
        evidence = (stamp, identity, state["revision"], body.get("generation"), rows)
        if body["action"] == "rulePreview":
            if not rows:
                self._remember(identity, previous, native, _index(catalog.get("smart", [])), rows)
            token = secrets.token_urlsafe()
            self.pending = (token, evidence, time.monotonic() + 600)
            return dict(token=token, rows=rows, revision=state["revision"])
        pending, self.pending = self.pending, None
        if (
            not pending
            or pending[:2] != (body.get("token"), evidence)
            or time.monotonic() > pending[2]
        ):
            raise ValueError("Preview expired. Refresh Rekordbox again.")
        choices = body.get("choices")
        if not isinstance(choices, list) or len(choices) != len(rows) or not any(choices):
            raise ValueError("Review the playlist changes first.")
        imports, updates = [], []
        for row, choice in zip(rows, choices, strict=True):
            if choice == "":
                continue
            if choice not in row["choices"]:
                raise ValueError("Invalid playlist decision.")
            if choice == "push":
                updates.append(dict(parts=row["parts"], rule=row["libsync"]))
            else:
                op = "adopt" if choice == "adopt" else "rules" if row["libsync"] else "smart"
                imports.append(dict(op=op, parts=row["parts"], rule=row["rekordbox"]))
        revision = state["revision"]
        with store.stage(stamp, updates) as (folder, verified):
            backup = ""
            if imports:
                request = dict(revision=revision, playlist=dict(op="refresh", items=imports))
                preview = self._edit(request)
                if store.stamp() != stamp:
                    raise ValueError("Rekordbox changed. Refresh again.")
                self._check_handoff(body["generation"])
                revision = self._edit({**request, "confirm": preview["token"]})["revision"]
            try:
                catalog = self._catalog(revision)
                shared = _index(catalog.get("smart", []))
                for row in imports + updates:
                    k = playlist_key(row["parts"])
                    if any(
                        index.get(k, {}).get("rule") != row["rule"] for index in (shared, verified)
                    ):
                        raise ValueError("The reviewed rules no longer agree. Refresh again.")
                self._check_handoff(body["generation"])
                if updates:
                    backup = store.install(folder, stamp)
                elif store.stamp() != stamp:
                    raise ValueError("Rekordbox changed during import.")
            except (ValueError, OSError) as exc:
                if imports:
                    raise ValueError(
                        "Imports were saved in libsync. Local refresh incomplete. Check recovery copies and refresh again."
                    ) from exc
                raise
            try:
                self._remember(identity, previous, verified, shared, rows)
            except OSError as exc:
                raise ValueError(
                    "Rules saved. Could not save the comparison on this Mac. Refresh again."
                ) from exc
        return dict(revision=revision, imported=len(imports), written=len(updates), backup=backup)
