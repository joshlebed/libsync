"""Small wire fixtures stay independent of the current writer and of Git depth."""

import gzip
import io
import json

import pytest
from test_commands import playlist, reverse

from libsync import rule_refresh
from libsync.hub import Hub, Problem, backup_states
from libsync.projection import display_catalog


def rule(op):
    field = "year" if op in ("gt", "lt") else "title"
    return dict(match="all", conditions=[dict(field=field, op=op, value="2001")])


@pytest.mark.parametrize("version", [1, 2, 3])
def test_read_pre_upgrade_history(version):
    uid = "e22c64bb-f1bc-43c0-a2a1-aa498bb96379"
    header = dict(version=version, hub=uid)
    base = dict(hub=uid, device="lab", at="2026-01-01T00:00:00+00:00", summary="test", tracks={})
    revisions = [dict(base, revision=0), dict(base, revision=1)]
    if version == 2:
        revisions[1]["device"] = "rekordbox import"
        header["catalog"] = dict(
            playlists=[], folders=[], playlist_mappings=[], source_checksums={}
        )
    if version == 3:
        old = dict(match="any", conditions=[dict(field="year", op="min", value="1990")])
        revisions[1]["layout"] = dict(
            smart=[dict(parts=["Legacy"], rule=old)], folders=[], playlists=[]
        )
    body = (
        json.dumps(header)[:-1] + ',"states":[\n' + ",\n".join(map(json.dumps, revisions)) + "\n]}"
    )
    assert list(backup_states(io.BytesIO(gzip.compress(body.encode())))) == revisions


def legacy_readable(hub):
    # Frozen operator subset of the 37c30ad reader, across *every* archived revision.
    stream = io.BytesIO()
    hub.backup(stream)
    revisions = list(backup_states(io.BytesIO(stream.getvalue())))
    assert revisions[-1]["revision"] == hub.state()["revision"]
    return all(
        row["op"] in {"is", "min", "max", "contains", "excludes"}
        for state in revisions
        for item in state.get("layout", {}).get("smart", [])
        for row in item["rule"]["conditions"]
    )


def test_mixed_reader_transition(monkeypatch, tmp_path):
    monkeypatch.delenv("LIBSYNC_EXTENDED_RULES", raising=False)
    hub = Hub(tmp_path)
    original = playlist(hub, "smart", ["Old"], rule=rule("is"))
    catalog = display_catalog(original, {})
    for op in ("gt", "lt", "neq", "starts", "ends"):
        new = rule(op)
        for action, name in (("smart", "New"), ("rules", "Old")):
            with pytest.raises(Problem, match="Upgrade"):
                playlist(hub, action, [name], rule=new)
        item = dict(op="smart", parts=["New"], rule=new)
        with pytest.raises(Problem, match="Upgrade"):
            playlist(hub, "refresh", [], items=[item])
        assert hub.state() == original
        native = {("new",): dict(kind=4, parts=["New"], rule=new)}
        assert rule_refresh.compare(catalog, native, [])[0]["choices"] == []
    fixed = dict(catalog, playlists=[dict(parts=["New"], ids=[])])
    assert rule_refresh.compare(fixed, native, [])[0]["choices"] == []
    conflict = {("old",): dict(kind=4, parts=["Old"], rule=new)}
    row = rule_refresh.compare(catalog, conflict, [])[0]
    assert row["choices"] == ["push"] and not row["suggest"]
    assert legacy_readable(hub)
    monkeypatch.setenv("LIBSYNC_EXTENDED_RULES", "1")
    catalog = display_catalog(original, {})
    assert rule_refresh.compare(catalog, native, [])[0]["choices"] == ["pull"]
    playlist(hub, "refresh", [], items=[item])
    assert not legacy_readable(hub)
    monkeypatch.delenv("LIBSYNC_EXTENDED_RULES")
    reverse(hub)
    assert hub.state()["layout"] == original["layout"]
    assert not legacy_readable(hub)
