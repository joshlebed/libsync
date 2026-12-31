# Where a change belongs

Follow one track from its source to a set. The table names modules under
`src/libsync/` and exercises under `tests/integration/`. The browser proposes
changes. The component that owns a record checks the proposal again when
saving it. See [state transitions](state-machines.md) before adding a writer.

| Work | Owner and entry points | Start with |
| --- | --- | --- |
| Window and playback | `companion.py` launches the Mac app. `viewer.py`, `gateway.py`, `desk.py` and `workspace.js` combine hosted routes and local actions. | `test_desktop.py`, `test_hosted.py` |
| Find music | `spotify_read.py`, `spotify_cache.py` and `spotify_compare.py` handle the shared read-only comparison. `soulseek_web.py` manages the transfer path. | `test_spotify_hub.py`, `test_soulseek_web.py` |
| Admit audio | `stage_routes.py` → `staging.py`, `intake_store.py` and `intake_audio.py`. Draft proposals live in `drafts.py` and `autofill.py`. `cleanup.py` handles separately authorized cleanup. | `test_staging.py`, `test_autofill.py` |
| Edit library | `catalog.py` routes requests. `projection.py` builds views. `registry.js` and `commands.js` dispatch actions. `commands.py` journals reversible edits. `playlists.py` and `smart.py` own ordered lists and rule evaluation. | `test_commands.py`, `test_catalog.py` |
| Persist or restore | `hub.py` owns immutable revisions, blobs and portable archives. `schema.py` owns additive migrations. `audit.py` inspects a store. | `test_recovery.py` |
| Copy files | `library.py` scans. `merge.py` plans. `client.py` owns each Mac's checkpoint, pending job and recovery copy. | `test_library_sync.py`, `test_sync_browser.py` |
| Reconcile metadata | `observation.py` and `observation_store.py` collect evidence. `library_state.py`, `reconcile.py` and `review_plans.py` compare sources and bind approved decisions. | `test_observation.py`, `test_review_plans.py` |
| Prepare and hand off | `native.py` and `import_jobs.py` coordinate packages. `exchange.py` handles XML. `prep.py` owns the shared ledger. `performance.py` helps check exports. | `test_native.py`, `test_exchange.py` |
| Optional closed-app edits | `rule_refresh.py` compares rules. `native_filing.py` files existing imports. `rule_store.py` stages and verifies a local database and index pair. | `test_rule_refresh.py`, `test_native_filing.py` |

The hub uses PostgreSQL in production and also supports SQLite for local
tests. A Mac has its own SQLite workspace and separate Rekordbox collection.
The private web app can work while the Mac is asleep. Local playback,
filesystem sync and native work require the Mac helper. Keep provider and
helper credentials, private library paths and raw exports out of the public
repo. The [legacy CLI](desktop.md) has a separate Spotify write path.

For an editing feature, follow the button or shortcut to the route, identify
the owning transaction, then trace what the other Mac will see on its next
scan. Check [compatibility](compatibility.md) before changing saved values.

## Review module boundaries

Run `make boundaries` to list groups of mutually dependent modules.
Use `make boundaries MODULE=staging` to find direct Python imports and
their import sites without executing application code. The report covers
static imports in top-level Python files under `src/libsync`, including
function-local and conditional imports. Check routes, browser bundles,
dynamic imports and test fixtures separately. A cycle is a place to inspect,
not evidence of a runtime failure.

### Recommended refactors in order

Make each change independently when touching the corresponding feature.
Start with the named regression checks. Rerun the map and confirm that the
pair no longer depends on itself through another module. Keep archive,
HTTP and database formats stable during extraction.

1. **Field comparison.** `library_state.dashboard` imports
   `reconcile.summarize`, while `reconcile` takes `FIELDS` and
   `_comparable` from the dashboard module. Move just the field list and
   comparison function to a shared module with no storage dependencies.
   This is the lowest-risk first change. Preserve original spellings and
   test valid dates, malformed dates, track totals and empty numeric values.
   Start with `tests/unit/test_library_state.py::test_shared_field_comparison`.
   Then run `tests/unit/test_reconcile.py`, `test_observation.py` and
   `test_review_plans.py`. An unchanged observation must yield the same
   conflicts and baselines.
2. **Playlist preview and undo.** `commands.reverse` uses
   `playlists.layout` and `playlists.diff`, while `playlists.review`
   calls `commands.record`. Move the layout reader and diff helpers into
   a projection module both can import. Leave command validation, preview
   binding and the single journal transaction in place. Run
   `test_commands.py` on both stores, `test_compatibility.py` and
   `test_catalog.py::test_playlist_interactions`. Compare exact order,
   repeated tracks, history and stale confirmations. Renaming preserves
   Spotify identity and copying drops it. Check
   `test_spotify_hub.py::test_renaming_preserves_spotify_identity_not_copies`.
3. **Catalog and prep.** `Hub.sync` asks `Prep._latest` whether removal
   would strand a published track. `prep` imports `Problem` and `DIGEST`
   from `hub`. Move the error type and digest contract to dependency-free
   definitions, retaining existing imports for callers. Give prep a named
   query for protected IDs using the caller's transaction. Reading through
   another connection would open a race. Run
   `test_recovery.py::test_published_prep_blocks_history_removal`,
   `test_library_sync.py::test_delete_imported_track_and_review_on_second_mac`
   and `test_native.py::test_deliberate_handoff`.
4. **Closed-library filing.** `Filing.review` opens a `RuleStore` that
   imports the same filing module for row reads, writes and audits. Extract
   the table definitions and row operations together. Keep proposals,
   choices and expiry in filing. Keep both locks and the active-device and
   handoff checks in `Native.action` around review and installation. Keep
   closed-app checks, stamps, readback, paired installation, recovery
   markers and backups in `RuleStore`. Run `test_native_filing.py`
   and `test_rule_refresh.py`, including interrupted installation and
   unrelated row changes. Move the test's `_snapshot` fault injection
   with the audit code. Require a separate generated-library reopen
   and export check before enabling a changed native writer.

### Where to keep existing boundaries

- Keep sync planning separate from recovery in `Client.finish`. A pending
  decision may survive a lost response. Use the interruption tests in
  `test_library_sync.py` before moving a checkpoint or filesystem write.
- Keep draft editing and approval distinct. When changing `staging.js`,
  extract pure draft transitions into `staging_model.js` and test them in
  Node. Keep authorization and stale-version checks in the hub. Exercise
  `test_staging.py::test_stale_approval_never_switches_to_the_next_arrival`
  and the focus, cancellation and audition tests.
- Keep verification separate from application imports. The portable scripts
  own selection, source identity and reports. A registered adapter supplies
  local tools and additional lab checks. Avoid duplicating selection rules
  or putting private driver paths in application code.
