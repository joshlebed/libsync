# Working on libsync

1. Read [README](README.md) and run `git status -sb`. Preserve local work.
   This public repository contains both the current DJ app and older CLI
   tools. The app refreshes Spotify on the hub. The separate CLI can
   write Spotify playlists. Never run a provider command to test the app.
2. Follow [development setup](docs/development.md). Run `make status`, `make setup`
   on first use, then `make doctor` and `make check`. No account, .env or music collection is needed.
   Use synthetic XML, generated tones, stub providers and disposable stores.
3. Find the owner and test in [architecture](docs/architecture.md).
   Trace imports with `make boundaries MODULE=staging`. Read
   [state transitions](docs/state-machines.md) before changing a writer and
   [compatibility](docs/compatibility.md) before changing persisted data.
   Use [contributor conventions](CONTRIBUTING.md) for commands and undo.
4. Follow [verification](docs/verification.md). Report what ran, skips,
   evidence, gaps and whether anything shipped. Check the [remaining
   acceptance work](docs/roadmap.md) before claiming production readiness.

Keep addresses, credentials, music, exports and run artifacts private.
Preserve reviewed edits, original files, historical snapshots and native
backups. Irreversible cleanup requires separate confirmation. Never point
a test at a working library, USB device or service.

Run `make check-full` before a release. Only `make deploy` ships a clean
branch to the private hub. It rebuilds the hub and optional cleanup worker,
checks authentication and verifies mounts. Keep one gateway and one cleanup
worker. Installed Mac helpers require [a separate release](docs/recovery.md#release-existing-mac-helpers).
