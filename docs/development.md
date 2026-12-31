# First development session

Use a disposable shell on macOS or Linux with Git, make, uv, Node 22+
with npm, and FFmpeg with libmp3lame. Python 3.13 matches CI. Start in
the repository root. Keep provider credentials and production environment
variables out of the shell. The default tests need no external accounts.

```sh
uv sync --locked --python 3.13 --extra hub --extra soulseek --group rehearsal
npm ci --ignore-scripts
.venv/bin/pytest -q tests/integration/test_commands.py -k sqlite
make check
npm run check
```

The focused example exercises real catalog edits using disposable SQLite.
The rehearsal group installs browser bindings and the encrypted fixture
dependencies. The [full rehearsal](library-lab.md#automated-rehearsal)
also needs browser binaries and PostgreSQL tools. Add the analysis extra
only for the standalone scripts on supported platforms. Use the installed
`.venv/bin` commands so an implicit environment sync cannot prune extras.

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
