# Private library hub

Run the hub on a trusted Docker host with a loopback port and SSH access.
Use a private directory on a mounted volume, mode 0700. Create a writable
`data` subdirectory and a mode 0600 `.env` in that directory's parent
(the private store). Set STORE to the absolute private store path, OWNER
to the numeric uid:gid, and DB_PASSWORD and LIBSYNC_HUB_TOKEN to separate
random 32-byte hex secrets. Keep the store outside the checkout. PostgreSQL
uses the libsync_pg Docker volume. The authenticated API and optional browser gateway bind
to host loopback. Run one instance per host.

Check out `main` on the host. Set HUB_HOST (SSH alias), HUB_REPO (absolute
checkout) and HUB_STORE (absolute private store) in ignored deploy.local.mk
on the development machine. Run `make deploy` from a clean `main` checkout.
The host and the deploying checkout must use the same branch. Follow the
[upgrade and recovery checklist](recovery.md) for existing installations. Keep the API closed to clients
until the [initial import](seed.md) has passed. On the Docker host run

```sh
docker compose -p libsync --env-file "$STORE/.env" -f deploy/compose.yaml run --rm \
  -v "$KIT:/kit:ro" -v "$AUDIO:/audio:ro" -e LIBSYNC_CONVERTED_SHA256 \
  hub python -B -m libsync.seed /kit /audio /data
```

## Hosted browser

For a private browser address, set HUB_WEB to the Docker host's full Tailscale
DNS name followed by `:8788` and HUB_OWNER to your exact Tailscale login in
deploy.local.mk. Run make deploy. The HTTPS address works on your own
tailnet devices. Open it directly to stream music, browse and edit. Refresh
to load a new release. The service worker caches only the application page.

Use a trusted single-user host. Tailscale Serve supplies identity to the
browser gateway on loopback port 8790. Local processes with access to that
port can impersonate the proxy. Never make it public, use Funnel, expose the
sync API on 8787, or publish PostgreSQL. The browser has no sync credentials.

## Check Spotify playlists

Open **Spotify** in the sidebar or use the site address with
`/#spotify`. A phone shows Spotify in the header. Both laptops share the
hub results. The local launcher can be closed.

1. Choose **Connect Spotify** and check the account after returning to the
   library. Connecting authorizes private playlist reads. It does not pull
   playlists. The app has no permission to change Spotify playlists.
2. In **Playlists**, use **Test** on one small owned playlist. Check its
   item count, skips and timestamps. Review the unlinked section. A name
   must match one imported playlist unambiguously. The original mapping
   ID identifies the remote playlist. Followed lists are out of scope.
3. Select playlists or whole folders and click **Sync Spotify**. The hub
   saves the selection and drops excluded results. A test reads the
   account index and just one selected playlist. A full sync checks the
   index and fetches missing, changed or expired lists. You can close
   the tab. **Reload results** only reads the shared cache. When you
   search playlists, folder checkboxes and **Select visible** or **Clear
   visible** affect the displayed matches. Both Test and Sync save the
   selection. Review the warning before removing cached results. If the
   other Mac changed the selection, reload and review your changes.

**To find** groups outstanding tracks by URI, retaining every playlist.
**Needs review** includes title similarities and uncertain mappings. Check
the mix and local files before buying. **Already owned** flags gaps in
imported playlist membership. Use / to search, arrow keys to move and
Enter to open a track on Spotify. This view neither imports audio nor
edits mappings, files, playlists or Rekordbox. Laptop sync never pulls
from Spotify. Offline playback still uses the local helper.

Use **Review incomplete playlists** to see which saved lists still need
attention, then **Show all playlists** to return. Closing Staging returns
you to your Spotify results, including your search and playlist filter.
Check coverage before relying on the list. Spotify can return fewer
playlists than the account total. Coverage counts the selected IDs the
hub could verify. Each playlist still needs every track position and
an unchanged version before it replaces the cached copy. Interrupted reads keep the
last complete snapshot until expiry. Missing access, local files, other
media and unavailable entries are reported separately. On rate or quota
errors, wait until the displayed time and resume manually. If the login
expires, reconnect with the same account. **Disconnect** stops the job
and deletes the connection and cached results for both laptops. It leaves
the original import alone. Revoke app access separately in your Spotify
account if desired.

### Configure the private hub

Register the exact redirect `https://<HUB_WEB>/spotify/callback` (including
the site port) in the Spotify developer dashboard. Allow the intended user
for the app. Set `LIBSYNC_SPOTIFY_CLIENT_ID` to the public client ID in
the store's private `.env` and run `make deploy`. The hub uses authorization
code with PKCE and requests only `playlist-read-private`. Keep desktop
secrets and token files off the hub. No public callback is needed.

The hub stores the owner connection, tokens, job status and selections
in private PostgreSQL table `spotify_control`. Restrict database access
and protect any physical dumps. The temporary `spotify_snapshots` table
keeps the latest complete item list per playlist for at most 24 hours
before expiry. Reads enforce expiry and local cleanup runs every five
minutes. The portable library backup omits both tables. After restoring
a portable backup, reconnect and explicitly refresh. Use a single gateway
per hub. A restart marks unfinished work interrupted.

The white Spotify icon in the hosted dialog comes from Spotify's
[brand assets](https://developer.spotify.com/business/documentation/design)
and attributes Spotify metadata. Spotify retains its trademark rights.

## Search Soulseek from the library

With the optional worker configured, open **Spotify → To find** and click a
track name. This sends the displayed artist and title to the Soulseek network.
The Spotify link still opens Spotify. Searches only return metadata. Select
**Download** explicitly for a file you have permission to use.

The first view shows MP3s at 315 kbps or higher. The default sort prefers
the shortest advertised queue, then a free slot, then higher upload speed.
Missing queue lengths follow known lengths. Locked results stay at the bottom.
Choose **Free slots, then speed** to prioritize slots regardless of queue length.
Peers report their slot availability and queue length separately at search
time. A peer can report both a free slot and thousands of queued files.

Edit the search to change what you send to peers. Edit the
filter to narrow the current results locally, using terms such as `mp3`,
`mbr:315` or `-remix`. Clear the filter to see other audio formats.

Use **Soulseek** in the sidebar or open `/#soulseek` for a manual search.
**Recent searches** and **Downloads** are shared across browsers. For a
remotely queued transfer, **Downloads** asks the peer for your position.
Browsers share the check, which repeats about once a minute while viewing
downloads. **Last #** marks a saved position awaiting confirmation or a
missed reply. The peer can start a transfer without providing a position.

Closing the window leaves the transfer running. Successful downloads appear
in [Staging](staging.md) for review. **Awaiting intake** means the hub
has yet to associate the transfer with an arrival. Once it does, use
**Staging ›** on that row to open the exact file, including when two
transfers produced the same bytes. Downloading by itself leaves your
catalog, Spotify and native library unchanged. Keep the dedicated account
signed out of desktop clients while the server is running.

### Enable the worker

From the server checkout, as the private store owner, run
`python3 deploy/setup-soulseek.py "$STORE"` once. Enter a dedicated account
at the prompts. This creates private configuration and a separate worker
directory under `$STORE/soulseek`. Run `make deploy` from the development
checkout. The deployment includes the optional Compose overlay when
`$STORE/soulseek/api-key` exists. The gateway reads the worker API key and mounts completed downloads
read-only. The separate cleanup process has no public listener. Its private
network reaches only the database. It can remove approved lossless sources
after confirmation from the active Mac. Keep the downloads directory and
private data store on persistent storage.

The worker publishes no ports, shares no folders and cannot mount the
library. It saves completed files in `$STORE/soulseek/app/downloads` and
temporary data under `app/incomplete`. Treat the entire worker folder as
private. It includes credentials, search history and transfer state.
The worker can contact peers that accept incoming connections. Two peers
that both block incoming connections may fail to transfer.

## Laptop

[Library State](library-state.md) compares explicit scans from each device
and previews sync operations without applying them. Use the hosted sidebar
or the State button on a focused track.

Keep the private client in `~/.local/share/libsync` with mode 0700. Copy
the branch's src/libsync package into src/ there. Install requests, mutagen
and pillow in a Python 3.13 venv named venv. Write the SSH alias to host and
the API secret to token with mode 0600. [Attach](attach.md) the workspace
as workspace in that directory with local port 18787. Close the setup tunnel.
Write the exact HTTPS origin (including port, no trailing slash) in
`web-origin` beside `token`. Confirm passwordless SSH to the configured host.

Install `deploy/libsync.command` as `~/Applications/libsync.command` with
mode 0700. Configure a user LaunchAgent named `org.libsync.companion`
with RunAtLoad and KeepAlive. Set ProgramArguments to the absolute path of
that executable and a second argument `--serve`. Use a throttle interval
of 15 seconds. Save the plist in `~/Library/LaunchAgents`. Launch the command
once to load the agent. A symlink named `dj` on your PATH is convenient.

Open [libsync](http://127.0.0.1:8788/) with `dj`. The login helper starts
one loopback listener, owns its SSH tunnel and reconnects after sleep.
Closing the terminal or browser leaves the helper running. The helper
serves a packaged interface even offline. The hosted page can still read
a saved snapshot and matching media with browser permission. Only the
installed app can submit local changes. Each origin keeps its own layout,
saved filters, tag sets and unsaved browser drafts. Finish any open review
in its original tab.

- **Library** shows the shared catalog. Open the shortcut guide with ?.
  Select with X or Shift+arrows, edit with E, save with Command+Enter.
  The original slash-separated Rekordbox comment tags appear as labels.
  Bulk tag edits default to adding unique values. Choose Remove or
  Replace to change that behavior. Other edited fields replace the value
  for the whole selection. Saving creates a shared revision immediately.
  Approving or dismissing candidates leaves music files intact.
- **Sync** compares files on this Mac. **Check** means the shared revision
  differs, the checkpoint is missing or a filename is new. **Missing**
  counts expected filenames absent on this Mac. **Check folder** means
  the folder is empty, unavailable or has changed identity. Verify the
  original folder before proceeding. These hints skip file contents.
  Choose **Check for changes** for a full comparison, including renames
  and changed bytes. Leaving the panel preserves a preview in this tab.
  Sync updates the offline snapshot. Open **History → Sync history** for
  this Mac's sessions.
- **Rekordbox** opens [assisted import and handoff](staging.md#assisted-import).
  Keep the original library and source exports. A catalog edit never
  updates the native database on its own. A configured Mac can
  [write reviewed filing to a closed library](#file-directly-in-rekordbox).
- **Library State** compares saved evidence. **State** on a track selects
  that track. Return with **‹ Library** or Option+Left.
- **Saved copy** is read-only. The player prefers a local file matching
  the exact catalog digest and streams missing files when connected.
  The app retries when the connection returns.
- From HTTPS, choose **Sync** or **Rekordbox** for the link to the
  installed app. On the Mac, Spotify, Soulseek and Staging use the same
  private HTTPS gateway. Only Spotify authorization opens its own hosted
  page. Complete sign-in there and refresh Spotify in the app.

Only run the launcher on trusted single-user Macs. Anyone with local
loopback access during the session can use the browser UI. Never publish
these ports. Test recovery in a new directory and database per the
[recovery guide](library-lab.md). Keep the PostgreSQL volume, hub data,
original recovery kit and laptop recovery copies private.


## Run a catalog command

Choose **Commands** (the ⌘ button on a narrow screen) or press
**Command+Shift+K**. Type part of a command name or shortcut. Press Enter
for the first result, use the arrow keys to choose another, or Escape to
close. Commands follow the active view, selection and connection. For
example, select two tracks and search for *Edit tags and comments*.
**Command+K** still finds playlists. Use Ctrl in place of Command on a PC.

## Review missing tracks

In the Mac app, open **Sync → Check for changes → Missing**. Each missing
track requires a choice, including conflicts where the surviving copy
changed. You can play the surviving file before deciding.

- **Restore to laptop** puts the shared copy back on this Mac.
- **Delete from library** removes the track from the shared libsync catalog
  and its playlists. Recovery history and native Rekordbox entries remain.
  Tracks with published Rekordbox prep are protected against removal.
- On a second Mac that still has the file, **Remove from laptop** archives
  its copy locally. **Restore to library** puts the track back in libsync.
  If a protected record changed, restore the saved version before editing.

**Review & sync** lists removals by filename. Check the whole batch,
including changes outside the filter, before choosing **Apply changes**.
Use **Back to review** to revise decisions. To remove a track from the
native Collection, review the entry separately in Rekordbox.

## Edit playlists

Open **Playlists** below the table, right-click a track or a playlist,
or press **Shift+F10** with a row focused. **+** creates a playlist,
folder or smart playlist. Use **Commands** for the same actions without
right-clicking. Finish any pending tagging draft first.

| Action | How to do it |
| --- | --- |
| Create an empty list | Press **Shift+L**. Choose its name and parent folder. |
| Create a list in visible order | Select tracks and press **Command+Shift+L**. |
| Add tracks | Press **L** and search for the destination, or drop tracks on a playlist. Existing members are skipped. Other playlists keep their copies. |
| Reorder tracks | Clear filters and click **#** for saved order. Drag above or below a row, or use **Shift+R**. The first selected track takes the requested position. |
| Remove tracks from a list | Press **Shift+Backspace**. The preview includes every occurrence. The files stay in the library. |
| Rename or move | Select the playlist and use **F2**. To move or delete a folder, empty it first. |

With no selection, track actions use the focused row. Select distinct tracks
to add or move them as a group. A playlist imported with repeated tracks
retains them on export. Resolve repeats before reordering. The staging
destination `import / new batch` and its parent are reserved.

Check the preview, then choose **Apply changes**. A drop opens the preview
directly. **Back** lets you revise the action and Escape cancels. A new
revision invalidates a pending preview. Check **History** after an
interrupted save. Renaming a linked playlist preserves its Spotify mapping.
Duplicating one leaves the copy unlinked. Deleting the original removes its
local link. None of these actions writes to Spotify or Rekordbox.

### Smart playlists and local export

Use **New smart playlist** to combine up to ten conditions with **all** or
**any**. Extended comparisons require a [coordinated helper upgrade](compatibility.md#rehearse-a-mixed-release). For example, choose genre contains House and year greater than
2020. Supported text fields are artist, title, album, genre, label, key
and comments. Compare year, duration in seconds and play count as whole
numbers. Older unsupported rules remain readable. Results follow saved
catalog changes. Pending and dismissed tracks stay out. Right-click
a smart playlist to edit supported rules, rename, duplicate or delete it.
Use **New playlist from selection** to freeze an ordered selection.

In the **Mac app**, choose **Export playlist to M3U8** for a regular list
or the current matches of a smart list. The helper checks each approved
local MP3 against the hub and keeps the full saved order, including tracks
hidden by a filter. Sync missing or changed files and retry. Import the
downloaded M3U8 on the same Mac. It contains paths only. Check existing
native playlists before importing to avoid duplicate lists.

### Check intelligent playlist results

Choose **Rekordbox → Choose Rekordbox XML** with a fresh collection export.
For each supported rule, libsync evaluates the metadata in that export and
compares native track IDs with the playlist at the same folder path.
Expand the result to see missing playlists, extra or missing IDs and duplicate
entries. This works without database access. A match verifies the result
on those tracks. The [XML format](https://cdn.rekordbox.com/files/20200410160904/xml_format_list.pdf)
omits the definition, so even a regular playlist can have matching results.
Keep using [assisted import](staging.md#assisted-import) for track preparation.

### Connect the Rekordbox database

Direct writes are optional and off by default. They have been checked on
Rekordbox 6.8.8 with a generated test library: Rekordbox reopened, kept
every edit through later saves and exported the expected collection.
Rehearse on a disposable library and keep a full native backup before
using them with a working collection. Other versions are refused.

The Mac helper needs the optional `rekordbox` extra, a matching hub build,
a local Rekordbox 6.8.8 database with automatic sync disabled and the
SQLCipher key of your own installation. See
[how Rekordbox 6 encrypts its database](https://github.com/liamcottle/pioneer-rekordbox-database-encryption).
Only the Mac helper reads `LIBSYNC_REKORDBOX_DIR` (absolute, physical
folder containing `master.db` and `masterPlaylists6.xml`) and
`LIBSYNC_REKORDBOX_KEY_FILE` (absolute path to a private file with the
key, owned by the current user, mode 0600). The standard helper leaves
both features disabled. Never put the key in the browser or repository.

Every write follows the same steps. The helper requires Rekordbox and
its agent to be closed, copies the database and playlist index to its
private workspace, edits the copy, reads it back and only then replaces
the originals. It keeps the original pair together in
`rekordbox/rules-backup-*` in the helper workspace. If
`rekordbox/rules-interrupted` exists, keep Rekordbox closed. Preserve the
current files, inspect the recovery folder named by that marker and
restore the verified pair together before clearing it. Never combine a
database from one copy with the index from another.

### File directly in Rekordbox

Use this instead of dragging tracks between playlists and retyping names
after an [assisted import](staging.md#assisted-import). It covers approved
tracks that Rekordbox has already imported from this Mac's music folder.

1. Use the active prep Mac. Finish pending sync or handoff, back up the
   library, quit Rekordbox and its agent, and leave both closed.
2. Choose **Rekordbox → Review direct filing**. Each track lists its
   changes: playlists to join, removal from `import / new batch`, and
   artist or title where Rekordbox differs from the approved values.
   Clear a checkbox to skip a track. **Cancel** leaves the library unchanged.
3. Choose **Write to Rekordbox** within ten minutes. Reopen Rekordbox,
   export the collection and inspect it as usual. The export remains the
   evidence for verification, sign-off and handoff.

New members go to the end of a playlist in libsync's order. Missing
folders and playlists are created at the end of their parent. A track
stays in staging unless its approved filing has moved on. Tracks that
Rekordbox has not imported are counted and left for a batch import.
A name that Rekordbox uses for a folder, an intelligent playlist or with
different capitalization blocks that track until you resolve it. So does
a file listed twice, or changed audio.

Before saving, the helper compares every table with its state before the
edit. Only the reviewed track fields, playlist rows and the update counter
may differ. Cues, grids, analysis, My Tag, history and every other track
stay byte-for-byte identical, or nothing is installed. Direct filing never
imports audio, removes a playlist or renames one.

### Refresh Rekordbox rules

Exchange intelligent playlist definitions with a
[connected database](#connect-the-rekordbox-database).

1. Use the active prep Mac. Finish pending sync or handoff, back up the
   library, quit Rekordbox and its agent, and leave both closed.
2. Choose **Rekordbox → Refresh Rekordbox**. Review each proposed direction.
   A new list or a change on one side has a suggested direction. If both
   rules differ without a common version, choose which one to keep or skip.
   **Cancel** leaves the catalog and native library unchanged.
3. To adopt a former XML snapshot, select **Convert imported list to
   intelligent** explicitly. This replaces the fixed list in libsync.
   Linked lists, changed membership and lists with prep receipts are
   protected. Create matching parent folders on both sides first.
4. Choose **Apply selected** within ten minutes. Reopen Rekordbox after
   success and check a fresh export as above. Refresh again to check for
   remaining rule differences. No XML transfer is needed to exchange rules.

Refresh handles creation and rule edits. It leaves unsupported native
conditions alone. Native renames and deletions stay manual. A local link
records the folder path, native UUID and last matching rule on this Mac.
A missing or replaced linked playlist requires separate review.

Hub imports form one undoable command. A hub commit and the local file
replacements are separate. If only the imports succeeded, review the hub
and refresh again. Undo in libsync acts on the hub only.

## Undo and redo

In the catalog, use **Command+Z** and **Command+Shift+Z**. Text fields keep
their native editing shortcuts. Open dialogs have their own controls.

- Tagging drafts take priority while a draft or its undo/redo history is in
  the tab. Draft undo is immediate and local. Save or discard pending edits
  before reviewing saved changes. Use **History** to see saved changes
  when a draft has already been undone.
- For saved changes, open **History** or use a shortcut to preview the
  affected filenames and before/after values. Check the original revision
  and use **Confirm undo** or **Confirm redo**. Escape cancels. Each
  confirmation appends a new revision. Both computers share the same
  sequence of saved changes. A stale preview cannot apply. Reload and
  review again if the other computer made a change.
- The history covers direct metadata edits, saved tagging sessions, Review
  queue approvals and dismissals, approved filing, playlist changes,
  folder edits and smart rules.
  A bulk change is one operation. A new edit clears redo. A no-op keeps it.
- A catalog revision from any other writer starts a new history boundary.
  This includes a sync that changes the catalog, a restore, admission of
  new audio and applied Library State edits. Earlier revisions remain
  visible. History begins with the first supported edit after upgrade.
- Undo changes the hub catalog only. It cannot undo uploads, source cleanup,
  MP3 rewrites, external provider actions, native imports or USB exports.
  Review laptop sync and native differences separately. Offline snapshots
  show revision summaries and cannot submit commands.

## Tag a crate

Press **B** to open Tagging. With no marks, edits target the cursor. Mark
several tracks with **X** or Shift+arrows to change them together. Check
the target names in the panel. Clear marks to return to a single track.

- Use **G** to find a tag. Enter applies a match. Use Create for a new
  name. A checked tag applies to every target. A fraction shows partial
  coverage. Click a partial tag to fill gaps, click a checked tag to
  remove it, or Option-click to remove it from all targets.
- Star up to nine favorites. **Shift+1** through **Shift+9** toggle the
  numbered tags. **Tag sets** saves the tags shared by the targets as a
  named combination. Applying a set retains each track's other tags.
- Press **1–5** to rate or **0** to clear. **Rate & next** advances after
  each single-track rating. Type a genre and press Enter to stage it.
- **Command+Z** undoes a draft action. Add Shift to redo. Green dots mark
  staged tracks. Search, sorting and filters use the saved catalog so the
  queue stays still during a pass. Closing the panel keeps the draft.
- **Command+Enter** opens Review from the table. Check the before and
  after values across all playlists. Revert individual tracks or save
  everything in one revision. A concurrent change to a field you edited
  blocks the save until you revert the conflicting track. Unrelated
  changes are retained. On Windows or Linux use Ctrl in place of Command.

Drafts live only in the tab. Save before reloading or closing. A save
updates the hub immediately. Laptop sync and Rekordbox remain separate.
The original **E** editor and **T** picker still support direct edits
outside a draft.

Use **F** to find unrated tracks, missing genres or missing tags. Combine
these with other filters and search. **Saved filters** stores a named
combination to apply in any playlist. Filter presets, starred tags and tag
sets are preferences local to that browser. They do not change playlists.

## Browse and build a track selection

With the helper running, the saved library can appear while connecting.
Editing becomes available once the hub answers. An explicit sync updates
the laptop recovery copy. Tagging never calls Spotify.

- **T** opens tag suggestions for the marked tracks or the current track.
  Use arrows and Enter to choose tags. Review the titles before saving.
  Press **M** on a matching track to use it as the new reference.
  Press **M** on the reference itself to restore the previous filters.
  **[** and **]** step through tracks. Comma and period seek ten seconds.
- **Command+K** finds a collection, folder or playlist. Type a name, then press Enter to open it.
  Use the arrow keys to navigate the tree. The folder name shows all its
  tracks once. A playlist retains repeated entries and the original order.
  The arrow beside a folder toggles expansion. Drag the sidebar edge or
  use the left and right arrows on its separator to adjust the width.
- **P** lists the playlists containing the focused track. Pick one to jump
  to the track there. Option+Left and Option+Right revisit recent views.
  Filters, sort order and position are held per view during the session.
- **/** searches the current view. Try `artist:"example duo" -tag:vocal`,
  `bpm:118-124 rating:>=4` or `key:8A`. Use **F** for filters including
  any/all tag matching. **M** uses the focused track's BPM ±3% and
  compatible Camelot keys, keeping the other active filters. From a playlist,
  use the match count in the status bar to look across the full library.
- Click a column heading to sort ascending, descending, then clear.
  Shift-click another heading for a second sort. Click **#** to restore
  playlist order. Sorting never changes the imported playlists. Drag
  column edges to resize. Use **Columns** for width, order, visibility,
  density and keyboard sorting. Layout and expanded folders are saved
  locally in the browser.
- **Enter** plays the focused track. **Space** pauses or resumes playback.
  **J** reveals the current track. **Command+A** selects the filtered set.
  Repeated tracks share a single edit. Filtering keeps only marks still visible.

Refresh the hosted page for web updates. Upgrade and restart the Mac
helper to update its installed interface, then reload the app.
