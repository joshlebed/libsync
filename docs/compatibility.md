# Compatibility across releases

A change to any serialized value can break an older reader even when the
schema version, endpoint and JSON shape stay the same.

| Boundary | Contract | What to check before enabling a writer |
| --- | --- | --- |
| Hub tables | Immutable migration checksums, additive ledger and ordered revisions | Upgrade a restored copy twice, compare historical data and exercise rollback with a compatible build. |
| Portable archive | Versions 1 and 2 predate saved trees. Version 3 may carry a tree in each revision. | Read every revision, including edits later undone. Portable recovery omits private operational state. |
| Helper and hub | Catalog, sync, undo and prep share record formats across releases. | Test both directions of a mixed upgrade. Deploy compatible readers to every Mac before exposing new writes. |
| Native data | XML conveys membership. The optional direct connector targets a closed 6.8.8 library. | Test on generated data. Reopen in Rekordbox, compare a fresh export with controls and verify recovery. |

## Intelligent playlist transition

The helper at `37c30ad` reads version 3 but rejects `gt`, `lt`, `neq`,
`starts` and `ends`. The newer editor can store these operators even with
direct native writes disabled. The client validates the entire recovery
archive during sync. Saving a rule and later undoing it still leaves that
rule in history.

Keep new syntax unavailable until all readers are compatible. Test an old
helper against new history, a new helper against old history and a current
full restore. Once new syntax is present, retain a reader that understands
it during rollback. Never remove historical revisions to force a downgrade.
Follow [release and recovery](recovery.md#release-existing-mac-helpers) for
the deployment procedure.

**Upgrade order matters.** Finish pending jobs before the transition.
The client saves a pending job before validating the archive. If validation
fails, the installer also refuses to swap the helper while that job is
pending. Isolate and preserve the affected workspace, including its job,
and rehearse recovery with a compatible reader on a private copy. Never
clear the pending flag by hand or replay the operation as a new sync.

## Rehearse a mixed release

Run `make verify-compat` with the [full tools](development.md). It checks
historical archive fixtures, the operator vocabulary accepted by the older
reader, helper installation, undo, browser editing and PostgreSQL recovery.
The frozen vocabulary models one specific incompatibility. For a new format,
exercise actual old binaries on synthetic archives as well.

1. Before letting any older helper sync, check **every** archived revision
   with a compatible reader. If extended conditions are already present,
   keep older helpers offline and upgrade them before resuming. Otherwise
   finish pending sync and review jobs. Record exact installed versions and
   rehearse restore before deploying. For a first tree upgrade follow the
   [version 3 procedure](recovery.md#release-existing-mac-helpers) too.
2. Ship the hub with `LIBSYNC_EXTENDED_RULES` unset. The hub refuses new
   extended conditions, including imports. Reading history stays enabled.
3. Upgrade and verify every helper, including infrequently used machines.
   Confirm each can read synthetic extended history. Only then set
   `LIBSYNC_EXTENDED_RULES=1` in the private hub environment and redeploy.
   Reload the editor and test a reviewed rule.
4. Turning the switch off restricts future edits. After the first extended
   write, use an extended-capable reader for recovery and rollback.
