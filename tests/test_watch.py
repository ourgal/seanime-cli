"""Offline tests for the fzf -> Seanime-server playback workflow."""

from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path

import pytest

from anime_fetch import cli, watch
from anime_fetch.net import HttpError


def test_parser_watch_defaults() -> None:
    args = cli.build_parser().parse_args(["--watch"])
    assert args.watch
    assert not cli.build_parser().parse_args([]).watch


def test_discover_maps_videos_to_seanime_entries(tmp_path: Path) -> None:
    folder = tmp_path / "Show"
    folder.mkdir()
    (folder / "[G] Show - 01.mkv").write_bytes(b"x")
    (folder / "[G] Show - 02.MP4").write_bytes(b"x")
    (folder / "poster.jpg").write_bytes(b"x")
    by_folder = {folder.resolve(): {"media_id": 7, "title": "Show", "total": 12}}

    items = watch.discover(tmp_path, by_folder)

    assert len(items) == 2
    assert [item.episode for item in items] == [1, 2]
    assert all(item.media_id == 7 and item.total == 12 for item in items)
    assert all(item.label.startswith("Show - E") for item in items)


def test_discover_keeps_unindexed_video(tmp_path: Path) -> None:
    folder = tmp_path / "Other"
    folder.mkdir()
    (folder / "Other - 03.mkv").write_bytes(b"x")

    items = watch.discover(tmp_path, {})

    assert len(items) == 1
    assert items[0].media_id is None
    assert items[0].episode == 3
    assert items[0].label.startswith("Other")


def test_discover_missing_root_is_empty(tmp_path: Path) -> None:
    assert watch.discover(tmp_path / "missing", {}) == []


def test_discover_filters_watched_episodes(tmp_path: Path) -> None:
    folder = tmp_path / "Show"
    folder.mkdir()
    for number in (1, 2, 3):
        (folder / f"[G] Show - {number:02d}.mkv").write_bytes(b"x")
    by_folder = {folder.resolve(): {"media_id": 7, "title": "Show", "total": 12,
                                    "progress": 2}}

    items = watch.discover(tmp_path, by_folder)

    assert [item.episode for item in items] == [3]


def test_discover_sorts_newest_episode_first(tmp_path: Path) -> None:
    folder = tmp_path / "Show"
    folder.mkdir()
    first = folder / "[G] Show - 01.mkv"
    second = folder / "[G] Show - 02.mkv"
    first.write_bytes(b"x")
    second.write_bytes(b"x")
    os.utime(first, (1000, 1000))
    os.utime(second, (2000, 2000))

    items = watch.discover(tmp_path, {folder.resolve(): {"title": "Show"}})

    assert [item.episode for item in items] == [2, 1]


def test_choose_parses_fzf_selection(monkeypatch, tmp_path: Path) -> None:
    item = watch.Item("Show - E01", tmp_path / "show.mkv", 7, 1, 12)
    seen: dict = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        seen["input"] = kwargs["input"]
        return subprocess.CompletedProcess(cmd, 0, stdout=f"Show - E01\t{item.path}\n")

    monkeypatch.setattr(watch.shutil, "which", lambda name: "/usr/bin/fzf")
    monkeypatch.setattr(watch.subprocess, "run", fake_run)

    assert watch.choose([item]) == item
    assert seen["cmd"] == ["fzf"]
    assert "Show - E01" in seen["input"]


def test_choose_cancelled_returns_none(monkeypatch, tmp_path: Path) -> None:
    item = watch.Item("Show - E01", tmp_path / "show.mkv", 7, 1, 12)
    monkeypatch.setattr(watch.shutil, "which", lambda name: "/usr/bin/fzf")
    monkeypatch.setattr(
        watch.subprocess, "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 130, stdout=""),
    )
    assert watch.choose([item]) is None


def test_choose_requires_fzf(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(watch.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="not on PATH"):
        watch.choose([watch.Item("x", tmp_path / "x.mkv", 1, 1, 1)])


def test_pick_by_number_selects(monkeypatch, tmp_path: Path) -> None:
    first = watch.Item("Show - E01", tmp_path / "one.mkv", 7, 1, 12)
    second = watch.Item("Show - E02", tmp_path / "two.mkv", 7, 2, 12)
    monkeypatch.setattr(watch, "input", lambda prompt: "2", raising=False)

    assert watch.pick_by_number([first, second]) is second


def test_pick_by_number_invalid_then_valid(monkeypatch, tmp_path: Path) -> None:
    item = watch.Item("Show - E01", tmp_path / "one.mkv", 7, 1, 12)
    answers = iter(["9", "1"])
    monkeypatch.setattr(watch, "input", lambda prompt: next(answers), raising=False)

    assert watch.pick_by_number([item]) is item


def test_pick_by_number_cancel_on_zero(monkeypatch, tmp_path: Path) -> None:
    item = watch.Item("Show - E01", tmp_path / "one.mkv", 7, 1, 12)
    monkeypatch.setattr(watch, "input", lambda prompt: "0", raising=False)

    assert watch.pick_by_number([item]) is None


def test_pick_by_number_eof_cancels(monkeypatch, tmp_path: Path) -> None:
    item = watch.Item("Show - E01", tmp_path / "one.mkv", 7, 1, 12)

    def raise_eof(prompt: str) -> str:
        raise EOFError

    monkeypatch.setattr(watch, "input", raise_eof, raising=False)
    assert watch.pick_by_number([item]) is None


def test_run_uses_number_picker_without_fzf(monkeypatch, tmp_path: Path) -> None:
    client = FakeClient()
    item = watch.Item("Show - E01", tmp_path / "show.mkv", 7, 1, 12)
    args = argparse.Namespace(watch=True, lib=str(tmp_path))
    monkeypatch.setattr(watch.shutil, "which", lambda name: None)
    monkeypatch.setattr(watch, "entries_by_folder", lambda client: {})
    monkeypatch.setattr(watch, "discover", lambda root, by_folder: [item])
    monkeypatch.setattr(watch.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(watch, "input", lambda prompt: "1", raising=False)

    code = watch.run(args, client)

    assert code == cli.EXIT_OK
    assert client.played == [item.path.as_posix()]


class FakeClient:
    def __init__(self) -> None:
        self.played: list = []

    def collection(self):
        return {"lists": []}

    def play(self, filepath: str) -> None:
        self.played.append(filepath)


def test_run_plays_selected_episode(monkeypatch, tmp_path: Path) -> None:
    client = FakeClient()
    item = watch.Item("Show - E01", tmp_path / "show.mkv", 7, 1, 12)
    args = argparse.Namespace(watch=True, lib=str(tmp_path))
    monkeypatch.setattr(watch.shutil, "which", lambda name: "/usr/bin/fzf")
    monkeypatch.setattr(watch, "entries_by_folder", lambda client: {})
    monkeypatch.setattr(watch, "discover", lambda root, by_folder: [item])
    monkeypatch.setattr(watch.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(watch, "choose", lambda items, fzf: item)

    code = watch.run(args, client)

    assert code == cli.EXIT_OK
    assert client.played == [item.path.as_posix()]


def test_run_plays_unindexed_file(monkeypatch, tmp_path: Path) -> None:
    client = FakeClient()
    item = watch.Item("Other - 03.mkv", tmp_path / "other.mkv", None, 3, None)
    args = argparse.Namespace(watch=True, lib=str(tmp_path))
    monkeypatch.setattr(watch.shutil, "which", lambda name: "/usr/bin/fzf")
    monkeypatch.setattr(watch, "entries_by_folder", lambda client: {})
    monkeypatch.setattr(watch, "discover", lambda root, by_folder: [item])
    monkeypatch.setattr(watch.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(watch, "choose", lambda items, fzf: item)

    assert watch.run(args, client) == cli.EXIT_OK
    assert client.played


def test_run_reports_play_error(monkeypatch, tmp_path: Path) -> None:
    item = watch.Item("Show - E01", tmp_path / "show.mkv", 7, 1, 12)
    args = argparse.Namespace(watch=True, lib=str(tmp_path))

    class BrokenPlay:
        def collection(self):
            return {"lists": []}

        def play(self, filepath: str) -> None:
            raise HttpError(400, "bad", "http://x")

    monkeypatch.setattr(watch.shutil, "which", lambda name: "/usr/bin/fzf")
    monkeypatch.setattr(watch, "entries_by_folder", lambda client: {})
    monkeypatch.setattr(watch, "discover", lambda root, by_folder: [item])
    monkeypatch.setattr(watch.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(watch, "choose", lambda items, fzf: item)

    assert watch.run(args, BrokenPlay()) == cli.EXIT_ERROR


def test_run_skips_empty_library(monkeypatch, tmp_path: Path) -> None:
    args = argparse.Namespace(watch=True, lib=str(tmp_path))
    monkeypatch.setattr(watch.shutil, "which", lambda name: "/usr/bin/fzf")
    monkeypatch.setattr(watch, "entries_by_folder", lambda client: {})
    assert watch.run(args, FakeClient()) == cli.EXIT_SKIP