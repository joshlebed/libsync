# Release questions and remaining proof

Check the deployment inventory privately. A commit on the default branch
shows available code. It says nothing about which helpers are installed.

| Open question | Evidence required to close it |
| --- | --- |
| Can every installed helper read the next saved playlist? | Resolve the [operator compatibility issue](compatibility.md#intelligent-playlist-transition), verify mixed versions and record the installed readers before enabling new syntax. |
| Can a real purchase move between working Macs? | Review one arrival, verify a repeat preview with zero additions, check cues, loops, grid and playlist order on the recipient and audition offline. Use a deliberate handoff. |
| Can a set be trusted on players? | Use a spare USB and record a [hardware check](staging.md#preview-a-set-and-record-hardware-checks) on both a CDJ-2000NXS and CDJ-3000. Keep the working USB disconnected. |
| Is a production upgrade recoverable? | Verify current storage, an encrypted off-device checkpoint and a [rehearsed restore](recovery.md#capture-and-rehearse-a-full-restore). Keep dates, paths and service status in private operations notes. |

## Evidence already available

A generated Rekordbox 6.8.8 library has survived reopening after reviewed
filing and intelligent playlist creation. The lab compared exported results
and restored its seed. This was a bounded application test. Other versions,
production enablement, real two-device prep and physical player checks require
separate evidence. Direct writes remain opt-in.

See the [module review](architecture.md#review-module-boundaries) for the
refactoring order and the tests that protect each change.

Update this list when a question changes. Put stable design decisions in
[decisions](decisions/0001-evidence.md) and implementation history in Git.
