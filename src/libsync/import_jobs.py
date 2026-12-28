"""One approved local import at a time. Never replay a native import or a sync."""

import hashlib
import json
import os
import tempfile
from pathlib import Path

from libsync.durable import publish
from libsync.exchange import digest, package
from libsync.prep import track_digest


class Imports:
    def __init__(self, root):
        self.root = root
        self.pointer = root / "current-import.json"

    def begin(self, device, state, ledger, ids, raw):
        xml = hashlib.sha256(raw).hexdigest()
        job = dict(
            version=1,
            device=device,
            hub=state["hub"],
            revision=state["revision"],
            generation=ledger["generation"],
            ids=list(ids),
            xml=xml,
        )
        key = track_digest(job)
        publish(self.root / (xml + ".xml"), raw, immutable=True)
        publish(self.pointer, json.dumps(dict(job=job, key=key)).encode())
        return key

    def raw(self, xml):
        if len(xml) != 64 or any(c not in "0123456789abcdef" for c in xml):
            raise ValueError("Invalid XML identity")
        path = self.root / (xml + ".xml")
        if path.is_symlink() or not path.is_file() or digest(path) != xml:
            raise ValueError("Import checkpoint changed. Inspect the collection again.")
        return path.read_bytes()

    def current(self):
        if self.root.is_symlink() or self.pointer.is_symlink():
            raise ValueError("Unsafe import checkpoint")
        if not self.pointer.exists():
            return None
        entry = json.loads(self.pointer.read_bytes())
        job = entry["job"]
        if entry["key"] != track_digest(job) or job["version"] != 1:
            raise ValueError("Invalid import checkpoint")
        return job, entry["key"]

    def _result(self, out):
        if out.is_symlink() or not out.is_dir():
            raise ValueError("Import package unavailable")
        index = out / "checksums.json"
        if index.is_symlink() or not index.is_file():
            raise ValueError("Incomplete import package")
        expected = json.loads(index.read_bytes())
        if not isinstance(expected, dict) or set(expected) | {"checksums.json"} != {
            p.name for p in out.iterdir() if p.name != ".DS_Store"
        }:
            raise ValueError("Unexpected import files")
        for name, sha in expected.items():
            file = out / name
            if file.parent != out or file.is_symlink() or not file.is_file() or digest(file) != sha:
                raise ValueError(
                    "Import package changed. Inspect the collection before rebuilding."
                )
        if "manifest.json" not in expected:
            raise ValueError("Missing import manifest")
        return {**json.loads((out / "manifest.json").read_bytes()), "directory": str(out)}

    def describe(self, device, state, ledger):
        entry = self.current()
        if not entry:
            return None, None
        job, key = entry
        if job["device"] != device or job["hub"] != state["hub"]:
            raise ValueError("This import belongs to another workspace")
        if job["revision"] != state["revision"] or job["generation"] != ledger["generation"]:
            return None, None
        out = self.root / ("review-" + key)
        if out.is_symlink():
            raise ValueError("Unsafe import package")
        if not out.exists():
            return dict(key=key, count=len(job["ids"])), None
        return None, self._result(out)

    def finish(self, key, device, state, ledger, music):
        entry = self.current()
        if not entry or key != entry[1]:
            raise ValueError("The selected batch changed. Review again.")
        job = entry[0]
        pending, existing = self.describe(device, state, ledger)
        if existing:
            return existing
        if not pending:
            raise ValueError("The catalog or active Mac changed. Preview again.")
        raw = self.raw(job["xml"])
        out = self.root / ("review-" + key)
        with tempfile.TemporaryDirectory(dir=self.root) as scratch:
            result = package(
                state, music, job["ids"], Path(scratch), baseline=raw, handoff=ledger["published"]
            )
            folder = Path(result["directory"])
            checks = {p.name: digest(p) for p in folder.iterdir()}
            publish(folder / "checksums.json", json.dumps(checks).encode(), immutable=True)
            folder.rename(out)
            fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        return self._result(out)
