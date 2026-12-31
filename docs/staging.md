# Staging and Rekordbox prep

Open **Staging** in the [private library](catalog.md) or go to `/#staging`.
Nothing needs to run on your laptop for the server to collect completed
downloads. New arrivals are private drafts. A draft is not yet a catalog
track or a native playlist member. The Staging count includes tracks still
preparing, drafts and errors. A dot on the mobile button means the inbox
has items. The indicator refreshes when you return to the tab and once
a minute while the library is visible.

## Auto-fill a batch

Open one arrival or check up to 100 drafts, then choose **Auto-fill**.
Use **Select visible** after filtering to work on an entire purchase.
Check each proposed change. Uncheck anything you disagree with, use
**Skip track** to leave one out, or cancel the preview to edit by hand.

- The first pass uses your file tags, other tracks in this upload, the
  local catalog and the shared Spotify cache. It cleans common tag and
  filename problems, keeps version information and checks for duplicate
  names. A missing front cover can come from a single matching album
  and artist in the same upload.
- [Sync Spotify](catalog.md#check-spotify-playlists) when the cache needs
  refreshing. A single exact artist and title match can be suggested.
  Check the mix, especially when the cache lacks duration or ISRC. An
  ambiguous match, conflicting duration or identifier, or an existing
  library candidate needs your judgment. You can also link manually
  before running Auto-fill. Clearing the link or choosing **Not on
  Spotify** suppresses automatic linking.
- Selected, current Spotify playlists map to local playlist paths.
  The genre, tags, energy and emotion folders can add Libsync tags.
  Libsync checks the label vocabulary in those playlists for aliases.
  Ambiguous combinations start unchecked. Other destinations such as
  setlists and monthly playlists are opt-in. One unambiguous star
  playlist can fill a missing rating. Deselecting the Spotify match
  disables its dependent suggestions.
- **Copy tags to empty Rekordbox comments** previews a slash-separated
  comment for XML export. It leaves existing comments alone. These are
  Libsync labels and comments. Native My Tag assignments stay manual.
- **Find metadata & covers** requests MusicBrainz results for each
  eligible draft using its local artist and title. A single matching
  release can fill missing release fields and supply a front image via
  the Cover Art Archive. Check the edition and artwork before use.
  **Stop lookup** keeps completed suggestions. A failed lookup leaves
  the local pass available. Spotify audio, artwork and descriptive
  metadata are never copied into ID3.

**Apply to drafts** saves the checked changes together. You can still
edit every value. Unchecked choices on updated drafts stay unchecked
on a later pass. **Undo auto-fill** restores that batch while the drafts
and catalog are unchanged. Previews and undo records are short-lived
and disappear on restart. If another device edits a selected draft,
refresh and review again. Only **Approve batch** publishes changes.

## Review an arrival

1. Add your own audio, a folder of audio files, or an album ZIP. The server
   also checks successful, complete transfers in the configured inbox.
   It ignores incomplete downloads and untracked files. A repeated file
   with identical bytes returns the same receipt. Keep reviewing during an
   upload. Cancel stops the remaining queue. Retry failed files without
   resending successful ones. **Set aside** is reversible. If an invalid
   edit prevents saving, fix it or explicitly discard the unsaved edits
   to set aside the last saved version.
2. Listen to the working MP3. Check the mix, version, artist, title,
   release, year and filename. Choose a unique flat MP3 name. Source tags
   appear under the proposed values. Keep separate edits and remixes distinct.
3. Check the Spotify suggestion against the version you have. If you
   started in **To find**, the hub can show that track first for 30 days
   when it has an unambiguous transfer ID and the track is still in the
   selected Spotify cache. The worker gets the search text. The hub keeps
   the Spotify URI private. Starting a different search or choosing a
   recent search drops the suggestion. **Link**
   associates a URI. Add each suggested playlist individually. You can
   also paste a track URL, mark a local release **Not on Spotify** or defer
   a match. [Sync Spotify](catalog.md#check-spotify-playlists) refreshes the
   central cache. Linking never writes to Spotify.
4. Review the front cover, choose your own image, or explicitly search
   [MusicBrainz](https://musicbrainz.org/doc/MusicBrainz_API/Search/RecordingSearch).
   Search sends the current artist and title. **Fetch cover** requests one
   release from the [Cover Art Archive](https://musicbrainz.org/doc/Cover_Art_Archive/API).
   Check the edition. A release may have no cover. These operations only
   update a draft. Wait for **Saved** before leaving or switching devices.
   If both Macs edited a draft, choose which version to keep. Check that
   the cover is still the one you want before uploading a replacement.
5. Choose **Review this track** on the open arrival, or use the checkboxes
   and **Review batch**. Check the artist, title, playlists, art and any
   source removal requests. Edit a draft or remove it from the preview to
   defer it. **Approve batch** publishes one catalog revision. Stale
   approvals require a new review. Verify the entries in **import / new
   batch** under Library.

Shift-click a checkbox to select a range. With several tracks selected,
use the open track to copy shared release fields, tags or playlist
destinations to the other drafts. By default, existing field values stay
intact. Use Option/Alt and the up or down arrow to move between tracks.
On a phone, use the arrows beside **Refresh** to step through the filtered
list. Command/Ctrl-S saves drafts and Command/Ctrl-Enter opens review. Only
the approval button publishes changes.

A compliant 320 kbps stereo MP3 at 44.1 or 48 kHz keeps its audio packets.
Other supported audio is encoded to 320 kbps stereo at 44.1 kHz. This
cannot restore quality lost in earlier encoding. A pre-existing sibling
MP3 in the worker inbox can be reused if its encoded audio matches a fresh
conversion. Intake checks duration and decoding, and verifies the ID3
values, cover changes and encoded audio digest after tagging. Libsync tags
and ratings are catalog fields. Comments are also offered through XML.
No native My Tag assignment is inferred.

Use raw audio up to 1 GiB and three hours per file. ZIP uploads are limited
to 2 GiB compressed and expanded, 500 members and 100 tracks. A ZIP may
contain a cover named cover, front, folder or album beside the tracks.
Folder selection and folder drops include a single image with one of those
names beside the audio (JPEG, PNG or WebP up to 12 MB). Embedded artwork
takes priority. Folder paths stay in the browser. A failed ZIP may have staged earlier
entries. Retry the archive or the missing files. Identical bytes deduplicate.
Approval is limited to 100 tracks per batch.

## Assisted import

1. Run `dj` and choose [Rekordbox](http://127.0.0.1:8788/#rekordbox). Select
   **Prepare on this Mac** if no Mac owns prep. Back up your native
   library with its analysis before changing it.
2. Export a fresh collection XML in Rekordbox. Choose it on the local
   page. Select **Also scan files** to refresh [Library State](library-state.md)
   from this same inspection. The full XML stays private on this Mac. The next step appears
   under the active Mac. Check the reported
   additions, missing entries, changed fields and playlist changes.
3. Select approved tracks and **Preview import**. Review every local
   download and tag sync, including any other approved arrivals. If an
   unrelated change needs a decision, resolve it in **Sync**
   first. **Sync & prepare import** verifies the MP3s and saves a batch
   directory under the workspace's `rekordbox` directory. You can clear
   your selection or select just unverified tracks. **Sync only** means a
   local file or catalog update outside the selected Rekordbox batch.
4. **Show in Finder** and use one import route. Point Rekordbox's XML
   browser to `libsync.xml` for playlist hierarchy and handed-off marks.
   Alternatively import each numbered M3U8 as a temporary playlist and
   add its tracks to the destination shown in the manifest. Verify existing
   memberships. Extra native memberships are flagged for manual review.
   **Show in Finder** reopens the last valid batch after a restart. The
   helper checks the manifest and package files. After an interruption,
   finish pending sync in **Sync**. Use **Finish building package** if
   the same selection is still current and already synced. This step never
   imports into Rekordbox. If the package or context changed, inspect a
   fresh export and preview again. A batch with additions requires another XML
   inspection before the next preview. Never import the batch twice.
5. Export a new collection XML **from Rekordbox**. Inspect it and
   **Publish verified matches**. Review any conflicts independently.
   Libsync checks the local MP3 bytes, location, unique native ID, title,
   artist and requested playlist memberships, including relative order
   among the managed tracks. It saves a local XML checkpoint and shares
   the verified tracks' observations, marks and grid segments with the hub.
   An import package does not count as a native receipt.

Rekordbox itself handles the native import, analysis, cueing and USB
export. Assisted import uses files only. On a Mac with a
[connected database](catalog.md#connect-the-rekordbox-database), follow it
with [direct filing](catalog.md#file-directly-in-rekordbox) for playlists,
artist and title. A new review against a
fresh export skips existing memberships. If a step is interrupted, export
and inspect the collection again before retrying.

## Filing and handoff

Follow **File in Staging** on a verified track in the Mac helper to open
that arrival directly. You can also use **Staging → Rekordbox prep**
on the hub to review the last native
receipt, add destinations, accept extra native memberships individually,
or remove staging membership when you finish. Select multiple tracks to
file them together. Pending filing changes stay in this browser tab
through refreshes when session storage is available. Review the updated
destinations after a change on the other Mac. Approve or discard these
edits before switching devices. The preview warns when a track would be
left in no playlist. Approval changes catalog membership and
labels without removing audio. Use [History](catalog.md#undo-and-redo)
in the catalog to review undo or redo of an approved filing. Admission
of the audio itself remains separate. Repeat the
assisted import and manually reconcile any native removals. The original
playlist index is immutable. [Playlist edits](catalog.md#edit-playlists)
save the reviewed order and folder structure in the catalog. Approved
filing changes appear on top of that order. Both follow the portable backup.
When managed tracks are out of order, reorder them in Rekordbox and check
a fresh export. M3U8 imports carry paths only. For a new track with cues
or a grid from another Mac, import the prepared XML and verify the marks
before accepting the handoff.

Keep one Mac active. Before **Offer handoff**, bring USB edits back to
Rekordbox, make a full native backup and verify all previously published
tracks from one fresh export. The recipient backs up their own library,
checks local edits, syncs and inspects an export before accepting. A new
track can carry observed cues and tempo in its XML. Verify again on the
receiving Mac. Existing tracks with different cues or grids require
manual reconciliation. Confirm native-only data before accepting.
Only the sender can cancel a pending handoff. No timeout transfers control.
This coordination covers admitted tracks. A full library transfer, My Tag,
analysis locks and waveforms still require Rekordbox's native tools.

After filing and verifying the current revision, review readiness per
track on the active Mac. Check metadata, versions, beat alignment, cues,
loops, offline playback and player compatibility. Each sign-off follows
the track on that Mac. Adding other music leaves it intact. Changes to
the track, its metadata, filing, native identity, cues or grid require
renewed verification. Inspecting a conflicting export immediately hides
readiness in the local helper. The hub continues to show the last
published evidence until you publish again. Handoff and cleanup require
a current catalog revision and a matching export.
Review D–H hot cues for players that expose only A–C. A signed-off
track still needs a real USB export and a test on each target player.

## Preview a set and record hardware checks

Use **Rekordbox prep → Inspect a fresh collection export** with beatgrid
information enabled. Select a playlist and **Preview USB playlist**.
This checks the local catalog files and shows native order, including
repeated entries. The staging playlist is excluded. Tracks outside
managed paths, missing grids, missing or changed files and tracks without
current sign-off deserve inspection. The original import has no Staging
sign-off history. A warning there can mean missing evidence. Check
native-only details and USB-only changes directly in Rekordbox.

1. On the active Mac, file the arrival, publish a matching export and
   sign off. In **Offline and USB checks**, record actual offline playback
   after reconnecting. The helper checks the local file and recovery copy.
2. Use Rekordbox Export mode on spare media. Check the Device Library and
   eject safely. Record the USB and set name on each tested track. A new
   export starts a new pair of player checks. The hub stores the revision
   and date with each result.
3. Play that USB on the CDJ-2000NXS and CDJ-3000. Check search and order,
   waveform, artwork, seek, quantize, loops, memory cues and hot cues.
   Record each successful check and the firmware on that player. A check
   is a human confirmation. Libsync has no connection to either player.
4. Edit a test cue on the spare USB. Use Update Collection in Rekordbox.
   Inspect and publish the new XML. The helper offers **Confirm USB cue
   return** when cues changed on the same native track with the same
   metadata, playlists and grid after both tests. Confirm the change
   actually came from that USB. Sign off and test the updated set again.

The sender rechecks local bytes before offering handoff. The receiving
Mac independently signs off and records its own tests. Neither a handoff
nor a playlist preview certifies an export.

## Lossless cleanup and recovery

The separate cleanup worker runs with the server download overlay. It can
write only intake and completed downloads within the store. The library
gateway sees completed downloads read-only. A WAV or FLAC marked for
cleanup is retained until you confirm **Review permanent removal** on the
active Mac after verifying a fresh export. The Mac checks the working MP3
and local recovery blob. The worker rechecks the approval, receipt, catalog
revision, hub MP3 and original bytes. A changed file or stale request blocks
cleanup. Refresh for the outcome. Never infer cleanup from an import alone.

A worker restart cancels outstanding confirmations. A blocked attempt requires
a fresh review. A partial attempt means the inbox path was absent and the
original intake copy still matched. Inspect the paths before separately
confirming removal of that remaining copy. A reused path or an uncertain
outcome requires investigation. Never resubmit a stored request.

A server download has two eligible copies, the inbox file and private
intake copy. For browser uploads only the intake copy can be removed. The
browser cannot delete your own local files or a ZIP. A removed lossless
master cannot be reconstructed by undoing a revision.

Preserve the hub database, including intake receipts, prep history and
cleanup jobs, alongside the entire private data and worker directories.
Portable catalog archives recover approved tracks, their metadata and
playlists. They exclude pending intake, device coordination and working
originals. Keep native backups and XML checkpoints separately. Do not
point a restored hub at a live worker inbox during recovery tests.

A successful batch publishes one revision and all its receipts together.
After a lost reply the panel checks the original batch ID, revision and
selection. If it cannot confirm the exact result, refresh before reviewing
again. A recovery warning means the hub cannot prove the approval from the
catalog and stored receipt together. Keep the original. See the
[recovery procedure](recovery.md).

## Test without a real library

Install FFmpeg with libmp3lame. Run `make check`. The staging, exchange
and native integration tests use generated tones, private temporary
directories, and simulated XML. Set the browser and PostgreSQL variables
from the disposable library workflow to run both browser journeys. These
tests never launch Rekordbox, modify a real profile or certify a USB.
