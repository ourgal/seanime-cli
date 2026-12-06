"""Offline tests for the fzf -> mpv -> Seanime watched-state workflow."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

import pytest

from anime_fetch import cli, seanime, watch
from anime_fetch.net import HttpError


def test_parser_watch_defaults() -> None:
    args = cli.build_parser().parse_args(["--watch"])
    assert args.watch
    assert args.watch_threshold == 80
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


def test_update_progress_sends_episode_payload() -> None:
    client = seanime.Seanime()
    calls: list = []
    client._post = lambda path, payload, **kw: calls.append((path, payload))  # type: ignore[method-assign]

    client.update_progress(7, 3, 12)

    assert calls == [
        ("/library/anime-entry/update-progress",
         {"mediaId": 7, "episodeNumber": 3, "totalEpisodes": 12})
    ]


def test_update_progress_wraps_http_error() -> None:
    client = seanime.Seanime()

    def boom(*_args, **_kwargs):
        raise HttpError(400, "bad", "http://x")

    client._post = boom  # type: ignore[method-assign]
    with pytest.raises(seanime.SeanimeError, match="could not update progress"):
        client.update_progress(7, 1, 12)


def test_update_continuity_sends_position_payload() -> None:
    client = seanime.Seanime()
    calls: list = []
    client._patch = lambda path, payload, **kw: calls.append((path, payload))  # type: ignore[method-assign]

    client.update_continuity(7, 3, 720.0, 1440.0, "C:/videos/show.mkv")

    assert calls == [
        ("/continuity/item",
         {"options": {
             "currentTime": 720.0, "duration": 1440.0, "mediaId": 7,
             "episodeNumber": 3, "filepath": "C:/videos/show.mkv",
             "kind": "external_player",
         }})
    ]


def test_update_continuity_wraps_http_error() -> None:
    client = seanime.Seanime()

    def boom(*_args, **_kwargs):
        raise HttpError(400, "bad", "http://x")

    client._patch = boom  # type: ignore[method-assign]
    with pytest.raises(seanime.SeanimeError, match="could not save playback position"):
        client.update_continuity(7, 1, 10.0, 1440.0, "C:/videos/show.mkv")


class FakeProc:
    def __init__(self, polls: int) -> None:
        self.remaining = polls
        self.terminated = False

    def poll(self):
        self.remaining -= 1
        return None if self.remaining >= 0 else 0

    def terminate(self) -> None:
        self.terminated = True

    def wait(self, timeout=None) -> int:
        return 0


class FakeConn:
    """Returns mpv property values from ``readings`` (property -> values)."""

    def __init__(self, readings: dict[str, list[float | None]]) -> None:
        self._iters = {k: iter(v) for k, v in readings.items()}
        self._pending = None

    def write(self, data: bytes) -> None:
        msg = json.loads(data)
        self._pending = msg["command"][1]

    def readline(self) -> bytes:
        if self._pending is None:
            return b""
        value = next(self._iters.get(self._pending, iter([])), None)
        if value is None:
            return b""
        return (json.dumps({"request_id": 1, "error": "success", "data": value}) + "\n").encode()

    def close(self) -> None:
        pass


@pytest.mark.parametrize(
    ("readings", "expected"),
    [
        ({"percent-pos": [10.0, 79.0, 85.0, 99.0],
          "time-pos": [120.0, 950.0, 1020.0, 1200.0],
          "duration": [1440.0, 1440.0, 1440.0, 1440.0]}, True),
        ({"percent-pos": [10.0, 20.0, 30.0, 40.0],
          "time-pos": [120.0, 240.0, 360.0, 480.0],
          "duration": [1440.0, 1440.0, 1440.0, 1440.0]}, False),
    ],
)
def test_play_and_track_marks_once_at_threshold(monkeypatch, tmp_path: Path,
                                                 readings, expected) -> None:
    item = watch.Item("Show - E01", tmp_path / "show.mkv", 7, 1, 12)
    marked: list = []
    reported: list = []
    monkeypatch.setattr(watch, "_ipc_address", lambda name: "fake-ipc")
    monkeypatch.setattr(watch, "_connect", lambda address: FakeConn(readings))
    monkeypatch.setattr(watch.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(watch.subprocess, "Popen", lambda *a, **k: FakeProc(4))

    result = watch.play_and_track(
        item, 80, lambda chosen: marked.append(chosen) or True,
        mpv="mpv", report=lambda it, t, d: reported.append((it, t, d)) or True,
    )

    assert result is expected
    assert len(marked) == (1 if expected else 0)
    if not expected:
        assert reported and reported[-1][1] > 0
    else:
        assert not reported


def test_play_and_track_reports_partial_position(monkeypatch, tmp_path: Path) -> None:
    item = watch.Item("Show - E01", tmp_path / "show.mkv", 7, 1, 12)
    marked: list = []
    reported: list = []
    monkeypatch.setattr(watch, "_ipc_address", lambda name: "fake-ipc")
    monkeypatch.setattr(
        watch, "_connect", lambda address: FakeConn({
            "percent-pos": [10.0, 50.0, 60.0],
            "time-pos": [120.0, 600.0, 720.0],
            "duration": [1440.0, 1440.0, 1440.0],
        }),
    )
    monkeypatch.setattr(watch.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(watch.subprocess, "Popen", lambda *a, **k: FakeProc(2))

    result = watch.play_and_track(
        item, 80, lambda chosen: marked.append(chosen) or True,
        mpv="mpv", report=lambda it, t, d: reported.append((it, t, d)) or True,
    )

    assert result is False
    assert marked == []
    assert reported == [(item, 600.0, 1440.0)]


def test_play_and_track_skips_report_without_position(monkeypatch, tmp_path: Path) -> None:
    item = watch.Item("Show - E01", tmp_path / "show.mkv", 7, 1, 12)
    reported: list = []
    monkeypatch.setattr(watch, "_ipc_address", lambda name: "fake-ipc")
    monkeypatch.setattr(
        watch, "_connect", lambda address: FakeConn({
            "percent-pos": [0.0, 0.0],
            "time-pos": [0.0, 0.0],
            "duration": [1440.0, 1440.0],
        }),
    )
    monkeypatch.setattr(watch.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(watch.subprocess, "Popen", lambda *a, **k: FakeProc(1))

    result = watch.play_and_track(
        item, 80, lambda chosen: True,
        mpv="mpv", report=lambda it, t, d: reported.append((it, t, d)) or True,
    )

    assert result is False
    assert reported == []


class FakeClient:
    def __init__(self) -> None:
        self.updated: list = []

    def collection(self):
        return {"lists": []}

    def update_progress(self, media_id, episode, total):
        self.updated.append((media_id, episode, total))


def test_run_marks_watched_episode(monkeypatch, tmp_path: Path) -> None:
    client = FakeClient()
    item = watch.Item("Show - E01", tmp_path / "show.mkv", 7, 1, 12)
    args = argparse.Namespace(watch=True, watch_threshold=80, lib=str(tmp_path))
    monkeypatch.setattr(watch.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(watch, "entries_by_folder", lambda client: {})
    monkeypatch.setattr(watch, "discover", lambda root, by_folder: [item])
    monkeypatch.setattr(watch.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(watch, "choose", lambda items, fzf: item)
    monkeypatch.setattr(
        watch, "play_and_track",
        lambda item, threshold, mark, mpv, report=None: mark(item),
    )

    code = watch.run(args, client)

    assert code == cli.EXIT_OK
    assert client.updated == [(7, 1, 12)]


def test_run_unknown_total_does_not_complete(monkeypatch, tmp_path: Path) -> None:
    """Ongoing series (AniList episodes=null) must not be marked Completed."""
    client = FakeClient()
    item = watch.Item("Show - E01", tmp_path / "show.mkv", 7, 1, None)
    args = argparse.Namespace(watch=True, watch_threshold=80, lib=str(tmp_path))
    monkeypatch.setattr(watch.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(watch, "entries_by_folder", lambda client: {})
    monkeypatch.setattr(watch, "discover", lambda root, by_folder: [item])
    monkeypatch.setattr(watch.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(watch, "choose", lambda items, fzf: item)
    monkeypatch.setattr(
        watch, "play_and_track",
        lambda item, threshold, mark, mpv, report=None: mark(item),
    )

    code = watch.run(args, client)

    assert code == cli.EXIT_OK
    assert client.updated == [(7, 1, -1)]


def test_run_rejects_bad_threshold(monkeypatch, tmp_path: Path) -> None:
    args = argparse.Namespace(watch=True, watch_threshold=0, lib=str(tmp_path))
    monkeypatch.setattr(watch.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert watch.run(args, FakeClient()) == cli.EXIT_ERROR


def test_run_skips_empty_library(monkeypatch, tmp_path: Path) -> None:
    args = argparse.Namespace(watch=True, watch_threshold=80, lib=str(tmp_path))
    monkeypatch.setattr(watch.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(watch, "entries_by_folder", lambda client: {})
    assert watch.run(args, FakeClient()) == cli.EXIT_SKIP
