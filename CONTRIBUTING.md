# Contributing to libsync

Write the product name as `libsync` in all contexts, including headings and
the start of a sentence. Use the same spelling for the package and repository.

Thank you for your interest in contributing to libsync! This guide will help you set up your development environment and understand our development workflow.

## Development Setup

### Prerequisites

- Python 3.11 or higher
- [uv](https://docs.astral.sh/uv/) for Python project management
- [ffmpeg](https://www.ffmpeg.org/download.html) installed and available on PATH
- [pipx](https://pipx.pypa.io/stable/installation/) for testing wheel installation locally

### Initial Setup

1. Clone the repository:

```bash
git clone https://github.com/joshlebed/libsync.git
cd libsync
```

2. Install development dependencies using uv:

```bash
uv sync --locked --extra hub --extra soulseek
```

Include `--extra analysis` for the standalone BPM and visualization scripts.
Use `make check` to lint and test this environment. The library rehearsal in
CI installs all extras and runs the browser tests with disposable PostgreSQL.

3. Install pre-commit hooks:

```bash
uv run pre-commit install
```

4. Create a `.env` file for testing:

```bash
cp .env.example .env
# Add your Spotify API credentials to .env
```

### Development Workflow

#### Catalog commands

Add a catalog action in `src/libsync/commands.js`. Give it a stable ID, a
label, an availability check and one handler. Use `registry.run(id)` for
additional entry points. The menu and shortcuts use the same definition.
Keep text inputs, modal dialogs and widget navigation local. The typed
registry in `registry.js` uses tinykeys to match chords. To update it,
pin the new version with npm, run `npm run vendor`, and commit the locked
dependency and generated browser file together. The offline wheel includes
the library and license. `npm run check` checks the copy and runs UI tests.

For a reversible catalog edit, validate the request in its owning service
and register the allowed fields in `src/libsync/commands.py`. Use
`commands.record` to append the revision and journal row together. The
journal identifies reviewed writes by revision. It never trusts a client
device name. Undo checks the full expected catalog, validates the field
boundary and recomputes the preview inside the hub writer transaction.
Keep external effects and operations that also update other tables out
of this journal. Add multi-client and recovery tests before expanding it.

#### Running the Code

During development, use uv to run the code:

```bash
# Run with uv
uv run libsync sync --help
```

#### Using the Makefile

Common commands are available via Make for convenience:

```bash
# Show all available make commands
make help

# Sync playlists (use when Spotify has changed since last sync)
make sync

# Preview overwriting Spotify playlists from Rekordbox (dry run)
make sync-dry-run

# Overwrite Spotify playlists from Rekordbox (uses cached data)
make sync-overwrite
```

#### Useful Shell Aliases

Add these to your `.bashrc` or `.zshrc` for convenience:

```bash
# Update the path to match your local repo location
LIBSYNC_REPO_DIRECTORY="${HOME}/code/libsync"
alias libsync-dev="cd ${LIBSYNC_REPO_DIRECTORY} && uv run libsync"
```

### Testing

#### Running with Sample Data

The repository includes sample data for testing:

```bash
# Test sync command
uv run libsync -vv sync \
  --rekordbox_xml_path sample_data/example_rekordbox_export.xml \

# Test analyze command
uv run libsync analyze \
  --rekordbox_xml_path sample_data/example_rekordbox_export.xml

# Test identify command
uv run libsync id file \
  --recording_audio_file_path sample_data/file.mp3

uv run libsync id youtube \
  --youtube_url "https://www.youtube.com/watch?v=6qSnO5U95yU"
```

#### Running with Your Own Data

```bash
# Sync with your Rekordbox library
uv run libsync -vv sync \
  --rekordbox_xml_path ~/Documents/rekordbox/rekordbox_export.xml \

# Analyze your library
uv run libsync analyze \
  --rekordbox_xml_path ~/Documents/rekordbox/rekordbox_export.xml
```

### Code Quality

#### Linting and Formatting

We use Ruff for both linting and formatting:

```bash
# Run linter
uv run ruff check src/

# Run formatter
uv run ruff format src/

# Run both with pre-commit
uv run pre-commit run --all-files
```

#### Type Checking

`make check-style` runs strict mypy on the new record, draft and durable
file modules. Expand the checked list as boundaries become typed. Older
modules still have diagnostics. The full check also type-checks the browser
draft state model and runs its Node tests. See the [rehearsal setup](docs/library-lab.md#automated-rehearsal).

### Project Structure

```
libsync/
├── src/libsync/        # Main package source code
│   ├── analyze/        # Library analysis tools
│   ├── db/            # Database operations
│   ├── id/            # Song identification tools
│   ├── spotify/       # Spotify integration
│   └── utils/         # Shared utilities
├── sample_data/       # Test data
├── data/              # Caches and mappings
├── scripts/           # Utility scripts
├── pyproject.toml     # Project configuration
└── .pre-commit-config.yaml  # Pre-commit hooks
```

### Making Changes

1. Create a new branch for your feature/fix:

```bash
git checkout -b feature/your-feature-name
```

2. Make your changes and ensure tests pass
3. Run pre-commit checks:

```bash
uv run pre-commit run --all-files
```

4. Commit your changes with a descriptive message
5. Push your branch and create a pull request

### Adding Dependencies

To add a new dependency:

```bash
# Add a runtime dependency
uv add package-name

# Add a development dependency
uv add --group dev package-name
```

Then run `uv sync` to update the lock file.

### Building and Publishing

To build the package:

```bash
uv build
```

To publish to PyPI (maintainers only):

```bash
uv run twine upload dist/*
```

### Testing wheel installation locally

```bash
# Build the wheel
uv build

# Install the wheel
python -m pip install --force-reinstall dist/libsync-*.whl
```

## Future Development Ideas

### Features

- Support for tracking deletions from Rekordbox
- Read-only playlist support (e.g., "to be tagged")
- Multi-threaded Shazam processing for faster identification
- Direct integration between ID tool and Spotify playlist creation

### Technical Improvements

- Add more comprehensive test coverage
- Improve error handling and user feedback
- Add progress bars for long-running operations
- Implement caching strategies for better performance

## Getting Help

- Open an issue on GitHub for bugs or feature requests
- Join our discussions for questions and ideas
- Check existing issues before creating new ones

```

```
