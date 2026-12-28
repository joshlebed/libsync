# Library State

Use **Library State** in the hosted sidebar for the whole catalog. **State ↗**
in the toolbar opens the focused track. Both open a separate tab so an edit
in progress stays in its original tab. The report covers the original import,
new Staging admissions, review candidates and dismissed records.

## Capture evidence

1. Start the helper online and open **Library State** from the
   [Sync desk](http://127.0.0.1:8789/). Either Mac can scan. The active
   preparation role is independent.
2. To include Rekordbox, export the collection XML on this Mac with
   beatgrid information enabled. Choose it in the local page. Keep the
   generated import package separate. The helper rejects an import package.
3. Choose **Scan files** or **Scan files and XML**. Reading the music folder
   can take a minute. Leave it unchanged until the scan finishes. Rekordbox
   can stay open. If a sync was interrupted, resume it first.
4. Repeat on each Mac. **Refresh** reads stored evidence. It never contacts
   another Mac. Only Macs with a successful scan have a card. A new file
   scan retains the previous XML evidence and its own inspection time.
   Run a new scan after changes, including after sync.

Use **Macs differ** to compare the devices, or **Metadata differences** to
compare populated values across the catalog, MP3s and XML. Select a track
to see the evidence. **File mismatches** includes missing paths and changed
bytes. Expand a device's preview for proposed operations, including new
local files. Use the regular Sync desk for a fresh plan before applying.
A label such as “delete” describes a missing copy that needs a decision.
The preview cannot authorize or perform that deletion.

## Read the evidence

| Observation | Meaning | Limits |
| --- | --- | --- |
| Hub revision | Current approved catalog when the page loaded | Separate from review drafts and preparation history |
| Mac checkpoint | Last recorded common catalog on that Mac at scan time | Can match the hub even after a file edit |
| File scan | Whole-file SHA-256 at each catalog path, selected ID3 fields and an embedded image digest | A tag change also changes the file hash. A different cover encoding can change its digest. No artwork is sent. |
| XML inspection | Per-device location match, exported fields, native ID, playlist positions, counts and fingerprint of all marks and tempo segments | The timestamp records inspection on the hub. An older XML can still be chosen. A missing export means unknown. |
| Verification | Last published preparation receipt for that device and catalog track | Scanning cannot publish, clear, or renew a receipt. A signed track can have a newer discrepancy. |
| Sync preview | File and catalog changes proposed when the scan ran | The preview excludes native imports and can go stale even without a revision change. |

The seed index plus approved filing gives the expected playlist positions.
Numbers are one-based. Another addition can shift several positions. The
report cannot infer deletion, playlist renames, My Tag assignments or
intelligent playlist rules. Match native IDs only within one device.
Audio hashes and Spotify links can be shared by different track IDs.

Metadata comparisons normalize Unicode and spacing, compare a valid release
date by year and compare the numeric part of a track number before any
album total. For example, 01/12 and 1 agree. The table keeps the source
values. Comparisons ignore placeholder zero years, track numbers and ratings. Empty
or unsupported fields show a dash. They cannot prove a removal. The
artwork comparison uses the embedded front cover when available, otherwise
the first embedded picture. It compares observed files on the Macs.
**Never verified** counts records without a published prep receipt.
The original import has no such receipts. This says nothing about whether
a DJ already prepared those tracks in Rekordbox.

For example, an MP3 and the catalog may say 2001 while the XML says 1999.
A matching file and an existing prep receipt can coexist with that
difference. Preserve both values and inspect the sources before using
Reload Tag, which can overwrite edits. A missing tempo map deserves a fresh
export with beatgrid information enabled before handoff.

## Implementation contract

- The client uses the sync lock and the ordinary inventory and merge
  planner. It reads metadata on the same open file as the hash and checks
  folder stability. It neither creates a usable apply token nor replaces
  the Sync desk's pending preview. Unsafe scans fail before publication.
- The authenticated client submits a versioned summary to the hub. The
  hosted browser has read access only to this endpoint. Absolute media
  locations, raw XML, binary artwork, audio and native database files stay
  off this channel. The report does contain private filenames, text tags
  and playlist names. Keep the store private.
- Each successful submission atomically replaces one per-device cache
  under the hub's data/observations directory. File and XML evidence each
  retain their own revision and UUID-to-name binding. The hub rejects a
  submission if its catalog revision changed. A filename reused by another
  UUID cannot inherit the previous observation.
- This cache can be rebuilt by scanning. It has no effect on sync baselines,
  admission receipts, preparation, cleanup or recovery authorization.
  The portable catalog omits it. Keep the native backups and use the
  [recovery guide](recovery.md) for a full restore.
- The report is a read model. An observation is a claim about one source
  at one instant. A discrepancy needs review. Resolving a conflict requires
  a common baseline, explicit intent and verification of the target. The
  current report supplies no such write operation.

See [assisted import](staging.md#assisted-import) for the separate workflow
that publishes verified prep and coordinates handoff.
