"""Shared fixtures: keep tests hermetic against a real user config file."""

from __future__ import annotations

import pytest

from anime_fetch import config


@pytest.fixture(autouse=True)
def _no_user_config(tmp_path, monkeypatch):
    # cli.main() reads config.CONFIG_FILE by default; tests must not inherit
    # whatever a developer's machine has there.
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.toml")