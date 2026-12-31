# libsync

libsync helps a DJ review new music, prepare it in Rekordbox and keep two
laptops in sync. The hub holds the catalog, separate review drafts and audio.
The DJ approves changes, checks a fresh native export and chooses when to hand
off preparation to another computer.

Developers can start with [setup](docs/development.md), the
[architecture map](docs/architecture.md) and [verification](docs/verification.md).
Check [remaining release work](docs/roadmap.md) before a rollout.

## One library window

On a [configured Mac](docs/catalog.md#laptop), run `dj` or open the launcher.
Use the sidebar to move between tracks, Staging, Sync, Rekordbox and Library
State. The player, filters and pending reviews stay in the window. Use
Command+Shift+K for commands, or the menu on a narrow screen. Closing the
terminal is safe. The login helper reconnects in the background and never
starts a sync. The private HTTPS library remains available without a Mac.

Select tracks and press **L** or drag them onto a playlist. Use **+** to
create regular playlists, folders and smart playlists. [Review the changes](docs/catalog.md#edit-playlists)
before applying them. The Mac app can export a checked M3U8 for Rekordbox
and [compare intelligent playlist results](docs/catalog.md#check-intelligent-playlist-results)
against a fresh collection export. A Mac with a connected Rekordbox 6.8.8
database can [file approved tracks directly](docs/catalog.md#file-directly-in-rekordbox)
and exchange intelligent playlist rules.

## Self-hosted library

The [private hub](docs/catalog.md) adds a PostgreSQL catalog, playback,
a private web interface, manual review, bulk tags, read-only Spotify playlist
comparison and explicit laptop sync. Use [Commands and History](docs/catalog.md#run-a-catalog-command) to find actions and review saved undo or redo on either laptop. The optional [server-side Soulseek
worker](docs/catalog.md#search-soulseek-from-the-library) lets either laptop
search and review transfers. [Staging and Rekordbox prep](docs/staging.md)
bring server downloads and your own files into one review queue.
[Auto-fill drafts](docs/staging.md#auto-fill-a-batch) proposes file cleanup,
playlist tags, Spotify matches and missing artwork. Check the suggestions,
approve the batch, prepare local imports, then verify a
fresh native export. Start with the lab before [attaching a collection](docs/attach.md).
Read [operations and recovery](docs/recovery.md) before a production upgrade.

Use [Library State](docs/library-state.md) to inspect the original catalog
and later arrivals across Macs. Compare local MP3s, ID3 fields, Rekordbox
exports and prep receipts. Review field changes in a saved batch and confirm
each source after sync. The Mac helper also previews native playlists and
records separate offline, USB export and player checks.

## Try the two-user sync lab

From a checkout with uv, run `make lab`. Open the two local links in the
terminal. Start with Jade and choose **Check for changes**. Review a rename,
an upload, a download and two competing values for the same tag. Confirm,
then check Indigo. The lab generates its own WAVs and uses temporary client
folders and a temporary local server. Ctrl+C ends the session and discards
the lab. Do not put personal files in it.

See the [testing and recovery guide](docs/library-lab.md) for the CLI,
PostgreSQL rehearsal and current limits. This is an experimental sync engine.
The existing `libsync sync` command still talks to Spotify.

## Offline library preview (source checkout)

Run `python -m libsync.library scan /path/to/music` from an installed checkout.
Save the JSON outside the music folder. Keep these inventories private.
Use `python -m libsync.library preview base.json local.json server.json`
to compare two scans against the last verified inventory shared by both sides.
These commands work offline, independently of the Spotify sync command.

Only flat folders are supported. The scanner hashes audio files and rejects
empty, changing or ambiguous libraries. Review possible renames alongside
their missing and added paths. Tag edits and audio replacements both change
the file hash. A missing path needs investigation before any deletion.
This preview makes no changes and does not establish a sync baseline.

## Installation from GitHub

Use Python 3.11 or newer. Run the CLI directly with uv:

```bash
uvx --from git+https://github.com/joshlebed/libsync.git libsync --help
```

For a persistent install, choose one of these commands. Run it again to
update the tool from the default branch.

```bash
uv tool install --force git+https://github.com/joshlebed/libsync.git
pipx install --force git+https://github.com/joshlebed/libsync.git
python -m pip install --upgrade git+https://github.com/joshlebed/libsync.git
```

For development on a specific branch, follow [CONTRIBUTING.md](CONTRIBUTING.md).

## Desktop tools

The [desktop guide](docs/desktop.md) covers the separate Rekordbox-to-Spotify
sync command, manual CSV matching, the terminal Soulseek client, identification
and analysis scripts. The desktop sync command can write to Spotify. Use
[Sync Spotify on the hub](docs/catalog.md#check-spotify-playlists) to refresh
the shared read-only comparison.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and guidelines.

## License

MIT License - see [LICENSE](LICENSE) file for details.
