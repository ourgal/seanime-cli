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


# ------------------------------------------------------- available_episodes

def test_available_episodes_finished() -> None:
    assert stream.available_episodes({"episodes": 12}, watched=3) == [4, 5, 6, 7, 8, 9, 10, 11, 12]


def test_available_episodes_ongoing() -> None:
    media = {"nextAiringEpisode": {"episode": 6}}
    assert stream.available_episodes(media, watched=2) == [3, 4, 5]


def test_available_episodes_unknown_falls_back() -> None:
    assert stream.available_episodes({}, watched=4) == [5]


def test_available_episodes_empty_when_caught_up() -> None:
    assert stream.available_episodes({"episodes": 5}, watched=5) == []


# --------------------------------------------------------------- list_episodes

def test_list_single_title() -> None:
    client = MagicMock()
    client.search_anime.return_value = [{
        "id": 7, "title": {"romaji": "Show"}, "format": "TV",
    }]
    client.anilist_collection.return_value = {"lists": []}

    items = stream.list_episodes(client, "Show")

    assert len(items) == 1
    assert items[0].label.startswith("Show")
    assert items[0].episode == 1


def test_list_single_title_filters_watched() -> None:
    client = MagicMock()
    client.search_anime.return_value = [{
        "id": 7, "title": {"romaji": "Show"}, "format": "TV", "episodes": 5,
    }]
    client.anilist_collection.return_value = {
        "lists": [{"entries": [{"mediaId": 7, "listData": {"progress": 2}}]}]
    }

    items = stream.list_episodes(client, "Show")

    assert [i.episode for i in items] == [3, 4, 5]


def test_list_all_watching() -> None:
    client = MagicMock()
    client.anilist_collection.return_value = {
        "lists": [{
            "status": "CURRENT",
            "entries": [
                {"mediaId": 1, "media": {"title": {"romaji": "Show A"}, "id": 1,
                 "episodes": 12}, "listData": {"progress": 0}},
                {"mediaId": 2, "media": {"title": {"romaji": "Show B"}, "id": 2,
                 "episodes": 12}, "listData": {"progress": 1}},
            ],
        }],
    }

    items = stream.list_episodes(client)

    assert len(items) == 23  # 12 for A + 11 for B (B already watched ep 1)
    labels = [i.label for i in items]
    assert any("Show A" in l for l in labels)
    assert any("Show B" in l for l in labels)


def test_list_all_watching_filters_watched() -> None:
    client = MagicMock()
    client.anilist_collection.return_value = {
        "lists": [{
            "status": "CURRENT",
            "entries": [
                {"mediaId": 1, "media": {"title": {"romaji": "Show A"}, "id": 1,
                 "episodes": 5}, "listData": {"progress": 2}},
            ],
        }],
    }

    items = stream.list_episodes(client)

    assert [i.episode for i in items] == [3, 4, 5]


def test_list_episodes_filter() -> None:
    client = MagicMock()
    client.search_anime.return_value = [{
        "id": 7, "title": {"romaji": "Show"}, "format": "TV", "episodes": 5,
    }]
    client.anilist_collection.return_value = {"lists": []}

    items = stream.list_episodes(client, "Show", episodes=3)

    assert [i.episode for i in items] == [3]


def test_list_no_watching() -> None:
    client = MagicMock()
    client.anilist_collection.return_value = {"lists": []}

    assert stream.list_episodes(client) == []


def test_list_anilist_error() -> None:
    client = MagicMock()
    client.anilist_collection.side_effect = HttpError(500, "boom", "http://x")

    assert stream.list_episodes(client) == []


# ------------------------------------------------------------- search_episode

def test_search_episode_filters_to_acceptable() -> None:
    client = MagicMock()
    client.search_torrents.return_value = [
        {"name": "[Judas] Show - 01 (HEVC 1080p)", "infoHash": "aaa"},
        {"name": "[Bad] Show - 01 (x264 1080p)", "infoHash": "bbb"},
        {"name": "[Judas] Show - 01 (AV1 1080p)", "infoHash": "ccc"},
    ]
    item = stream.StreamItem("Show - E01", {"title": {"romaji": "Show"}, "id": 1}, 1, "Show")

    releases = stream.search_episode(client, item)

    assert len(releases) == 2
    assert all("HEVC" in r.torrent["name"] or "AV1" in r.torrent["name"]
               for r in releases)


def test_search_episode_dedupes() -> None:
    client = MagicMock()
    client.search_torrents.return_value = [
        {"name": "[Judas] Show - 01 (HEVC 1080p)", "infoHash": "aaa"},
        {"name": "[Judas] Show - 01 (HEVC 1080p)", "infoHash": "aaa"},
        {"name": "[DKB] Show - 01 (HEVC 1080p)", "infoHash": "bbb"},
    ]
    item = stream.StreamItem("Show - E01", {"title": {"romaji": "Show"}, "id": 1}, 1, "Show")

    assert len(stream.search_episode(client, item)) == 2


def test_search_episode_search_error() -> None:
    client = MagicMock()
    client.search_torrents.side_effect = HttpError(500, "boom", "http://x")
    item = stream.StreamItem("X - E01", {"title": {"romaji": "X"}, "id": 1}, 1, "X")

    assert stream.search_episode(client, item) == []


# --------------------------------------------------------------- choose

def test_choose_parses_fzf(monkeypatch) -> None:
    item = stream.TorrentItem("Show - E01 - x", {"name": "x"}, 1)
    seen: dict = {}

    def fake_run(cmd, **kwargs):
        seen["input"] = kwargs["input"]
        return subprocess.CompletedProcess(cmd, 0, stdout="Show - E01 - x\n")

    monkeypatch.setattr(stream.shutil, "which", lambda name: "/usr/bin/fzf")
    monkeypatch.setattr(stream.subprocess, "run", fake_run)

    assert stream.choose([item]) == item
    assert "Show - E01 - x" in seen["input"]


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
    first = stream.StreamItem("Show - E01", {}, 1, "Show")
    second = stream.StreamItem("Show - E02", {}, 2, "Show")
    monkeypatch.setattr(stream, "input", lambda prompt: "2", raising=False)
    assert stream.pick_by_number([first, second], "Pick:") is second


def test_pick_by_number_cancel(monkeypatch) -> None:
    monkeypatch.setattr(stream, "input", lambda prompt: "0", raising=False)
    assert stream.pick_by_number([stream.StreamItem("x", {}, 1, "x")], "Pick:") is None


# ------------------------------------------------------------------- run

def _stream_args(query: list[str], tmp_path) -> argparse.Namespace:
    return argparse.Namespace(stream=True, query=query, lib=str(tmp_path),
                              pick=None, episodes=None)


def test_run_streams_single_title(monkeypatch, tmp_path) -> None:
    client = MagicMock()
    client.search_anime.return_value = [{
        "id": 7, "title": {"romaji": "Show"}, "format": "TV",
    }]
    client.anilist_collection.return_value = {"lists": []}
    client.search_torrents.return_value = [
        {"name": "[Judas] Show - 01 (HEVC 1080p)", "infoHash": "aaa"},
    ]
    client.stream.return_value = {"streamUrl": "http://localhost:12345/stream"}

    args = _stream_args(["Show"], tmp_path)
    monkeypatch.setattr(stream.shutil, "which", lambda name: None)
    monkeypatch.setattr(stream.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(stream, "input", lambda prompt: "1", raising=False)
    monkeypatch.setattr(stream, "open_stream", lambda url: None)

    code = stream.run(args, client)
    assert code == cli.EXIT_OK
    client.search_torrents.assert_called_once()
    client.stream.assert_called_once()


def test_run_streams_all_watching(monkeypatch, tmp_path) -> None:
    client = MagicMock()
    client.anilist_collection.return_value = {
        "lists": [{
            "status": "CURRENT",
            "entries": [
                {"mediaId": 7, "media": {"title": {"romaji": "Show"}, "id": 7},
                 "listData": {"progress": 0}},
            ],
        }],
    }
    client.search_torrents.return_value = [
        {"name": "[Judas] Show - 01 (HEVC 1080p)", "infoHash": "aaa"},
    ]
    client.stream.return_value = {"streamUrl": "http://localhost:12345/stream"}

    args = _stream_args([], tmp_path)
    monkeypatch.setattr(stream.shutil, "which", lambda name: None)
    monkeypatch.setattr(stream.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(stream, "input", lambda prompt: "1", raising=False)
    monkeypatch.setattr(stream, "open_stream", lambda url: None)

    code = stream.run(args, client)
    assert code == cli.EXIT_OK
    client.search_torrents.assert_called_once()
    client.stream.assert_called_once()


def test_run_no_episodes_returns_skip(monkeypatch, tmp_path) -> None:
    client = MagicMock()
    client.anilist_collection.return_value = {"lists": []}

    args = _stream_args([], tmp_path)

    assert stream.run(args, client) == cli.EXIT_SKIP
    client.search_torrents.assert_not_called()


def test_run_no_releases_returns_skip(monkeypatch, tmp_path) -> None:
    client = MagicMock()
    client.anilist_collection.return_value = {
        "lists": [{
            "status": "CURRENT",
            "entries": [
                {"mediaId": 7, "media": {"title": {"romaji": "Show"}, "id": 7},
                 "listData": {"progress": 0}},
            ],
        }],
    }
    client.search_torrents.return_value = []

    args = _stream_args([], tmp_path)
    monkeypatch.setattr(stream.shutil, "which", lambda name: None)
    monkeypatch.setattr(stream.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(stream, "input", lambda prompt: "1", raising=False)

    assert stream.run(args, client) == cli.EXIT_SKIP
    client.stream.assert_not_called()


def test_run_stream_error(monkeypatch, tmp_path) -> None:
    client = MagicMock()
    client.search_anime.return_value = [{
        "id": 7, "title": {"romaji": "Show"}, "format": "TV",
    }]
    client.anilist_collection.return_value = {
        "lists": [{
            "status": "CURRENT",
            "entries": [
                {"mediaId": 7, "media": {"title": {"romaji": "Show"}, "id": 7},
                 "listData": {"progress": 0}},
            ],
        }],
    }
    client.search_torrents.return_value = [
        {"name": "[Judas] Show - 01 (HEVC 1080p)", "infoHash": "aaa"},
    ]
    client.stream.side_effect = HttpError(500, "boom", "http://x")

    args = _stream_args(["Show"], tmp_path)
    monkeypatch.setattr(stream.shutil, "which", lambda name: None)
    monkeypatch.setattr(stream.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(stream, "input", lambda prompt: "1", raising=False)

    assert stream.run(args, client) == cli.EXIT_ERROR
