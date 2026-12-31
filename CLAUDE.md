# Working on libsync

Read README.md for the product and docs/library-lab.md for disposable tests.
Start with `make check`. Run `make check-full` before a release. Only
`make deploy` ships a clean branch to the private hub. It rebuilds the hub
and optional cleanup worker, checks authentication and verifies mounts.
Update installed laptop helpers separately as described in docs/recovery.md.

Keep provider credentials, deployment addresses, music and exports outside
this public repository. Use generated audio, disposable stores, stub providers
and synthetic XML in tests. Preserve reviewed edits, source files and
historical snapshots. Keep native backups and the additional confirmation
for lossless cleanup. The hub has one gateway and one cleanup worker.

See the [architecture](docs/architecture.md), [state transitions](docs/state-machines.md) and [remaining release checks](docs/roadmap.md).
