# What a passing check proves

| Question | Command from this checkout | Limits |
| --- | --- | --- |
| Which source was tested? | `make status` | Compares the last portable run and latest full rehearsal with this checkout. Lab results have a separate report. |
| Did the full development loop pass? | `make verify-full` | Includes additional simulations with a registered lab. Never drives Rekordbox. |
| Can a lab installation export? | `make verify-native` | Requires a registered disposable lab. Inspect the driver and the collection first. |
| Does the Python change pass locally? | `make check` | Ruff, selected strict mypy modules and pytest. Read every skip reason. |
| Does a browser command still work? | `npm run check` plus the matching integration test from [architecture](architecture.md) | Node tests and selected typing and formatting checks alone do not run a browser. |
| Can I reproduce a specific failure? | `.venv/bin/pytest -x -q --tb=short tests/integration/test_commands.py -k sqlite` | Replace the test and filter with the failing case. Preserve the input and seed. |
| Can I release the build? | `make check-full` after [rehearsal setup](library-lab.md#automated-rehearsal) | Local dependencies, generated data, disposable PostgreSQL restore and browser tests including a WebKit subset. Skips fail this check. |

For a single browser check after installing Chromium, explicitly opt in.
Without this flag pytest can skip the entire interaction.

```sh
LIBSYNC_BROWSER_TEST=1 .venv/bin/pytest -q tests/integration/test_catalog.py::test_playlist_interactions
```

Use the narrowest check that reproduces the defect, verify failure before
the fix where practical, then exercise neighboring workflows. Test a stale
preview and cancellation when changing approval. For a durable write, also
test interrupted recovery, a second device and a repeat with no changes.
Use [compatibility checks](compatibility.md) before changing a reader.

## Record the scope

Record the tested source version, local edits, exact command, counts,
skips and any retained private evidence. Repeat checks affected by later
edits. Separate the following claims in a handoff.

- Synthetic XML and an encrypted test database exercise adapters.
- A real application check also observes a fresh export after reopening
  the generated library and compares track IDs, ordered lists, cues and
  grids. Check recovery and the unchanged controls before declaring success.
- Working-device handoff and physical playback require [separate evidence](roadmap.md).

Keep local environment details and artifacts out of the repository.
Only use an explicitly configured disposable lab for live application
tests. An unavailable desktop need not prevent the offline suite.

## Changed files and run evidence

`make verify-changed` includes committed work since the merge base with
`origin/main`, plus staged, unstaged and untracked files. When already on
that base it includes the last commit. Use `make verify-changed BASE=<ref>`
to choose a base explicitly. Unknown changes select the full suite. A
documentation-only diff uses style, JavaScript and Python unit checks.
Focused integrations need the same tools as the full rehearsal.

Both this command and `make check-full` print a private report path under
Git's metadata directory. Each report records commit, content digest,
dirty flag, both lockfile digests and suite counts. A change between
the starting and ending snapshots invalidates the run. Ignored files,
external tools and edits undone between snapshots are outside this
comparison. Keep raw XML test reports private.

## Release gate

`make deploy` requires a clean branch and runs a fresh `make check-full`.
It checks the commit and clean state again before pushing the tested commit
and checks that same commit on the hub before rebuilding. Run
`make verify-compat` while developing changes to persisted data. Its cases
also run in the full rehearsal. A passing rehearsal cannot confirm installed
helper versions, live storage, a current checkpoint or hardware acceptance.
Follow the [release procedure](recovery.md) separately.
