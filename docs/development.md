# First development session

Use a disposable shell on macOS or Linux with Python 3.9+, Git, make, uv, Node 22+
with npm, and FFmpeg with libmp3lame. Python 3.13 matches CI. Start in
the repository root. Keep provider credentials and production environment
variables out of the shell. The default tests need no external accounts.

```sh
make status
make setup
make doctor
.venv/bin/pytest -q tests/integration/test_commands.py -k sqlite
make check
npm run check
```

`make setup` installs Python 3.13 with the locked hub, Soulseek and rehearsal
dependencies, reinstalls Node packages and installs Chromium and WebKit.
On Linux, provision browser system packages if missing using
`.venv/bin/playwright install-deps chromium webkit` in a development
environment where system installs are allowed. Setup preserves other Python extras. For a minimal offline setup use
`uv sync --locked --python 3.13 --extra hub --extra soulseek --group rehearsal`
and `npm ci --ignore-scripts` instead. The portable doctor checks the full
environment, including external OpenSSL, FFmpeg and PostgreSQL 17 tools.
Set `LIBSYNC_PG_BIN` if `pg_config --bindir` points elsewhere. Missing
PostgreSQL or browser binaries still allow the focused SQLite check.

The focused example exercises real catalog edits using disposable SQLite.
The rehearsal group installs browser bindings and the encrypted fixture
dependencies. The [full rehearsal](library-lab.md#automated-rehearsal)
also needs browser binaries and PostgreSQL tools. Add the analysis extra
only for the standalone scripts on supported platforms. Use the installed
`.venv/bin` commands so an implicit environment sync cannot prune extras.

## Optional local lab

Run `make help` for the command list. Without a lab, `make verify-full`
runs the portable rehearsal and `make verify-native` stops before attempting
any interaction. `make status` reports the portable result separately.

To add a trusted, disposable lab, register its reviewed executable with
`git config --local libsync.lab "$ABSOLUTE_ADAPTER_PATH"` in this checkout.
The adapter receives one target name from the checkout root. It provides
setup, doctor, verify-changed, verify-compat, verify-full, verify-native,
sandbox, diagnose and reproduce.
Register only a driver that checks its target and refuses working libraries.
Linked worktrees share this Git setting. Use `make setup PORTABLE=1` and
pass `PORTABLE=1` on subsequent commands to bypass the adapter there.
Native checks stay unavailable in portable mode.
Remove registration with `git config --local --unset libsync.lab`.
`make check-full` and `make deploy` always use the current shell's tools.
If the adapter supplies private caches, use its environment wrapper for
those commands. Running setup does not change your shell.

## Trace one change

For a playlist edit, find the command in `src/libsync/commands.js`. Follow
the handler in `playlists.js` to the preview and confirm calls in
`playlists.py`. Check the undo boundary in `commands.py` and the tree in
`exchange.py`. Reproduce in `test_commands.py`, then check the interaction
in `test_catalog.py`. See [other paths](architecture.md).

Use `make lab` for a [two-client sync walkthrough](library-lab.md).
Both local URLs and all generated audio are temporary. Stop with Ctrl+C.
For the hosted workflow use a disposable desktop fixture such as
`tests/integration/test_desktop.py`. A working login helper and a real
Rekordbox library are unnecessary.

## Troubleshooting

- Import error or a missing integration suite? Check `uv pip check`,
  rerun the locked install and read the skip reasons in pytest output.
- Browser launch fails? Check the cache path in the shell that ran
  Playwright install. Use the same absolute path when testing.
- Database tests skip? Check `LIBSYNC_PG_BIN` for PostgreSQL 17 tools.
  Tests create their own clusters. Never supply a live DSN.
- A failure depends on a particular user action? Record a minimal fixture,
  the starting revision, steps and the expected change. Redact filenames,
  credentials, private URLs and screenshots before sharing a report.

## Try both sides of a sync

Use `make sandbox PORTABLE=1` after setup for a temporary two-client demo.
Open both printed loopback URLs, compare the conflicting label on Drift,
review the other changes and cancel. Reopen the preview to verify nothing
was applied. Then make a choice, apply and check the second window.
Ctrl+C stops the demo and discards its generated files.

With a registered lab, `make sandbox` may keep generated state between
sessions. Use `make sandbox FRESH=1` to isolate a manual experiment.
Use generated media only. A sandbox never needs your real collection or
service credentials. See [diagnostics and replay](verification.md#diagnose-and-repeat-a-failure)
for repeatable automated checks.
