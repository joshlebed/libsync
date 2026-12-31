"""Use disposable git histories. Never modify the calling checkout."""

import json
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import verification as v
import verify


@pytest.fixture
def repo(tmp_path):
    root = tmp_path.resolve()

    def git(*args):
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=dev",
                "-c",
                "user.email=dev@example.invalid",
                "-c",
                "commit.gpgsign=false",
                *args,
            ],
            cwd=root,
            check=True,
        )

    git("init", "-q")
    (root / "uv.lock").write_text("lock")
    git("add", ".")
    git("commit", "-qm", "base")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    return root, git


def test_unpublished_series_and_clean_tip(repo):
    root, git = repo
    code = root / "src/libsync"
    code.mkdir(parents=True)
    (code / "merge.py").write_text("first")
    git("add", ".")
    git("commit", "-qm", "fix")
    assert v.selection([], v.changes(root)) == ["sync"]
    (root / "guide.md").write_text("last")
    git("add", ".")
    git("commit", "-qm", "notes")
    assert v.selection([], v.changes(root)) == ["sync"]
    assert v.selection([], v.changes(root, "HEAD^")) == ["quick"]
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    assert v.changes(root) == {"guide.md"}
    (code / "merge.py").unlink()
    git("add", "-u")
    (code / "playlists.js").write_text("new")
    assert v.selection([], v.changes(root)) == ["playlists", "sync"]
    (root / "unknown file").write_text("more")
    assert v.selection([], v.changes(root)) == ["full"]
    with pytest.raises(subprocess.CalledProcessError):
        v.changes(root, "--help")


def test_source_identifies_uncommitted_bytes_and_locks(repo):
    root, git = repo
    start = v.source(root)
    (root / "uv.lock").write_text("change")
    assert v.source(root)["locks"] != start["locks"]
    f = root / "untracked"
    f.write_text("first")
    edited = v.source(root)
    f.write_text("again")
    assert v.source(root)["sha256"] != edited["sha256"]
    git("add", ".")
    assert v.source(root)["dirty"]
    f.unlink()
    assert v.source(root)["sha256"] != edited["sha256"]


def test_evidence_rejects_drift(repo):
    root, _ = repo

    def mutate(folder, record):
        (root / "uv.lock").write_text("oops")

    with pytest.raises(ValueError, match="changed"):
        verify.execute(root, "full", mutate)
    report = json.loads(next(verify.runs(root).glob("*/summary.json")).read_text())
    assert report["state"] == "failed" and report["source"] != report["end"]
    assert v.counts(
        ET.fromstring("<suite><case/><case><skipped/></case><case><failure/></case></suite>")
    ) == dict(total=3, skipped=1, failed=1)


def test_source_alias_cannot_hide_a_new_test():
    assert v.selection([], ["tests/integration/test_merge.py"]) == ["full"]
    assert v.selection([], ["tests/integration/test_gateway.py"]) == ["full"]
    tests = v.focused_tests(["native", "playlists", "sync", "desktop"])
    assert "tests/unit" in tests and len(tests) == len(set(tests))
    assert "tests/integration/test_hosted.py" in tests
    assert "tests/integration/test_review_plans.py" in tests
    assert all((verify.ROOT / test).exists() for test in tests)


@pytest.mark.parametrize(
    "xml", ["", "<suite/>", "<broken", "<suite><testcase><skipped/></testcase></suite>"]
)
def test_missing_or_partial_results_cannot_pass(repo, xml):
    def partial(folder, record):
        (folder / "full.xml").write_text("<suite><testcase/></suite>")
        if xml:
            (folder / "webkit.xml").write_text(xml)

    with pytest.raises(ValueError, match="Missing"):
        verify.execute(repo[0], "full", partial)
