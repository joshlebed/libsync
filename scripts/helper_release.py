"""Build from a Git commit or install a verified helper in an existing private directory."""

import argparse
import fcntl
import hashlib
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from contextlib import closing
from pathlib import Path

EXCLUDE = {"__main__.py", "cli.py", "seed.py", "lab.py"}
EXTENSIONS = {".py", ".html", ".js", ".css"}


def files(package):
    if package.is_symlink() or not package.is_dir():
        raise ValueError("Expected a private helper package")
    for path in sorted(package.iterdir()):
        if path.is_symlink():
            raise ValueError("Unexpected symbolic link")
        if path.name == "__pycache__" and path.is_dir():
            continue
        if not path.is_file() or path.suffix not in EXTENSIONS:
            raise ValueError(f"Review unexpected package file {path.name}")
        yield path


def fingerprint(package):
    digest = hashlib.sha256()
    for path in files(package):
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def build(output, ref):
    commit = subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", ref + "^{commit}"], text=True
    ).strip()
    names = subprocess.check_output(
        ["git", "ls-tree", "--name-only", commit + ":src/libsync"], text=True
    ).splitlines()
    paths = [
        "libsync/" + name
        for name in names
        if Path(name).suffix in EXTENSIONS and name not in EXCLUDE
    ]
    data = subprocess.check_output(
        ["git", "archive", "--format=tar.gz", commit + ":src", "--", *paths]
    )
    with output.open("xb") as f:
        f.write(data)
    print(commit, hashlib.sha256(data).hexdigest())


def unpack(archive, expected, target):
    data = archive.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Release digest mismatch")
    target.mkdir(mode=0o700)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for member in tar:
            if member.isdir() and member.name == "libsync":
                continue
            path = Path(member.name)
            if (
                not member.isfile()
                or path.parent != Path("libsync")
                or path.suffix not in EXTENSIONS
                or member.size > 4 * 1024 * 1024
            ):
                raise ValueError("Unexpected helper archive member")
            with (target / path.name).open("xb") as f:
                f.write(tar.extractfile(member).read())


def smoke(package):
    code = """
import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from libsync import viewer,desk,client,shell
assert Path(viewer.__file__).resolve().parent==Path(sys.argv[1])/'libsync'
assert shell.bundle()[0] and shell.bundle(soulseek=True)[0]
# Also support rolling back to a package predating the login helper.
if hasattr(shell, "desktop"):
    from libsync import companion
    assert shell.desktop("https://example.invalid:1234") and shell.state_page(True)
"""
    subprocess.run([sys.executable, "-I", "-B", "-c", code, str(package.parent)], check=True)


def switch(root, candidate, expected):
    workspace = root / "workspace"
    with (workspace / "sync.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with closing(
            sqlite3.connect((workspace / "client.db").as_uri() + "?mode=ro", uri=True)
        ) as db:
            pending = db.execute("SELECT value FROM settings WHERE key='pending'").fetchone()
            if not pending or json.loads(pending[0]) is not None:
                raise ValueError("Resolve pending sync before changing the helper")
        _install(root, candidate, expected)


def _install(root, candidate, expected):
    current = root / "src" / "libsync"
    if root.is_symlink() or current.parent.is_symlink() or fingerprint(current) != expected:
        raise ValueError("Installed helper changed. Inspect it before updating.")
    smoke(candidate)
    new = fingerprint(candidate)
    if new == expected:
        print("Already installed", new)
        return
    backup = Path(tempfile.mkdtemp(prefix="helper-release.", dir=root))
    previous = backup / "libsync"
    (backup / "previous.sha256").write_text(expected)
    current.rename(previous)
    try:
        candidate.rename(current)
        if fingerprint(current) != new:
            raise ValueError("Installation mismatch")
        smoke(current)
    except BaseException:
        if current.exists():
            current.rename(candidate)
        previous.rename(current)
        raise
    print("Installed", new, "rollback", backup.name)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_subparsers(dest="command", required=True)
    pack = commands.add_parser("build")
    pack.add_argument("archive", type=Path)
    pack.add_argument("--ref", default="HEAD")
    install = commands.add_parser("install")
    install.add_argument("archive", type=Path)
    install.add_argument("sha256")
    install.add_argument("expected")
    rollback = commands.add_parser("rollback")
    rollback.add_argument("directory")
    rollback.add_argument("expected")
    commands.add_parser("status")
    args = p.parse_args()
    root = Path.cwd()
    if args.command == "build":
        build(args.archive, args.ref)
    elif args.command == "status":
        print(fingerprint(root / "src" / "libsync"))
    elif args.command == "install":
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            candidate = Path(tmp) / "libsync"
            unpack(args.archive, args.sha256, candidate)
            switch(root, candidate, args.expected)
    else:
        if not re.fullmatch(r"helper-release\.[\w-]+", args.directory):
            raise ValueError("Invalid rollback directory")
        previous = root / args.directory
        if (
            previous.is_symlink()
            or fingerprint(previous / "libsync") != (previous / "previous.sha256").read_text()
        ):
            raise ValueError("Rollback package changed")
        switch(root, previous / "libsync", args.expected)


if __name__ == "__main__":
    os.umask(0o077)
    main()
