"""Offline tests for the Nakama host-library playback option."""

from __future__ import annotations

import argparse

from anime_fetch import cli, nakama
from anime_fetch.net import HttpError


def _cfg(url="http://host:43211", password="secret"):
    return {"settings": {"nakama": {"remoteServerURL": url, "remoteServerPassword": password}}}


def _settings(url="http://host:43211", password="secret"):
    return {"nakama": {"remoteServerURL": url, "remoteServerPassword": password}}


def test_parser_nakama_flag() -> None:
    args = cli.build_parser().parse_args(["--nakama"])
    assert args.nakama
    assert not cli.build_parser().parse_args([]).nakama


def test_nakama_settings_missing_returns_none() -> None:
    assert nakama.nakama_settings({}) is None
    assert nakama.nakama_settings({"nakama": {}}) is None
    assert nakama.nakama_settings({"nakama": {"remoteServerURL": ""}}) is None
    assert nakama.nakama_settings(_settings()) == ("http://host:43211", "secret")


def test_resolve_host_prefers_server_settings() -> None:
    class C:
        def get_settings(self):
            return _settings("http://server:1", "serverpw")

    assert nakama.resolve_host(C(), _cfg("http://config:2", "cfgpw")) == ("http://server:1", "serverpw")


def test_resolve_host_falls_back_to_config() -> None:
    class C:
        def get_settings(self):
            raise nakama.SeanimeError("down")

    assert nakama.resolve_host(C(), _cfg("http://config:2", "cfgpw")) == ("http://config:2", "cfgpw")


def test_resolve_host_none_when_unset() -> None:
    class C:
        def get_settings(self):
            return {}

    assert nakama.resolve_host(C(), None) is None


def test_items_from_files_labels_and_sorts() -> None:
    files = [
        {"path": "/lib/Show/ep2.mkv", "name": "ep2.mkv", "mediaId": 7,
         "metadata": {"episode": 2, "aniDBEpisode": "2"}},
        {"path": "/lib/Show/ep1.mkv", "name": "ep1.mkv", "mediaId": 7,
         "metadata": {"episode": 1, "aniDBEpisode": "1"}},
        {"path": "/lib/Show/special.mkv", "name": "special.mkv", "mediaId": 7,
         "metadata": {"episode": 0}},
    ]
    items = nakama.items_from_files(files)
    assert [i.episode for i in items] == [1, 2, None]
    assert items[0].label.endswith("E01")
    assert items[2].label == "special.mkv"
    assert items[0].ani_db_episode == "1"


def test_fetch_host_files_uses_nakama_token(monkeypatch) -> None:
    seen: dict = {}

    def fake_request_json(method, url, payload=None, **kwargs):
        seen["url"] = url
        seen["headers"] = kwargs.get("headers")
        return {"data": {"localFiles": [{"path": "/x.mkv", "name": "x.mkv", "mediaId": 1}]}}

    monkeypatch.setattr(nakama, "request_json", fake_request_json)
    files = nakama.fetch_host_files("http://host:43211/", "secret")
    assert seen["url"] == "http://host:43211/api/v1/nakama/host/anime/library/files"
    assert seen["headers"] == {"X-Seanime-Nakama-Token": "secret"}
    assert files[0]["path"] == "/x.mkv"


class FakeClient:
    def __init__(self) -> None:
        self.played: list = []

    def get_settings(self):
        return _settings()

    def anilist_collection(self):
        return {"lists": []}

    def nakama_play(self, path, media_id, anidb_episode=""):
        self.played.append((path, media_id, anidb_episode))


def test_run_plays_selected_item(monkeypatch) -> None:
    client = FakeClient()
    item = nakama.HostItem("Show - E01", "/host/show.mkv", 7, 1, "1")
    monkeypatch.setattr(nakama, "fetch_host_files",
                        lambda url, pw: [{"path": "/host/show.mkv", "name": "show.mkv",
                                          "mediaId": 7, "metadata": {"episode": 1, "aniDBEpisode": "1"}}])
    monkeypatch.setattr(nakama.shutil, "which", lambda name: "/usr/bin/fzf")
    monkeypatch.setattr(nakama.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(nakama, "choose", lambda items, fzf: item)

    code = nakama.run(argparse.Namespace(), client, _cfg())

    assert code == cli.EXIT_OK
    assert client.played == [("/host/show.mkv", 7, "1")]


def test_run_errors_without_config(monkeypatch) -> None:
    monkeypatch.setattr(nakama.sys.stdin, "isatty", lambda: True)
    assert nakama.run(argparse.Namespace(), FakeClient(), None) == cli.EXIT_ERROR


def test_run_errors_when_host_unreachable(monkeypatch) -> None:
    def boom(url, pw):
        raise HttpError(0, "nope", url)

    monkeypatch.setattr(nakama, "fetch_host_files", boom)
    # fetch_host_files wraps HttpError into SeanimeError; simulate the wrapped path
    monkeypatch.setattr(nakama, "fetch_host_files",
                        lambda url, pw: (_ for _ in ()).throw(nakama.SeanimeError("bad")))
    assert nakama.run(argparse.Namespace(), FakeClient(), _cfg()) == cli.EXIT_ERROR


def test_filter_unwatched_drops_watched_episodes() -> None:
    items = [
        nakama.HostItem("a - E01", "/p1", 7, 1, "1"),
        nakama.HostItem("a - E02", "/p2", 7, 2, "2"),
        nakama.HostItem("b - E01", "/p3", 8, 1, "1"),
        nakama.HostItem("c", "/p4", 9, None, None),
    ]
    kept = nakama.filter_unwatched(items, {7: 1, 8: 1})
    assert [i.path for i in kept] == ["/p2", "/p4"]


def test_run_skips_empty_library(monkeypatch) -> None:
    monkeypatch.setattr(nakama, "fetch_host_files", lambda url, pw: [])
    monkeypatch.setattr(nakama.sys.stdin, "isatty", lambda: True)
    assert nakama.run(argparse.Namespace(), FakeClient(), _cfg()) == cli.EXIT_SKIP
