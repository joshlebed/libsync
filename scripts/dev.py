"""Portable developer commands. Only an explicitly registered lab may drive a desktop."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from verification import postgres_bin, source
from verify import ROOT, complete, runs

PYTHON = ".venv/bin/python"
LAB_TARGETS = {
    "doctor",
    "setup",
    "verify-native",
    "verify-full",
    "verify-compat",
    "verify-changed",
    "sandbox",
    "diagnose",
    "reproduce",
}


def lab(root):
    if os.getenv("PORTABLE") == "1":
        return None
    value = subprocess.run(
        ["git", "-C", root, "config", "--local", "--get", "libsync.lab"],
        text=True,
        capture_output=True,
    )
    if value.returncode == 1:
        return None
    path = Path(value.stdout.strip())
    if (
        value.returncode
        or not path.is_absolute()
        or not path.is_file()
        or not os.access(path, os.X_OK)
    ):
        raise ValueError(
            "Repair the local libsync.lab executable or unset it with git config --local --unset libsync.lab."
        )
    return path


def setup():
    env = dict(os.environ)
    env.pop("UV_PROJECT_ENVIRONMENT", None)
    for command in (
        [
            "uv",
            "sync",
            "--locked",
            "--inexact",
            "--python",
            "3.13",
            "--extra",
            "hub",
            "--extra",
            "soulseek",
            "--group",
            "rehearsal",
        ],
        ["npm", "ci", "--ignore-scripts", "--no-fund", "--no-audit"],
        [".venv/bin/playwright", "install", "chromium", "webkit", "--only-shell"],
    ):
        subprocess.run(command, check=True, env=env)
    print("Run make doctor to check external dependencies.")


def doctor():
    def ok(*command):
        try:
            return subprocess.run(command, capture_output=True, timeout=30).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    checks = {
        "Git, make, uv and npm": all(shutil.which(c) for c in ("git", "make", "uv", "npm")),
        "Node 22+": ok(
            "node", "-e", "process.exit(+process.versions.node.split('.')[0] < 22 ? 1 : 0)"
        ),
        "Ruff and mypy": all(ok(".venv/bin/" + name, "--version") for name in ("ruff", "mypy")),
        "Node packages": ok("npm", "ls", "--depth=0"),
        "Python 3.13 and dependencies": ok(
            PYTHON,
            "-c",
            "import sys,pytest,libsync,psycopg,aioslsk,PIL,mutagen,textual,pyrekordbox,sqlcipher3.dbapi2; assert sys.version_info[:2] == (3,13)",
        ),
        "OpenSSL": ok("openssl", "version"),
        "FFmpeg with MP3": ok(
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
        ),
    }
    pg_label = "PostgreSQL 17 tools (LIBSYNC_PG_BIN)"
    try:
        pg = Path(postgres_bin())
        checks[pg_label] = all(
            b" 17." in subprocess.check_output([pg / name, "--version"], timeout=5)
            for name in ("postgres", "initdb", "pg_ctl", "pg_dump", "pg_restore")
        )
    except (ValueError, OSError, subprocess.SubprocessError):
        checks[pg_label] = False
    for engine in ("chromium", "webkit"):
        checks[engine] = ok(
            PYTHON,
            "-c",
            f"from playwright.sync_api import sync_playwright\nwith sync_playwright() as p: p.{engine}.launch().close()",
        )
    if os.getenv("LIBSYNC_BROWSER_CHANNEL"):
        checks["selected Chromium channel"] = ok(
            PYTHON,
            "-c",
            "import os\nfrom playwright.sync_api import sync_playwright\n"
            "with sync_playwright() as p: p.chromium.launch(channel=os.environ['LIBSYNC_BROWSER_CHANNEL']).close()",
        )
    for name, ready in checks.items():
        print("ok  " if ready else "FAIL", name)
    if not all(checks.values()):
        raise ValueError("Run make setup and check the external tools in docs/development.md.")
    print("Portable checks ready. Native verification requires an explicitly registered lab.")


def status(root):
    current = source(root)
    print("Checkout", current["commit"][:12], "dirty" if current["dirty"] else "clean")
    print("Local lab", "configured" if lab(root) else "not configured")
    release = "no full result"
    for i, path in enumerate(sorted(runs(root).glob("*/summary.json"), reverse=True)):
        try:
            report = json.loads(path.read_text())
            if (
                not isinstance(report, dict)
                or report.get("target") not in ("changed", "full", "compat")
                or report.get("state") not in ("passed", "failed", "running")
                or report["state"] == "passed"
                and not complete(report)
            ):
                raise ValueError
        except (OSError, ValueError):
            print("Unreadable report", path)
            release = "unknown"
            break
        same = current == report.get("source") == report.get("end")
        if i == 0:
            print(
                "Latest",
                path.parent.name,
                report["target"],
                report["state"],
                "matching" if same else "unconfirmed or stale",
            )
        if report["target"] == "full" or report.get("selection") == ["full"]:
            release = report["state"] if same else "unconfirmed or stale"
            if current["dirty"]:
                release += " (local edits)"
            print("Full evidence", path)
            break
    print("Portable rehearsal", release)
    print(
        "Deploy reruns the full gate. Installed helpers, native workflows, backups and hardware require separate checks."
    )


def main(target):
    if target == "status":
        return status(ROOT)
    if target not in LAB_TARGETS:
        raise ValueError("Unknown development command")
    adapter = lab(ROOT)
    if target in ("diagnose", "reproduce"):
        key = os.getenv("RUN", "")
        if re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{10}", key):
            if not adapter:
                raise ValueError("Run belongs to a registered lab.")
        elif not re.fullmatch(r"[0-9]{19}-[0-9a-f]{8}", key):
            raise ValueError("Supply RUN=<printed run ID>, never a path.")
        elif target == "diagnose":
            return subprocess.call([PYTHON, "scripts/verify.py", target])
    if adapter:
        print("Using the configured local lab", flush=True)
        if target == "sandbox":
            os.execv(adapter, [str(adapter), target])
        return subprocess.call([adapter, target], cwd=ROOT)
    if target == "sandbox":
        os.execv(PYTHON, [PYTHON, "-m", "libsync.lab"])
    if target == "verify-native":
        raise ValueError("No disposable native lab configured. See docs/development.md.")
    if target == "setup":
        return setup()
    if target == "doctor":
        return doctor()
    return subprocess.call([PYTHON, "scripts/verify.py", target.removeprefix("verify-")])


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1]))
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
