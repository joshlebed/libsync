"""Install and roll back with an isolated helper, a closed workspace and no hub."""

import hashlib
import subprocess
import sys
from pathlib import Path

from libsync.client import Client, initialize

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "helper_release.py"


def test_pack_install_rollback_and_pending_guard(tmp_path):
    def run(*args, success=True):
        proc = subprocess.run(
            [sys.executable, "-B", SCRIPT, *args], cwd=tmp_path, text=True, capture_output=True
        )
        assert (proc.returncode == 0) == success, proc.stderr
        return proc.stdout.strip()

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    package = tmp_path / "src" / "libsync"
    package.mkdir(parents=True)
    for module in ("__init__", "viewer", "desk", "client"):
        (package / f"{module}.py").write_text("")
    (package / "shell.py").write_text('def bundle(soulseek=False): return (b"new",)')
    git("init")
    git("add", "src")
    git(
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-m",
        "test",
    )
    archive = tmp_path / "helper.tgz"
    sha = run("build", archive).split()[-1]
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == sha
    initialize(tmp_path / "workspace", "test", 1234)
    c = Client(tmp_path / "workspace", "unused")
    new = run("status")
    (package / "shell.py").write_text('def bundle(soulseek=False): return (b"old",)')
    old = run("status")
    run("install", archive, "bad", old, success=False)
    run("install", archive, sha, new, success=False)
    c.save(pending={"example": True})
    run("install", archive, sha, old, success=False)
    assert run("status") == old
    c.save(pending=None)
    before = c.read()
    backup = run("install", archive, sha, old).split()[-1]
    assert run("status") == new
    run("rollback", backup, new)
    assert run("status") == old and c.read() == before
