# Upgrades and recovery

## Check the hub

Use the [private deployment](catalog.md) on a trusted host. Run the report
inside the hub container. It reads a consistent database snapshot without
running migrations, activating providers or writing files.

```sh
docker compose -p libsync --env-file "$STORE/.env" -f deploy/compose.yaml exec -T hub python -B -m libsync.audit
```

Add `--deep` to hash all historical blobs and intake files during a quiet
window. Save output privately. Check the hub ID, revision, track, receipt
and blob counts and the issues array. Investigate archived admissions and
missing, ambiguous or stale evidence before cleanup. Unreferenced blobs can
be leftovers of a failed approval. Keep them during recovery. The report
does not repair data. A full status read still returns all intake rows.
Sidebar counts, waiting work, selected edits and suggestions have separate queries.

## Capture and rehearse a full restore

1. Check free space for both the capture and a separate restore. Record the
   code commit, image versions, schema versions, active storage and mount modes.
   Obtain a verified encrypted backup on another device before upgrading.
2. Pause clients and imports. Resolve active jobs and stop the gateway,
   cleanup and download worker. Leave PostgreSQL running. Capture a custom
   `pg_dump -Fc` with matching server tools and a matching copy of all data,
   the immutable index, intake, worker state, private environment and keys.
   Preserve permissions, links and ownership. Retain the original import kit
   separately. The dump contains provider credentials. Record checksums of
   files and ordered table contents. Resume the unchanged installation after
   the capture. Never copy a running PostgreSQL data directory.
3. Restore to an empty database with `pg_restore --single-transaction
   --exit-on-error --no-owner --no-privileges` using a private owner. Use
   isolated storage, no public listener, no external network and no workers.
   Compare raw table checksums, including provider state, before constructing
   services. Check all file hashes, the hub marker and the deep report.
4. Start only the storage layer twice on the isolated copy. Compare all
   historical revisions, playlist positions, draft versions, ownership and
   original table contents again. Inspect cleanup jobs before enabling any
   service. A restored pending or interrupted job requires fresh review.
   Test with disposable clients. Preserve active Mac workspaces, XML exports
   and native backups independently.
5. For cutover, stop old writers and reconcile edits since the capture. Keep
   the original store intact. Enable one gateway, verify authenticated and
   anonymous access and enable cleanup last. Never use a production inbox for
   tests.

The first two migrations validate the existing tables and add a schema ledger
and an arrival index. Migration 3 adds the plan and baseline tables.
Migration 4 adds the saved command journal. Preserve `libsync_commands`
with the revisions, prep history and review tables in full restores.
Migration 5 adds `libsync_playlists`. The first playlist command records
a complete tree beside its revision. Revisions before that use the original
import and track filing. Compare the playlist order, folder paths, smart
rules and Undo and Redo choices in History against the captured hub.
Older binaries refuse a newer ledger. For a code rollback retain all five
migrations and the protected derivative fields in the reverted build. Never delete ledger entries to force a downgrade. A failed
transaction rolls back the changes. If a migration rejects a version, checksum
or table shape, keep writers stopped and inspect a restored copy. For a code
rollback use a reviewed revert and the normal deploy process. Retain additive
tables and indexes. Do not run an older cleanup worker over unresolved jobs.

## Inspect a portable recovery

The [portable procedure](library-lab.md#rehearse-recovery-in-a-persistent-test-workspace) requires a
catalog archive and the complete blob tree. Use an empty candidate for each
attempt. If the database commits but the final marker write fails, isolate
the failed candidate and start over. Never force a hub ID to match.

A successful restore leaves a `portable-recovery` marker. The loopback hub
supports read-only inspection. The hosted gateway and worker refuse to start.
A catalog entry can survive without a receipt. An archive cannot reconstruct
a draft, source-removal consent, owner, native verification, player tests,
review plans, field baselines, command journal or login.
Prefer a matched full restore. Do not activate a portable candidate until
a separate reviewed recovery has reconciled all of those gaps.

## Release existing Mac helpers

For new operators within version 3, follow the [mixed release procedure](compatibility.md#rehearse-a-mixed-release).

Deploy the hub and upgrade both Mac helpers before the first playlist
edit. Once a revision includes a playlist tree, portable archives use
version 3. The updated helpers also read versions 1 and 2. Older helpers
cannot make or verify a complete backup after the first tree edit. Finish any open review or file operation first. Stop the old terminal
launcher, or unload the login helper with
`launchctl bootout gui/$(id -u)/org.libsync.companion`.

Build from the exact deployed commit in a clean checkout. Use a new output
path outside the checkout. Keep the commit and archive digest printed by the
builder. Transfer the archive and `scripts/helper_release.py` from the same
commit to a private temporary directory on the Mac.

```sh
python scripts/helper_release.py build "$ARCHIVE" --ref "$COMMIT"
```

From the existing private installation directory, set `SCRIPT` and
`ARCHIVE` to the temporary absolute paths. Compare the installed fingerprint
with the previous release record. Stop if unexpected local files have changed.

```sh
venv/bin/python -B "$SCRIPT" status
venv/bin/python -B "$SCRIPT" install "$ARCHIVE" "$ARCHIVE_SHA256" "$EXPECTED_INSTALLED"
```

The installer checks the digest, takes the sync lock, rejects pending work,
tests imports and both UI bundles and retains the previous package. Record
the new fingerprint and rollback directory. Retain the old launcher.
Install the corresponding `deploy/libsync.command` and configure the
[login helper](catalog.md#laptop). Run `dj` and reload the window. Verify the current revision, draft count, local playback,
native status and offline access. To undo the package update, run

```sh
venv/bin/python -B "$SCRIPT" rollback "$ROLLBACK_DIRECTORY" "$NEW_FINGERPRINT"
```

Package rollback leaves workspace data and credentials in place. Stop
the login helper before rolling back. If the previous version required
a terminal, remove the login job from automatic startup and restore its
matching launcher before opening it.
