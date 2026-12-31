.PHONY: help sync sync-check sync-overwrite analyze test

help: ## Show this help message
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' Makefile | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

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

.PHONY: setup doctor status verify-full verify-native verify-compat verify-changed sandbox diagnose reproduce
sandbox: ## Two generated devices on loopback. FRESH=1 for a temporary lab
diagnose: ## Explain a recorded run with RUN=<id>
reproduce: ## Repeat recorded offline checks against current files with RUN=<id>
setup: ## Install locked packages and browsers
doctor: ## Diagnose local tools without installing
status: ## Show source and portable verification status
verify-full: ## Run the full offline suite with available lab checks
verify-native: ## Drive the registered disposable Rekordbox lab
verify-compat: ## Rehearse upgrades, mixed readers, recovery and helper installation
verify-changed: ## Check committed and local work, optionally set BASE
setup doctor status verify-full verify-native verify-compat verify-changed sandbox diagnose reproduce:
	@python3 -B scripts/dev.py "$@"

.PHONY: boundaries
boundaries: ## Map import cycles or see direct callers with MODULE=staging
	@python3 -B scripts/boundaries.py

.PHONY: check-style
check-style:
	.venv/bin/ruff check src tests scripts/check_full.py scripts/verif*.py scripts/dev.py scripts/boundaries.py scripts/helper_release.py deploy/hub_requirements.py
	.venv/bin/ruff format --check src tests scripts/check_full.py scripts/verif*.py scripts/dev.py scripts/boundaries.py scripts/helper_release.py deploy/hub_requirements.py
	.venv/bin/mypy --strict --follow-imports=silent src/libsync/records.py src/libsync/durable.py src/libsync/drafts.py

check: check-style ## Check code and run offline tests in an installed checkout
	.venv/bin/pytest -q

lab: ## Two disposable libraries on loopback, no Spotify or preexisting database
	PYTHONPATH=src uv run --no-project --isolated --python 3.13 --with requests --with mutagen --with pillow python -m libsync.lab

-include deploy.local.mk
.PHONY: deploy
deploy: ## Push the current branch, update the private hub and verify authentication
	@test -n "$(HUB_HOST)" && test -n "$(HUB_STORE)" && test -n "$(HUB_REPO)"
	@changes=$$(git status --porcelain --untracked-files=all) && test -z "$$changes"
	@branch=$$(git symbolic-ref --short HEAD) && case "$$branch" in *[!A-Za-z0-9_./-]*) exit 1;; esac && \
	verified=$$(git rev-parse HEAD) && \
	make check-full && test "$$(git rev-parse HEAD)" = "$$verified" && \
	changes=$$(git status --porcelain --untracked-files=all) && test -z "$$changes" && git push origin "$$verified:refs/heads/$$branch" && \
	ssh "$(HUB_HOST)" "set -e; cd '$(HUB_REPO)'; clean() { changes=\$$(git status --porcelain --untracked-files=all); test -z \"\$$changes\"; }; clean; \
	test \"\$$(git symbolic-ref --short HEAD)\" = '$$branch' || { echo 'Hub branch differs from deployment branch' >&2; exit 1; }; \
	git pull --ff-only origin '$$branch'; clean; test \"\$$(git rev-parse HEAD)\" = '$$verified'; \
	sh deploy/server.sh '$(HUB_STORE)' '$(HUB_WEB)' '$(HUB_OWNER)'"
