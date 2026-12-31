"""Parse synthetic modules without executing module-level effects."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from boundaries import cycles, dependencies, describe


def test_deferred_imports_and_transitive_cycles(tmp_path):
    (tmp_path / "a.py").write_text("raise Exception()\nfrom . import b as sibling\n")
    (tmp_path / "b.py").write_text("def later():\n    from libsync.c import call, another\n")
    (tmp_path / "c.py").write_text("import libsync.a as a\nfrom .d import helper\n")
    (tmp_path / "d.py").write_text("import a\nfrom third_party import b\n")
    (tmp_path / "e.py").write_text("from libsync import a, d\n")
    graph = dependencies(tmp_path)
    assert cycles(graph) == [("a", "b", "c")]
    assert graph["d"] == {}
    assert describe(graph, "c").endswith("Imported by b.py:2")
    assert "Imported by c.py:1, e.py:1" in describe(graph, "a")
    with pytest.raises(ValueError):
        describe(graph, "../a")
