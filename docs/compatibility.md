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
