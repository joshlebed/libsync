"""Build an immutable, verified ID3 derivative without editing the approved source."""

from pathlib import Path
from tempfile import TemporaryDirectory

from libsync.intake_audio import FRAMES, _payload, probe, render, text_fields
from libsync.records import Admission


def _untouched(audio, edits):
    excluded = {FRAMES[k] for k in edits}
    return {
        key: frame for key, frame in (audio.tags or {}).items() if frame.FrameID not in excluded
    }


def derivative(hub, uid, track, edits):
    tags = track["tags"]
    sha = track["sha256"]
    source = hub.blob(sha)
    hub._verify(sha)
    audio, info = probe(source)
    if not info["copy"]:
        raise ValueError(
            "Only supported 320 kbps MP3s can be retagged. Use a catalog edit instead."
        )
    before = text_fields(audio)
    if all(before.get(k, "") == v for k, v in edits.items()):
        return sha
    payload = _payload(source)
    if tags.get("receipt") and payload != tags.get("audioHash"):
        raise ValueError("Audio differs from the admitted recording")
    with TemporaryDirectory() as folder:
        output = Path(folder) / "working.mp3"
        new = render(
            source, output, dict(preview=sha, source=info, audio=payload), {**before, **edits}, None
        )
        checked, _ = probe(output)
        if _untouched(audio, edits) != _untouched(checked, edits):
            raise ValueError("Retagging would change unrelated frames. Use a catalog edit instead.")
        with output.open("rb") as f:
            hub.upload(new, f, output.stat().st_size)
    return new


def install_hash(hub, db, uid, track, new):
    import json

    tags = track["tags"]
    if "receipt" in tags:
        row = hub.sql(
            db, "SELECT payload FROM libsync_intake WHERE hub=? AND id=?", hub.id, tags["receipt"]
        ).fetchone()
        receipt = Admission.current(uid, track)
        if not row or not receipt.matches(json.loads(row[0])):
            raise ValueError("Approval evidence is missing or stale")
        tags.update(approvedSha=receipt.approved, retaggedSha=new)
    track["sha256"] = new
