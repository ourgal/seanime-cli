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


# ------------------------------------------------------------- _search_one

def test_search_one_filters_to_acceptable() -> None:
    client = MagicMock()
    client.search_torrents.return_value = [
        {"name": "[Judas] Show - 01 (HEVC 1080p)", "infoHash": "aaa"},
        {"name": "[Bad] Show - 02 (x264 1080p)", "infoHash": "bbb"},
        {"name": "[Judas] Show - 01 (AV1 1080p)", "infoHash": "ccc"},
    ]
    media = {"title": {"romaji": "Show"}, "id": 1}

    items = stream._search_one(client, media, "Show", watched=0)

    assert len(items) == 2
    assert all("HEVC" in items[i].torrent["name"] or "AV1" in items[i].torrent["name"]
               for i in range(len(items)))


def test_search_one_dedupes() -> None:
    client = MagicMock()
    client.search_torrents.return_value = [
        {"name": "[Judas] Show - 01 (HEVC 1080p)", "infoHash": "aaa"},
        {"name": "[Judas] Show - 01 (HEVC 1080p)", "infoHash": "aaa"},
        {"name": "[DKB] Show - 02 (HEVC 1080p)", "infoHash": "bbb"},
    ]
    media = {"title": {"romaji": "Show"}, "id": 1}

    items = stream._search_one(client, media, "Show", watched=0)

    assert len(items) == 2


def test_search_one_skips_watched() -> None:
    client = MagicMock()
    client.search_torrents.return_value = [
        {"name": "[Judas] Show - 01 (HEVC 1080p)", "infoHash": "aaa"},
        {"name": "[Judas] Show - 02 (HEVC 1080p)", "infoHash": "bbb"},
        {"name": "[Judas] Show - 03 (HEVC 1080p)", "infoHash": "ccc"},
    ]
    media = {"title": {"romaji": "Show"}, "id": 1}

    items = stream._search_one(client, media, "Show", watched=2)

    assert len(items) == 1
    assert items[0].episode == 3


def test_search_one_search_error() -> None:
    client = MagicMock()
    client.search_torrents.side_effect = HttpError(500, "boom", "http://x")

    items = stream._search_one(client, {"title": {"romaji": "X"}}, "X", 0)

    assert items == []


# ---------------------------------------------------- discover_streamable

def test_discover_single_title() -> None:
    client = MagicMock()
    client.search_anime.return_value = [{
        "id": 7, "title": {"romaji": "Show"}, "format": "TV",
    }]
    client.anilist_collection.return_value = {"lists": []}
    client.search_torrents.return_value = [
        {"name": "[Judas] Show - 01 (HEVC 1080p)", "infoHash": "aaa"},
    ]

    items = stream.discover_streamable(client, "Show")

    assert len(items) == 1
    assert items[0].label.startswith("Show")


def test_discover_single_title_filters_watched() -> None:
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

    items = stream.discover_streamable(client, "Show")

    assert len(items) == 1
    assert items[0].episode == 3


def test_discover_all_watching() -> None:
    client = MagicMock()
    client.anilist_collection.return_value = {
        "lists": [{
            "status": "CURRENT",
            "entries": [
                {"mediaId": 1, "media": {"title": {"romaji": "Show A"}, "id": 1},
                 "listData": {"progress": 0}},
                {"mediaId": 2, "media": {"title": {"romaji": "Show B"}, "id": 2},
                 "listData": {"progress": 1}},
            ],
        }],
    }
    client.search_torrents.side_effect = [
        [{"name": "[Judas] Show A - 01 (HEVC 1080p)", "infoHash": "aaa"}],
        [{"name": "[Judas] Show B - 02 (HEVC 1080p)", "infoHash": "bbb"}],
    ]

    items = stream.discover_streamable(client)

    assert len(items) == 2
    labels = [i.label for i in items]
    assert any("Show A" in l for l in labels)
    assert any("Show B" in l for l in labels)


def test_discover_all_watching_filters_watched() -> None:
    client = MagicMock()
    client.anilist_collection.return_value = {
        "lists": [{
            "status": "CURRENT",
            "entries": [
                {"mediaId": 1, "media": {"title": {"romaji": "Show A"}, "id": 1},
                 "listData": {"progress": 2}},
            ],
        }],
    }
    client.search_torrents.return_value = [
        {"name": "[Judas] Show A - 01 (HEVC 1080p)", "infoHash": "aaa"},
        {"name": "[Judas] Show A - 02 (HEVC 1080p)", "infoHash": "bbb"},
        {"name": "[Judas] Show A - 03 (HEVC 1080p)", "infoHash": "ccc"},
    ]

    items = stream.discover_streamable(client)

    assert len(items) == 1
    assert items[0].episode == 3


def test_discover_no_watching() -> None:
    client = MagicMock()
    client.anilist_collection.return_value = {"lists": []}

    assert stream.discover_streamable(client) == []


def test_discover_anilist_error() -> None:
    client = MagicMock()
    client.anilist_collection.side_effect = HttpError(500, "boom", "http://x")

    assert stream.discover_streamable(client) == []


# --------------------------------------------------------------- choose

def test_choose_parses_fzf(monkeypatch) -> None:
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

    args = argparse.Namespace(stream=True, query=["Show"], lib=str(tmp_path),
                              pick=None, episodes=None)
    monkeypatch.setattr(stream.shutil, "which", lambda name: None)
    monkeypatch.setattr(stream.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(stream, "input", lambda prompt: "1", raising=False)
    monkeypatch.setattr(stream, "open_stream", lambda url: None)

    code = stream.run(args, client)
    assert code == cli.EXIT_OK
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

    args = argparse.Namespace(stream=True, query=[], lib=str(tmp_path),
                              pick=None, episodes=None)
    monkeypatch.setattr(stream.shutil, "which", lambda name: None)
    monkeypatch.setattr(stream.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(stream, "input", lambda prompt: "1", raising=False)
    monkeypatch.setattr(stream, "open_stream", lambda url: None)

    code = stream.run(args, client)
    assert code == cli.EXIT_OK
    client.stream.assert_called_once()


def test_run_no_torrents_returns_skip(monkeypatch, tmp_path) -> None:
    client = MagicMock()
    client.anilist_collection.return_value = {"lists": []}

    args = argparse.Namespace(stream=True, query=[], lib=str(tmp_path),
                              pick=None, episodes=None)

    assert stream.run(args, client) == cli.EXIT_SKIP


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

    args = argparse.Namespace(stream=True, query=["Show"], lib=str(tmp_path),
                              pick=None, episodes=None)
    monkeypatch.setattr(stream.shutil, "which", lambda name: None)
    monkeypatch.setattr(stream.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(stream, "input", lambda prompt: "1", raising=False)

    assert stream.run(args, client) == cli.EXIT_ERROR