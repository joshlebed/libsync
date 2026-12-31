# Contributing to libsync

Write the product name as `libsync`. Start with [development setup](docs/development.md)
and [verification](docs/verification.md). See the [architecture map](docs/architecture.md)
for the module and test that own your change. Use the [desktop guide](docs/desktop.md)
for the separate CLI and its provider setup.

Work on a branch, include a regression test and update the closest guide.
Keep generated fixtures small and deterministic. Open a pull request with
the behavior change, commands run and remaining verification gaps.
For optional pre-commit checks use `.venv/bin/pre-commit install`.

## Catalog commands

Add a catalog action in `src/libsync/commands.js`. Give it a stable ID, a
label, an availability check and one handler. Use `registry.run(id)` for
additional entry points. The menu and shortcuts use the same definition.
Keep text inputs, modal dialogs and widget navigation local. The typed
registry in `registry.js` uses tinykeys to match chords. To update it,
pin the new version with npm, run `npm run vendor`, and commit the locked
dependency and generated browser file together. The offline wheel includes
the library and license. `npm run check` checks the copy and runs UI tests.

For a reversible catalog edit, validate the request in its owning service
and register the allowed fields in `src/libsync/commands.py`. Use
`commands.record` to append the revision and journal row together. The
journal identifies reviewed writes by revision. It never trusts a client
device name. Undo checks the full expected catalog, validates the field
boundary and recomputes the preview inside the hub writer transaction.
Keep external effects and operations that also update other tables out
of this journal. Add multi-client and recovery tests before expanding it.

## Dependencies and packaging

Use `uv add --no-sync` for runtime packages or `uv add --group dev --no-sync`
for developer tools. Review the manifest and lockfile together, then repeat
the locked setup. For browser dependencies pin versions and commit both npm
files. Run `uv build` to create distribution artifacts. Test a wheel in a
fresh virtual environment outside the repository. Package publishing and
[service releases](docs/recovery.md) are separate maintainer operations.

Report bugs with reproducible steps and synthetic inputs. See the
[open release questions](docs/roadmap.md) before proposing work.
