"""Run reproducible checks against the working tree and retain private receipts."""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree

from verification import (
    FOCUSED,
    changes,
    counts,
    focused_tests,
    git,
    postgres_bin,
    selection,
    source,
)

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
                    cases = ElementTree.parse(path).findall(".//testcase")
                    record["suites"][path.stem] = counts(cases)
                    for case in cases:
                        if any(
                            case.find(kind) is not None for kind in ("error", "failure", "skipped")
                        ):
                            problems = record.setdefault("problems", [])
                            if len(problems) < 10:
                                problems.append(
                                    f"{path.stem} {case.get('classname')} {case.get('name')}"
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
        print("Inspect with make diagnose RUN=" + folder.name, file=sys.stderr)
        raise
    finally:
        save(folder, record)
    return record


def previous(root, key):
    if not re.fullmatch(r"[0-9]{19}-[a-f0-9]{8}", key):
        raise ValueError("Supply the printed RUN identifier, never a path.")
    path = runs(root) / key / "summary.json"
    if path.resolve() != path or not path.is_file():
        raise ValueError("Missing or redirected run")
    record = json.loads(path.read_text())
    if not isinstance(record, dict):
        raise ValueError("Invalid run")
    return record


def replay(root, key, action):
    prior = previous(root, key)
    target = prior.get("target")
    groups = prior.get("selection")
    valid = (
        target in ("compat", "full")
        and groups == [target]
        or target == "changed"
        and (
            groups in (["quick"], ["full"])
            or isinstance(groups, list)
            and 0 < len(groups) <= len(FOCUSED)
            and all(isinstance(g, str) and g in FOCUSED for g in groups)
        )
    )
    if not valid or prior.get("state") not in ("failed", "passed"):
        raise ValueError("No completed, replayable offline selection for this run")

    def repeat(folder, record):
        record.update(selection=groups, replayOf=key)
        if prior.get("source") != record["source"]:
            print("Source differs. Repeating the original checks against this checkout.")
        action(folder, record)

    return execute(root, target, repeat)


def diagnose(root, key):
    record = previous(root, key)
    print("Recorded", record.get("target"), record.get("state"), record.get("selection"))
    if record.get("state") != "passed":
        print("Last step", record.get("step", "unknown"), record.get("error", ""))
    for name, stats in record.get("suites", {}).items():
        print(name, stats)
    for case in record.get("problems", []):
        print(case)
    print("Evidence", runs(root) / key)
    try:
        print("Same starting source", record.get("source") == source(root))
    except (ValueError, OSError, subprocess.CalledProcessError):
        print("Source comparison unavailable")
    if record.get("selection") and record.get("state") in ("failed", "passed"):
        print("Repeat on current code with make reproduce RUN=" + key)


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
    groups = record.get("selection", [record["target"]])
    if groups == ["changed"]:
        record["step"] = "selection"
        groups = selection([], changes(ROOT, os.getenv("BASE")))
    record["selection"] = groups
    print("Selected", *groups, flush=True)

    def run(step, *cmd):
        record["step"] = step
        save(folder, record)
        with (
            (folder / "run.log").open("a") as log,
            subprocess.Popen(
                cmd,
                cwd=ROOT,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
            ) as proc,
        ):
            for line in proc.stdout:
                print(line, end="", flush=True)
                log.write(line)
        if proc.returncode:
            raise subprocess.CalledProcessError(proc.returncode, cmd)

    run("style", "make", "check-style")
    run("javascript", "npm", "run", "check")
    if groups == ["full"]:
        run("full", sys.executable, "scripts/check_full.py", str(folder))
        return
    record["step"] = "prerequisites"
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
    run("selected", sys.executable, "-m", "pytest", "-q", "--junitxml", str(report), *tests)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        if sys.argv[1:] == ["reproduce"]:
            replay(ROOT, os.getenv("RUN", ""), verify)
        elif sys.argv[1:] == ["diagnose"]:
            diagnose(ROOT, os.getenv("RUN", ""))
        elif sys.argv[1:] in (["full"], ["changed"], ["compat"]):
            execute(ROOT, sys.argv[1], verify)
        else:
            raise ValueError("Expected full, changed, compat, reproduce or diagnose")
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc)) from None
