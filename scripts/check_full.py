"""Require the complete rehearsal, including the optional integrations."""

import os
import shutil
import subprocess
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path
from xml.etree import ElementTree

from playwright.sync_api import sync_playwright


def check(command, **kw):
    subprocess.run(command, check=True, **kw)


def suite(tmp, name, *tests, **env):
    report = tmp / (name + ".xml")
    check(
        [sys.executable, "-m", "pytest", "-q", "--junitxml", report, *tests],
        env={**os.environ, **env},
    )
    cases = ElementTree.parse(report).findall(".//testcase")
    if not cases or any(c.find("skipped") is not None for c in cases):
        raise SystemExit(f"{name} rehearsal incomplete")
    if name == "full":
        for required in (
            "test_pg_browser_roundtrip",
            "test_full_restore_preserves_raw_store_and_portable_v2_keeps_only_catalog",
            "test_browser_upload_and_approval",
            "test_assisted_browser_roundtrip",
        ):
            if not any(c.get("name") == required for c in cases):
                raise SystemExit("Missing rehearsal: " + required)
    print(f"{name}: {len(cases)} passed", flush=True)


def main():
    for k in list(os.environ):
        if k.startswith(("PG", "SPOTIPY_", "SOULSEEK_", "PYTEST_", "LIBSYNC_")) and k not in {
            "LIBSYNC_BROWSER_CHANNEL",
            "LIBSYNC_PG_BIN",
        }:
            os.environ.pop(k)
    pg = os.environ.get("LIBSYNC_PG_BIN")
    if not pg:
        if not shutil.which("pg_config"):
            raise SystemExit("Set LIBSYNC_PG_BIN to the directory containing initdb and pg_ctl.")
        pg = subprocess.check_output(["pg_config", "--bindir"], text=True).strip()
    os.environ.update(LIBSYNC_PG_BIN=str(Path(pg).resolve()), LIBSYNC_BROWSER_TEST="1")
    print(
        sys.version,
        {
            k: version(k)
            for k in ("playwright", "psycopg", "mutagen", "pillow", "aioslsk", "textual")
        },
        flush=True,
    )
    for tool in ("postgres", "pg_ctl", "initdb", "pg_dump", "pg_restore"):
        check([Path(pg) / tool, "--version"])
    check(["openssl", "version"])
    check(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "anullsrc",
            "-t",
            "0.1",
            "-c:a",
            "libmp3lame",
            "-f",
            "mp3",
            "-",
        ],
        stdout=subprocess.DEVNULL,
    )
    with sync_playwright() as pw:
        for engine, opts in (
            (pw.chromium, {"channel": os.getenv("LIBSYNC_BROWSER_CHANNEL")}),
            (pw.webkit, {}),
        ):
            with engine.launch(**opts) as browser:
                print(engine.name, browser.version, flush=True)
    with tempfile.TemporaryDirectory(prefix="libsync-check-") as scratch:
        root = Path(scratch)
        os.environ["LIBSYNC_DATA_DIR"] = str(root / "data")
        suite(root, "full", "tests")
        suite(
            root,
            "webkit",
            "tests/integration/test_catalog.py::test_command_palette_and_saved_history",
            "tests/integration/test_catalog.py::test_playlist_interactions",
            "tests/integration/test_desktop.py::test_workspace_roundtrip",
            "tests/integration/test_rule_refresh.py::test_refresh_in_desktop",
            "tests/integration/test_native_filing.py::test_review_in_desktop",
            "tests/integration/test_observation.py::test_browser_scan_and_hosted_state",
            "tests/integration/test_observation.py::test_saved_review_browser",
            "tests/integration/test_staging.py::test_browser_upload_and_approval",
            "tests/integration/test_staging.py::test_stale_approval_never_switches_to_the_next_arrival",
            "tests/integration/test_autofill.py::test_browser_automatic_review",
            LIBSYNC_WEBKIT="1",
        )


if __name__ == "__main__":
    main()
