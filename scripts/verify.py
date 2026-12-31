"""Run reproducible checks against the working tree and retain private receipts."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree

from verification import changes, counts, focused_tests, git, postgres_bin, selection, source

ROOT = Path(__file__).resolve().parents[1]


def runs(root):
    return Path(
        os.fsdecode(
            git(root, "rev-parse", "--path-format=absolute", "--git-path", "libsync-runs")
        ).strip()
    )


def save(folder, record):
    tmp = folder / "summary.tmp"
    tmp.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    tmp.replace(folder / "summary.json")


def complete(record):
    full = record.get("target") == "full" or record.get("selection") == ["full"]
    expected = {"full", "webkit"} if full else {"selected"}
    suites = record.get("suites")
    return (
        isinstance(suites, dict)
        and set(suites) == expected
        and all(
            isinstance(s, dict)
            and type(s.get("total")) is int
            and s["total"] > 0
            and s.get("skipped") == s.get("failed") == 0
            for s in suites.values()
        )
    )


def execute(root, target, action):
    folder = runs(root) / (str(time.time_ns()) + "-" + uuid4().hex[:8])
    folder.mkdir(parents=True, mode=0o700)
    print("Verification report", folder / "summary.json", flush=True)
    record = dict(target=target, state="running", source=source(root), suites={})
    save(folder, record)
    try:
        try:
            action(folder, record)
        finally:
            record["end"] = source(root)
            for path in folder.glob("*.xml"):
                try:
                    record["suites"][path.stem] = counts(
                        ElementTree.parse(path).findall(".//testcase")
                    )
                except ElementTree.ParseError:
                    record["suites"][path.stem] = {"error": "incomplete report"}
        if record["source"] != record["end"]:
            raise ValueError("Source changed during verification. Run again.")
        if not complete(record):
            raise ValueError("Missing, failed or skipped tests. Check the report and rerun.")
        record["state"] = "passed"
    except BaseException as error:
        record.update(state="failed", error=str(error))
        raise
    finally:
        save(folder, record)
    return record


def verify(folder, record):
    env = dict(os.environ)
    for key in list(env):
        if key.startswith(("PG", "LIBSYNC_", "SOULSEEK_", "SPOTIPY_", "PYTEST_")) and key not in {
            "LIBSYNC_PG_BIN",
            "LIBSYNC_BROWSER_CHANNEL",
        }:
            del env[key]
    env.update(
        PYTHONPATH=str(ROOT / "src"),
        PYTHONNOUSERSITE="1",
        LIBSYNC_DATA_DIR=str(folder / "data"),
        LIBSYNC_BROWSER_TEST="1",
    )
    groups = [record["target"]]
    if groups == ["changed"]:
        groups = selection([], changes(ROOT, os.getenv("BASE")))
    record["selection"] = groups
    print("Selected", *groups, flush=True)

    def run(*cmd):
        subprocess.run(cmd, cwd=ROOT, check=True, env=env)

    run("make", "check-style")
    run("npm", "run", "check")
    if groups == ["full"]:
        run(sys.executable, "scripts/check_full.py", str(folder))
        return
    if groups != ["quick"]:
        env["LIBSYNC_PG_BIN"] = postgres_bin()
    report = folder / "selected.xml"
    tests = focused_tests(groups)
    if groups == ["compat"]:
        tests += [
            "tests/integration/test_compatibility.py",
            "tests/integration/test_commands.py",
            "tests/integration/test_helper_release.py",
            "tests/integration/test_recovery.py",
            "tests/integration/test_catalog.py::test_playlist_interactions",
        ]
    run(sys.executable, "-m", "pytest", "-q", "--junitxml", str(report), *tests)


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] not in (["full"], ["changed"], ["compat"]):
        raise SystemExit("Expected full, changed or compat")
    try:
        execute(ROOT, sys.argv[1], verify)
    except (ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc)) from None
