"""Shared offline check selection and source identity. No application dependencies."""

import hashlib
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

FOCUSED = {
    "desktop": ("desktop", "catalog", "catalog_browser", "hosted"),
    "staging": ("staging", "autofill"),
    "native": (
        "native",
        "observation",
        "review_plans",
        "exchange",
        "native_filing",
        "rule_refresh",
    ),
    "sync": ("library_sync", "sync_browser"),
    "providers": ("soulseek_web", "spotify_hub"),
    "playlists": ("commands", "catalog", "rule_refresh", "native_filing"),
}
MODULES = {name: key for key, names in FOCUSED.items() for name in names}
MODULES.update(
    viewer="desktop",
    gateway="desktop",
    shell="desktop",
    catalog="desktop",
    client="sync",
    merge="sync",
    stage_routes="staging",
    spotify="providers",
    soulseek="providers",
    smart="playlists",
    playlists="playlists",
    native_filing="native",
    rule_refresh="native",
    rule_store="native",
    rekordbox="native",
)


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, *args])


def paths(root, *args):
    return {os.fsdecode(p) for p in git(root, *args, "-z").split(b"\0") if p}


def base_commit(root, ref=None):
    """Include committed work even on a clean branch or after pushing main."""
    if ref:
        return (
            git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}")
            .decode()
            .strip()
        )
    head = git(root, "rev-parse", "HEAD").decode().strip()
    for args in [("merge-base", "HEAD", "origin/main"), ("rev-parse", "--verify", "HEAD^")]:
        result = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True)
        if result.returncode:
            return None
        if result.stdout.strip() != head:
            return result.stdout.strip()
    return None


def changes(root, ref=None):
    base = base_commit(root, ref)
    files = paths(root, "ls-files", "--others", "--exclude-standard")
    if base is None:
        return files | paths(root, "ls-files", "--cached")
    # Include reversions in progress as well as net changes relative to the base.
    files.update(paths(root, "diff", "--name-only", "--no-renames", base, "HEAD"))
    for point in (base, "HEAD"):
        files.update(paths(root, "diff", "--name-only", "--no-renames", point))
    return files | paths(root, "diff", "--cached", "--name-only", "--no-renames", "HEAD")


def selection(lab, lib):
    if any(
        p.startswith(("scripts/rekordbox-lab/", "fixtures/rekordbox-lab/"))
        or p in {"Makefile", "scripts/tests/rekordbox-lab.test.sh"}
        for p in lab
    ):
        return ["full"]
    groups = set()
    for name in lib:
        path = Path(name)
        if path.suffix == ".md":
            continue
        key = MODULES.get(path.stem.removeprefix("test_"))
        if not key or str(path.parent) not in ("src/libsync", "tests/integration"):
            return ["full"]
        if path.parent == Path("tests/integration") and name not in focused_tests([key]):
            return ["full"]
        groups.add(key)
    return sorted(groups) or ["quick"]


def focused_tests(groups):
    tests = {
        f"tests/integration/test_{test}.py" for group in groups for test in FOCUSED.get(group, ())
    }
    return ["tests/unit", *sorted(tests)]


def source(root):
    """Fingerprint tracked and non-ignored untracked paths without publishing names."""
    files = paths(root, "ls-files", "--cached", "--others", "--exclude-standard")
    digest = hashlib.sha256()
    locks = {}
    for name in sorted(files):
        p = root / name
        try:
            mode = p.lstat().st_mode
        except FileNotFoundError:
            mode = 0
            value = "absent"
        else:
            if stat.S_ISLNK(mode):
                value = hashlib.sha256(os.fsencode(os.readlink(p))).hexdigest()
            elif stat.S_ISREG(mode):
                with p.open("rb") as f:
                    # "make status" can run before setup on a system Python 3.9.
                    content = hashlib.sha256()
                    while block := f.read(1024 * 1024):
                        content.update(block)
                    value = content.hexdigest()
            else:
                raise ValueError("Unexpected file type in verification inputs")
        digest.update(json.dumps([name, mode & 0o170111, value]).encode() + b"\n")
        if name in ("uv.lock", "package-lock.json"):
            locks[name] = value
    return dict(
        commit=git(root, "rev-parse", "HEAD").decode().strip(),
        dirty=bool(git(root, "status", "--porcelain", "--untracked-files=all")),
        sha256=digest.hexdigest(),
        locks=locks,
    )


def counts(cases):
    return dict(
        total=len(cases),
        skipped=sum(c.find("skipped") is not None for c in cases),
        failed=sum(any(c.find(k) is not None for k in ("failure", "error")) for c in cases),
    )


def postgres_bin():
    pg = os.getenv("LIBSYNC_PG_BIN")
    if not pg:
        if not shutil.which("pg_config"):
            raise ValueError("Set LIBSYNC_PG_BIN to the directory containing initdb and pg_ctl.")
        pg = subprocess.check_output(["pg_config", "--bindir"], text=True).strip()
    return str(Path(pg).resolve())
