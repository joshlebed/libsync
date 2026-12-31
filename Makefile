.PHONY: help sync sync-check sync-overwrite analyze test

help: ## Show this help message
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

test: ## Run the test suite
	uv run pytest

sync: ## Fetch fresh Spotify data, match tracks, and show diff
	uv run libsync sync --dry_run

sync-check: ## Re-check diff using cached Spotify data (after updating Rekordbox)
	uv run libsync sync --dry_run --use_cached_spotify_playlist_data

sync-overwrite: ## Overwrite Spotify playlists with Rekordbox data (uses cached Spotify data)
	uv run libsync sync --overwrite_spotify_playlists --use_cached_spotify_playlist_data

analyze: ## Analyze Rekordbox library (key distribution, unplaylisted tracks)
	uv run libsync analyze

.PHONY: check lab check-full
check-full: ## All suites on the disposable PostgreSQL cluster and both browser engines
	.venv/bin/python scripts/verify.py full

.PHONY: verify-changed
verify-changed: ## Check committed and local work, optionally set BASE
	.venv/bin/python scripts/verify.py changed

.PHONY: check-style
check-style:
	.venv/bin/ruff check src tests scripts/check_full.py scripts/verif*.py scripts/helper_release.py deploy/hub_requirements.py
	.venv/bin/ruff format --check src tests scripts/check_full.py scripts/verif*.py scripts/helper_release.py deploy/hub_requirements.py
	.venv/bin/mypy --strict --follow-imports=silent src/libsync/records.py src/libsync/durable.py src/libsync/drafts.py

check: check-style ## Check code and run offline tests in an installed checkout
	.venv/bin/pytest -q

lab: ## Two disposable libraries on loopback, no Spotify or preexisting database
	PYTHONPATH=src uv run --no-project --isolated --python 3.13 --with requests --with mutagen --with pillow python -m libsync.lab

-include deploy.local.mk
.PHONY: deploy
deploy: check ## Push the current branch, update the private hub and verify authentication
	@test -n "$(HUB_HOST)" && test -n "$(HUB_STORE)" && test -n "$(HUB_REPO)"
	@test -z "$$(git status --porcelain)"
	@branch=$$(git symbolic-ref --short HEAD) && git push origin "$$branch" && \
	ssh "$(HUB_HOST)" "set -e; cd '$(HUB_REPO)'; test -z \"\$$(git status --porcelain)\"; \
	test \"\$$(git symbolic-ref --short HEAD)\" = '$$branch' || { echo 'Hub branch differs from deployment branch' >&2; exit 1; }; \
	git pull --ff-only origin '$$branch'; test \"\$$(git rev-parse HEAD)\" = \"$$(git rev-parse HEAD)\"; \
	sh deploy/server.sh '$(HUB_STORE)' '$(HUB_WEB)' '$(HUB_OWNER)'"
