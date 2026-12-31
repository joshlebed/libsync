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


def test_deploy_pins_checked_commit_before_any_external_action(repo, monkeypatch):
    import shutil

    root, git = repo
    shutil.copyfile(verify.ROOT / "Makefile", root / "Makefile")
    git("add", "Makefile")
    git("commit", "-qm", "install")
    remote = root / ".git/fixture.git"
    git("init", "--bare", str(remote))
    git("remote", "add", "origin", str(remote))
    git("config", "status.showUntrackedFiles", "no")
    tools = root / ".git/bin"
    tools.mkdir()
    make = shutil.which("make")
    assert make
    for name, script in {
        "make": """
test "$1" = check-full || exit 2
case "$RESULT" in
  fail) exit 3 ;;
  edit) touch pending ;;
  move) git -c user.name=test -c user.email=dev@example.invalid -c commit.gpgsign=false commit --allow-empty -qm moved ;;
  pass) exit 0 ;;
esac
""",
        "ssh": 'echo "$*" >.git/call',
    }.items():
        file = tools / name
        file.write_text("#!/bin/sh\n" + script)
        file.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tools}:/usr/bin:/bin")
    for key in ("HUB_REPO", "HUB_HOST", "HUB_STORE"):
        monkeypatch.setenv(key, "unused")
    for result in ("fail", "edit", "move", "pass"):
        monkeypatch.setenv("RESULT", result)
        code = subprocess.run([make, "deploy"], cwd=root).returncode
        if result == "pass":
            assert code == 0
            head = v.git(root, "rev-parse", "HEAD")
            assert (
                v.git(remote, "rev-parse", v.git(root, "symbolic-ref", "HEAD").decode().strip())
                == head
            )
            assert head.decode().strip() in (root / ".git/call").read_text()
        else:
            assert code
            assert not (root / ".git/call").exists()
            assert not v.git(remote, "for-each-ref")
            (root / "pending").unlink(missing_ok=True)


def test_lab_registration_is_explicit_and_checkout_local(repo, monkeypatch):
    import dev

    root, git = repo
    monkeypatch.setattr(dev, "ROOT", root)
    monkeypatch.delenv("PORTABLE", raising=False)
    with pytest.raises(ValueError, match="No disposable"):
        dev.main("verify-native")
    git("config", "libsync.lab", "relative")
    with pytest.raises(ValueError, match="Repair"):
        dev.main("doctor")
    adapter = root / "trusted adapter"
    adapter.write_text('#!/bin/sh\necho "$1" >called\nexit 13\n')
    adapter.chmod(0o700)
    git("config", "libsync.lab", str(adapter))
    monkeypatch.setenv("PORTABLE", "1")
    with pytest.raises(ValueError, match="No disposable"):
        dev.main("verify-native")
    monkeypatch.delenv("PORTABLE")
    assert dev.main("verify-native") == 13
    assert (root / "called").read_text().strip() == "verify-native"
    with pytest.raises(ValueError, match="Unknown"):
        dev.main("deploy")


def test_status_never_promotes_a_focused_or_stale_pass(repo, capsys):
    import dev

    root, _ = repo

    def check(expected):
        dev.status(root)
        assert "Portable rehearsal " + expected in capsys.readouterr().out

    def simulate(folder, record):
        names = ["selected"] if record["target"] == "changed" else ["full", "webkit"]
        for name in names:
            (folder / (name + ".xml")).write_text("<suite><testcase/></suite>")

    verify.execute(root, "changed", simulate)
    check("no full result")
    verify.execute(root, "full", simulate)
    check("passed")
    (root / "uv.lock").write_text("changed")
    verify.execute(root, "changed", simulate)
    check("unconfirmed or stale")
    latest = max(verify.runs(root).glob("*/summary.json"))
    passed = json.loads(latest.read_text())
    latest.write_text(json.dumps(dict(passed, selection=["full"], suites={})))
    check("unknown")
    latest.write_text("{")
    check("unknown")


def test_replay_preserves_groups_on_changed_code_and_ignores_saved_commands(repo, capsys):
    root, _ = repo

    def failure(folder, record):
        record.update(selection=["sync"], command="ignored", step="selected")
        (folder / "selected.xml").write_text(
            '<suite><testcase name="bad"><failure/></testcase></suite>'
        )

    with pytest.raises(ValueError):
        verify.execute(root, "changed", failure)
    folder = next(verify.runs(root).iterdir())
    (root / "uv.lock").write_text("new")
    verify.diagnose(root, folder.name)
    out = capsys.readouterr().out
    assert "bad" in out and "Same starting source False" in out

    def again(folder, record):
        assert "command" not in record and record["selection"] == ["sync"]
        (folder / "selected.xml").write_text("<suite><testcase/></suite>")

    result = verify.replay(root, folder.name, again)
    assert result["replayOf"] == folder.name and result["state"] == "passed"
    for target, groups in (
        ("native", ["full"]),
        ("full", ["quick"]),
        ("changed", ["--collect-only"]),
    ):
        verify.save(folder, dict(target=target, selection=groups, state="failed"))
        with pytest.raises(ValueError, match="replayable"):
            verify.replay(root, folder.name, again)
    with pytest.raises(ValueError):
        verify.previous(root, "../" + folder.name)
    link = verify.runs(root) / "1234567890123456789-0badcafe"
    link.symlink_to(folder)
    with pytest.raises(ValueError, match="redirected"):
        verify.previous(root, link.name)
