# State transitions and failure recovery

A revision orders catalog edits. A generation orders prep actions. A file
digest identifies bytes. A playlist path identifies a destination. None
alone proves that two Macs have the same playable set.

| Transition | What authorizes the next step | On interruption or disagreement |
| --- | --- | --- |
| Intake → draft → approved arrival | Review the current draft version and batch preview. Admission binds the resulting track to a receipt. | Reopen Staging and check for a committed receipt before retrying. A draft is separate from a library track. |
| Edit → saved revision → undo or redo | The hub checks the current revision and allowed fields under its writer lock. A journal entry and its revision commit together. | Reload stale previews. Another kind of revision can end the chain. Undo appends history and cannot reverse a file operation or native write. |
| Local scan + last common state + current hub → decisions → pending sync → checkpoint | Check folder identity and resolve competing changes explicitly. Client verifies catalog history and required blobs. | Resume the approved job after a transport failure. Investigate a changed folder first. A missing track requires a restore or removal decision. |
| Observation → reviewed plan → approval → confirmation | Compare each source with its last confirmed field value. Verify the chosen targets on a fresh scan. | Stale evidence needs review. An observation cache can be rebuilt. Only verified decisions establish shared field baselines. |
| Approved tracks → import package → native import → verified prep | The active Mac imports missing files in Rekordbox, inspects a fresh export and publishes verified matches. | Reinspect before repeating an import. A package on disk proves packaging only. Check cues, grid and track identity. |
| Active Mac → offered → accepted | Use the current prep generation, verified export and receiving Mac's own evidence. | Pause conflicting prep. Resolve independent changes before accepting, or cancel the offer from its sender. |
| Supported rule → compared definitions → selected directions → readback | Compare the previous local link, hub rule and current native definition. Resolve competing edits explicitly. | Hub imports can finish before a local write fails. Check recovery markers before reopening. Refresh to see the remaining work. |
| [Lossless cleanup](staging.md#lossless-cleanup-and-recovery) → pending → checking → removed | After verifying a fresh export, the active Mac confirms permanent removal separately. The worker rechecks both the original and replacement. | Inspect blocked, partial or review outcomes. Never automatically retry a confirmation. Catalog undo cannot recover a removed original. |
| Prepared set → USB export → player checks | Inspect the set and record the export, player and firmware checks separately. | Repeat affected checks after changes. A desktop test cannot certify player behavior. |

## When to close Rekordbox

Leave it open for ordinary editing, assisted import and XML export. Catalog
editing and observation do not require a quit. Finish writes and close the
app before replacing files it is using. Direct filing and rule exchange
require the app and its agent closed. Keep them closed if the paired
installation is interrupted. Reopen after success and inspect a new export.
A result comparison cannot recover the native definition from XML.

Use the [Staging workflow](staging.md#assisted-import), [field evidence contract](library-state.md#implementation-contract),
[closed database recovery steps](catalog.md#connect-the-rekordbox-database)
and [restore guide](recovery.md) for the exact procedures.
