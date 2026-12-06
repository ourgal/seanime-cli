"""Shared constants and user config for seanime-cli."""

from __future__ import annotations

import os
import sys
import tomllib
from pathlib import Path
from typing import Any

DEFAULT_LIB = str(Path.home() / "Videos" / "Seanime")


def _default_config_path() -> Path:
    # Windows convention: %LOCALAPPDATA%, falling back to the profile path.
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(local) / "seanime-cli" / "config.toml"
    return Path.home() / ".config" / "seanime-cli" / "config.toml"


# User defaults live here; CLI flags override anything set in it.
CONFIG_FILE = _default_config_path()

# AniList statuses that still have episodes left to air.
ONGOING_STATUSES = {"RELEASING", "NOT_YET_RELEASED", "HIATUS"}

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_AMBIGUOUS = 2
EXIT_SKIP = 3


def load_config(path: Path | None = None) -> dict[str, Any]:
    """Read user defaults from a TOML file; {} when absent or unreadable."""
    path = path or CONFIG_FILE
    try:
        with path.open("rb") as fh:
            return tomllib.load(fh)
    except FileNotFoundError:
        return {}
    except (OSError, tomllib.TOMLDecodeError) as exc:
        # A broken config must not block the CLI: flags still work.
        print(f"warning: ignoring config {path}: {exc}", file=sys.stderr)
        return {}
