# seanime-cli: download a HEVC/AV1 release into the Seanime library.
#
#   make                              use the title copied to the clipboard
#   make ARGS="Mushoku Tensei III"    pass a title (and flags) to the script
#   make ARGS="Mushoku Tensei III --dry-run"
#   make ARGS="--all --dry-run"        sync every Watching + Releasing series

ARGS          ?=
.DEFAULT_GOAL := run

.PHONY: run test cov lint typecheck profile
run:
	uv run seanime-cli $(ARGS)

test:
	uv run pytest

cov:
	uv run pytest --cov --cov-report=term-missing --cov-fail-under=90

lint:
	uv run ruff check .

typecheck:
	uv run ty check

profile:
	rm -f profile.pid; \
	PROFILE_PID_FILE=profile.pid uv run python scripts/profile.py --duration 8 & \
	sleep 1; \
	uv run py-spy record -o profile.svg --duration 10 --pid $$(cat profile.pid) --nonblocking; \
	wait
