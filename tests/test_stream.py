"""Offline tests for the --stream torrent streaming workflow."""

from __future__ import annotations

import argparse
import subprocess
from unittest.mock import MagicMock

from anime_fetch import cli, stream
from anime_fetch.net import HttpError

# ---------------------------------------------------------------- parsers

def test_parser_stream() -> None:
    args = cli.build_parser().parse_args(["--stream"])
    assert args.stream
    assert not cli.build_parser().parse_args([]).stream


# ----------------------------------------------------------- gather_torrents

def test_gather_torrents_filters_to_acceptable(tmp_path) -> None:
    client = MagicMock()
    client.search_torrents.return_value = [
        {"name": "[Judas] Show - 01 (HEVC 1080p)", "infoHash": "aaa", "seeders": 10},
        {"name": "[Bad] Show - 02 (x264 1080p)", "infoHash": "bbb", "seeders": 5},
        {"name": "[Judas] Show - 01 (AV1 1080p)", "infoHash": "ccc", "seeders": 8},
    ]
    media = {"title": {"romaji": "Show"}, "id": 1}

    items = stream.gather_torrents(client, media, "Show")

    assert len(items) == 2
    assert all("HEVC" in items[i].torrent["name"] or "AV1" in items[i].torrent["name"]
               for i in range(len(items)))


def test_gather_torrents_dedupes(tmp_path) -> None:
    client = MagicMock()
    client.search_torrents.return_value = [
        {"name": "[Judas] Show - 01 (HEVC 1080p)", "infoHash": "aaa"},
        {"name": "[Judas] Show - 01 (HEVC 1080p)", "infoHash": "aaa"},
        {"name": "[DKB] Show - 02 (HEVC 1080p)", "infoHash": "bbb"},
    ]
    media = {"title": {"romaji": "Show"}, "id": 1}

    items = stream.gather_torrents(client, media, "Show")

    assert len(items) == 2


def test_gather_torrents_episode_filter(tmp_path) -> None:
    client = MagicMock()
    client.search_torrents.return_value = [
        {"name": "[Judas] Show - 01 (HEVC 1080p)", "infoHash": "aaa"},
        {"name": "[Judas] Show - 02 (HEVC 1080p)", "infoHash": "bbb"},
        {"name": "[Judas] Show - 03 (HEVC 1080p)", "infoHash": "ccc"},
    ]
    media = {"title": {"romaji": "Show"}, "id": 1}

    items = stream.gather_torrents(client, media, "Show", episode=2)

    assert len(items) == 1
    assert items[0].episode == 2


def test_gather_torrents_skips_watched(tmp_path) -> None:
    client = MagicMock()
    client.search_torrents.return_value = [
        {"name": "[Judas] Show - 01 (HEVC 1080p)", "infoHash": "aaa"},
        {"name": "[Judas] Show - 02 (HEVC 1080p)", "infoHash": "bbb"},
        {"name": "[Judas] Show - 03 (HEVC 1080p)", "infoHash": "ccc"},
    ]
    media = {"title": {"romaji": "Show"}, "id": 1}

    items = stream.gather_torrents(client, media, "Show", watched=2)

    assert len(items) == 1
    assert items[0].episode == 3


def test_gather_torrents_search_error(tmp_path) -> None:
    client = MagicMock()
    client.search_torrents.side_effect = HttpError(500, "boom", "http://x")

    items = stream.gather_torrents(client, {"title": {"romaji": "X"}}, "X")

    assert items == []


# --------------------------------------------------------------- choose

def test_choose_parses_fzf(monkeypatch, tmp_path) -> None:
    item = stream.TorrentItem("Show - E01", {"name": "x"}, 1)
    seen: dict = {}

    def fake_run(cmd, **kwargs):
        seen["input"] = kwargs["input"]
        return subprocess.CompletedProcess(cmd, 0, stdout="Show - E01\tx\n")

    monkeypatch.setattr(stream.shutil, "which", lambda name: "/usr/bin/fzf")
    monkeypatch.setattr(stream.subprocess, "run", fake_run)

    assert stream.choose([item]) == item
    assert "Show - E01" in seen["input"]


def test_choose_cancelled_returns_none(monkeypatch) -> None:
    monkeypatch.setattr(stream.shutil, "which", lambda name: "/usr/bin/fzf")
    monkeypatch.setattr(
        stream.subprocess, "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 130, stdout=""),
    )
    assert stream.choose([stream.TorrentItem("x", {}, 1)]) is None


def test_choose_requires_fzf(monkeypatch) -> None:
    monkeypatch.setattr(stream.shutil, "which", lambda name: None)
    with __import__("pytest").raises(RuntimeError, match="not on PATH"):
        stream.choose([stream.TorrentItem("x", {}, 1)])


# -------------------------------------------------------- pick_by_number

def test_pick_by_number_selects(monkeypatch) -> None:
    first = stream.TorrentItem("Show - E01", {"name": "a"}, 1)
    second = stream.TorrentItem("Show - E02", {"name": "b"}, 2)
    monkeypatch.setattr(stream, "input", lambda prompt: "2", raising=False)
    assert stream.pick_by_number([first, second]) is second


def test_pick_by_number_cancel(monkeypatch) -> None:
    monkeypatch.setattr(stream, "input", lambda prompt: "0", raising=False)
    assert stream.pick_by_number([stream.TorrentItem("x", {}, 1)]) is None


# ------------------------------------------------------------------- run

def test_run_resolves_and_streams(monkeypatch, tmp_path) -> None:
    client = MagicMock()
    client.search_anime.return_value = [{
        "id": 7, "title": {"romaji": "Show"}, "format": "TV",
    }]
    client.search_torrents.return_value = [
        {"name": "[Judas] Show - 01 (HEVC 1080p)", "infoHash": "aaa"},
    ]
    client.stream.return_value = {"streamUrl": "http://localhost:12345/stream"}

    args = argparse.Namespace(stream=True, query=["Show"], lib=str(tmp_path),
                              pick=None, episodes=None)
    monkeypatch.setattr(stream.shutil, "which", lambda name: None)
    monkeypatch.setattr(stream.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(stream, "input", lambda prompt: "1", raising=False)
    monkeypatch.setattr(stream, "open_stream", lambda url: None)

    code = stream.run(args, client)
    assert code == cli.EXIT_OK
    client.stream.assert_called_once()


def test_run_filters_watched_episodes(monkeypatch, tmp_path, capsys) -> None:
    client = MagicMock()
    client.search_anime.return_value = [{
        "id": 7, "title": {"romaji": "Show"}, "format": "TV",
    }]
    client.anilist_collection.return_value = {
        "lists": [{"entries": [{"mediaId": 7, "listData": {"progress": 2}}]}]
    }
    client.search_torrents.return_value = [
        {"name": "[Judas] Show - 01 (HEVC 1080p)", "infoHash": "aaa"},
        {"name": "[Judas] Show - 02 (HEVC 1080p)", "infoHash": "bbb"},
        {"name": "[Judas] Show - 03 (HEVC 1080p)", "infoHash": "ccc"},
    ]
    client.stream.return_value = {"streamUrl": "http://localhost:12345/stream"}

    args = argparse.Namespace(stream=True, query=["Show"], lib=str(tmp_path),
                              pick=None, episodes=None)
    monkeypatch.setattr(stream.shutil, "which", lambda name: None)
    monkeypatch.setattr(stream.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(stream, "input", lambda prompt: "1", raising=False)
    monkeypatch.setattr(stream, "open_stream", lambda url: None)

    code = stream.run(args, client)
    assert code == cli.EXIT_OK
    streamed_name = client.stream.call_args[0][0]["name"]
    assert "03" in streamed_name


def test_run_no_torrents_returns_skip(monkeypatch, tmp_path) -> None:
    client = MagicMock()
    client.search_anime.return_value = [{
        "id": 7, "title": {"romaji": "Show"}, "format": "TV",
    }]
    client.search_torrents.return_value = []

    args = argparse.Namespace(stream=True, query=["Show"], lib=str(tmp_path),
                              pick=None, episodes=None)
    monkeypatch.setattr(stream.shutil, "which", lambda name: None)

    assert stream.run(args, client) == cli.EXIT_SKIP


def test_run_stream_error(monkeypatch, tmp_path) -> None:
    client = MagicMock()
    client.search_anime.return_value = [{
        "id": 7, "title": {"romaji": "Show"}, "format": "TV",
    }]
    client.search_torrents.return_value = [
        {"name": "[Judas] Show - 01 (HEVC 1080p)", "infoHash": "aaa"},
    ]
    client.stream.side_effect = HttpError(500, "boom", "http://x")

    args = argparse.Namespace(stream=True, query=["Show"], lib=str(tmp_path),
                              pick=None, episodes=None)
    monkeypatch.setattr(stream.shutil, "which", lambda name: None)
    monkeypatch.setattr(stream.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(stream, "input", lambda prompt: "1", raising=False)

    assert stream.run(args, client) == cli.EXIT_ERROR


def test_run_empty_title_from_clipboard(monkeypatch, tmp_path) -> None:
    client = MagicMock()
    monkeypatch.setattr(stream, "clipboard_text", lambda: None)

    args = argparse.Namespace(stream=True, query=[], lib=str(tmp_path),
                              pick=None, episodes=None)
    assert stream.run(args, client) == cli.EXIT_ERROR