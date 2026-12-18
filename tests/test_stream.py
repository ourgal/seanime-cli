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


def test_available_episodes_aired_count_caps_planned_total() -> None:
    media = {"episodes": 12, "nextAiringEpisode": {"episode": 11}}
    assert stream.available_episodes(media, watched=10) == []
    assert stream.available_episodes(media, watched=9) == [10]


def test_available_episodes_unknown_falls_back() -> None:
    assert stream.available_episodes({}, watched=4) == [5]


def test_available_episodes_empty_when_caught_up() -> None:
    assert stream.available_episodes({"episodes": 5}, watched=5) == []


# ---------------------------------------------------------------- list_series


def test_list_single_title() -> None:
    client = MagicMock()
    client.search_anime.return_value = [{
        "id": 7, "title": {"romaji": "Show"}, "format": "TV",
    }]
    client.anilist_collection.return_value = {"lists": []}

    items = stream.list_series(client, "Show")

    assert len(items) == 1
    assert items[0].label == "Show"
    assert items[0].episode == 1


def test_list_single_title_picks_lowest_unwatched() -> None:
    client = MagicMock()
    client.search_anime.return_value = [{
        "id": 7, "title": {"romaji": "Show"}, "format": "TV", "episodes": 5,
    }]
    client.anilist_collection.return_value = {
        "lists": [{"entries": [{"mediaId": 7, "listData": {"progress": 2}}]}]
    }

    items = stream.list_series(client, "Show")

    assert [i.episode for i in items] == [3]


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

    items = stream.list_series(client)

    assert [i.label for i in items] == ["Show A", "Show B"]
    assert [i.episode for i in items] == [1, 2]


def test_list_all_watching_picks_lowest_unwatched() -> None:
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

    items = stream.list_series(client)

    assert [i.episode for i in items] == [3]


def test_list_caught_up_series_skipped() -> None:
    client = MagicMock()
    client.anilist_collection.return_value = {
        "lists": [{
            "status": "CURRENT",
            "entries": [
                {"mediaId": 1, "media": {"title": {"romaji": "Done"}, "id": 1,
                 "episodes": 5}, "listData": {"progress": 5}},
                {"mediaId": 2, "media": {"title": {"romaji": "Show"}, "id": 2,
                 "episodes": 5}, "listData": {"progress": 2}},
            ],
        }],
    }

    items = stream.list_series(client)

    assert [i.label for i in items] == ["Show"]
    assert [i.episode for i in items] == [3]


def test_list_series_excludes_caught_up_to_airing() -> None:
    client = MagicMock()
    client.anilist_collection.return_value = {
        "lists": [{
            "status": "CURRENT",
            "entries": [
                {"mediaId": 1, "media": {"title": {"romaji": "CaughtUp"}, "id": 1,
                 "episodes": 12, "nextAiringEpisode": {"episode": 11}},
                 "listData": {"progress": 10}},
                {"mediaId": 2, "media": {"title": {"romaji": "NextUp"}, "id": 2,
                 "episodes": 12, "nextAiringEpisode": {"episode": 11}},
                 "listData": {"progress": 9}},
            ],
        }],
    }

    assert [i.label for i in stream.list_series(client)] == ["NextUp"]


def test_list_series_sorted_by_newest_update() -> None:
    client = MagicMock()
    client.anilist_collection.return_value = {
        "lists": [{
            "status": "CURRENT",
            "entries": [
                {"mediaId": 1, "media": {"title": {"romaji": "Old"}, "id": 1,
                 "episodes": 5}, "listData": {"progress": 0}, "updatedAt": 100},
                {"mediaId": 2, "media": {"title": {"romaji": "New"}, "id": 2,
                 "episodes": 5}, "listData": {"progress": 0}, "updatedAt": 300},
                {"mediaId": 3, "media": {"title": {"romaji": "Mid"}, "id": 3,
                 "episodes": 5}, "listData": {"progress": 0}, "updatedAt": 200},
            ],
        }],
    }

    assert [i.label for i in stream.list_series(client)] == ["New", "Mid", "Old"]


def test_list_no_watching() -> None:
    client = MagicMock()
    client.anilist_collection.return_value = {"lists": []}

    assert stream.list_series(client) == []


def test_list_anilist_error() -> None:
    client = MagicMock()
    client.anilist_collection.side_effect = HttpError(500, "boom", "http://x")

    assert stream.list_series(client) == []


# --------------------------------------------------------------- choose

def test_choose_parses_fzf(monkeypatch) -> None:
    item = stream.StreamItem("Show - E01", {}, 1, "Show")
    seen: dict = {}

    def fake_run(cmd, **kwargs):
        seen["input"] = kwargs["input"]
        return subprocess.CompletedProcess(cmd, 0, stdout="Show - E01\n")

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
    assert stream.choose([stream.StreamItem("x", {}, 1, "x")]) is None


def test_choose_requires_fzf(monkeypatch) -> None:
    monkeypatch.setattr(stream.shutil, "which", lambda name: None)
    with __import__("pytest").raises(RuntimeError, match="not on PATH"):
        stream.choose([stream.StreamItem("x", {}, 1, "x")])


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

    args = _stream_args(["Show"], tmp_path)
    monkeypatch.setattr(stream.shutil, "which", lambda name: None)
    monkeypatch.setattr(stream.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(stream, "input", lambda prompt: "1", raising=False)

    code = stream.run(args, client)
    assert code == cli.EXIT_OK
    client.stream.assert_called_once_with(7, 1)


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

    args = _stream_args([], tmp_path)
    monkeypatch.setattr(stream.shutil, "which", lambda name: None)
    monkeypatch.setattr(stream.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(stream, "input", lambda prompt: "1", raising=False)

    code = stream.run(args, client)
    assert code == cli.EXIT_OK
    client.stream.assert_called_once_with(7, 1)


def test_run_picks_series_then_lowest_unwatched(monkeypatch, tmp_path) -> None:
    client = MagicMock()
    client.anilist_collection.return_value = {
        "lists": [{
            "status": "CURRENT",
            "entries": [
                {"mediaId": 7, "media": {"title": {"romaji": "Show A"}, "id": 7,
                 "episodes": 12}, "listData": {"progress": 0}},
                {"mediaId": 8, "media": {"title": {"romaji": "Show B"}, "id": 8,
                 "episodes": 12}, "listData": {"progress": 3}},
            ],
        }],
    }

    args = _stream_args([], tmp_path)
    monkeypatch.setattr(stream.shutil, "which", lambda name: None)
    monkeypatch.setattr(stream.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(stream, "input", lambda prompt: "2", raising=False)

    code = stream.run(args, client)
    assert code == cli.EXIT_OK
    client.stream.assert_called_once_with(8, 4)


def test_run_streams_lowest_unwatched_for_title(monkeypatch, tmp_path) -> None:
    client = MagicMock()
    client.search_anime.return_value = [{
        "id": 7, "title": {"romaji": "Show"}, "format": "TV", "episodes": 5,
    }]
    client.anilist_collection.return_value = {
        "lists": [{"entries": [{"mediaId": 7, "listData": {"progress": 2}}]}]
    }

    args = _stream_args(["Show"], tmp_path)
    monkeypatch.setattr(stream.shutil, "which", lambda name: None)
    monkeypatch.setattr(stream.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(stream, "input", lambda prompt: "1", raising=False)

    code = stream.run(args, client)
    assert code == cli.EXIT_OK
    client.stream.assert_called_once_with(7, 3)


def test_run_no_episodes_returns_skip(monkeypatch, tmp_path) -> None:
    client = MagicMock()
    client.anilist_collection.return_value = {"lists": []}

    args = _stream_args([], tmp_path)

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
    client.stream.side_effect = HttpError(500, "boom", "http://x")

    args = _stream_args(["Show"], tmp_path)
    monkeypatch.setattr(stream.shutil, "which", lambda name: None)
    monkeypatch.setattr(stream.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(stream, "input", lambda prompt: "1", raising=False)

    assert stream.run(args, client) == cli.EXIT_ERROR
