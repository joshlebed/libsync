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
