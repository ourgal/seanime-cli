"""Tests for user config reading and config-aware parser defaults."""

from __future__ import annotations

from anime_fetch import cli, config


def test_missing_config_is_empty(tmp_path) -> None:
    assert config.load_config(tmp_path / "nope.toml") == {}


def test_reads_toml(tmp_path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('base = "http://nas:8080"\nprovider = "jackett"\n', encoding="utf-8")
    assert config.load_config(path) == {"base": "http://nas:8080", "provider": "jackett"}


def test_broken_config_warns_and_is_ignored(tmp_path, capsys) -> None:
    path = tmp_path / "config.toml"
    path.write_text("base = ", encoding="utf-8")
    assert config.load_config(path) == {}
    assert "warning" in capsys.readouterr().err


def test_windows_config_path(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(config.os, "name", "nt")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert config._default_config_path() == tmp_path / "seanime-cli" / "config.toml"


def test_parser_defaults_come_from_config() -> None:
    args = cli.build_parser({"base": "http://cfg:8080", "lib": "/srv/lib"}).parse_args([])
    assert args.base == "http://cfg:8080"
    assert args.lib == "/srv/lib"


def test_flags_override_config() -> None:
    args = cli.build_parser({"base": "http://cfg:8080"}).parse_args(["--base", "http://other"])
    assert args.base == "http://other"