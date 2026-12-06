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
    args = cli.build_parser({"base": "http://cfg:8080"}).parse_args([])
    assert args.base == "http://cfg:8080"


def test_lib_and_provider_not_read_from_config() -> None:
    args = cli.build_parser({"lib": "/srv/lib", "provider": "nyaa"}).parse_args([])
    assert args.lib == cli.DEFAULT_LIB
    assert args.provider is None


def test_flags_override_config() -> None:
    args = cli.build_parser({"base": "http://cfg:8080"}).parse_args(["--base", "http://other"])
    assert args.base == "http://other"


def test_main_syncs_settings_categories(tmp_path, monkeypatch) -> None:
    synced: list[dict] = []

    class FakeClient:
        def __init__(self, base, provider):
            pass

        def sync_settings(self, overrides):
            synced.append(overrides)

        def scan_library(self):
            pass

    monkeypatch.setattr(cli, "load_config", lambda: {"settings": {"library": {"autoScan": False}}})
    monkeypatch.setattr(cli, "Seanime", FakeClient)
    assert cli.main(["--scan"]) == cli.EXIT_OK
    assert synced == [{"library": {"autoScan": False}}]


def test_main_ignores_broken_settings_sync(monkeypatch, capsys) -> None:
    class FakeClient:
        def __init__(self, base, provider):
            pass

        def sync_settings(self, overrides):
            raise cli.SeanimeError("could not sync settings: HTTP 500")

        def scan_library(self):
            pass

    monkeypatch.setattr(cli, "load_config", lambda: {"settings": {"library": {}}})
    monkeypatch.setattr(cli, "Seanime", FakeClient)
    assert cli.main(["--scan"]) == cli.EXIT_OK
    assert "warning" in capsys.readouterr().err


class FakeConfigureClient:
    def __init__(self, base, provider):
        self.synced: list = []

    def sync_settings(self, overrides):
        self.synced.append(overrides)


def test_configure_applies_config(monkeypatch) -> None:
    client = FakeConfigureClient(None, None)
    monkeypatch.setattr(cli, "load_config",
                        lambda: {"settings": {"library": {"autoScan": False}}})
    monkeypatch.setattr(cli, "Seanime", lambda base, provider: client)
    assert cli.main(["--configure"]) == cli.EXIT_OK
    assert client.synced == [{"library": {"autoScan": False}}]


def test_configure_without_settings_section(monkeypatch, capsys) -> None:
    client = FakeConfigureClient(None, None)
    monkeypatch.setattr(cli, "load_config", lambda: {})
    monkeypatch.setattr(cli, "Seanime", lambda base, provider: client)
    assert cli.main(["--configure"]) == cli.EXIT_SKIP
    assert "nothing applied" in capsys.readouterr().err
    assert client.synced == []