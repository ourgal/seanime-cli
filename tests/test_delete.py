"""Offline tests for the --delete-watched workflow."""

from __future__ import annotations

import argparse
from pathlib import Path

from anime_fetch import cli, delete
from anime_fetch.net import HttpError

# ---------------------------------------------------------------- parsers

def test_parser_delete_watched() -> None:
    args = cli.build_parser().parse_args(["--delete-watched"])
    assert args.delete_watched
    assert not cli.build_parser().parse_args([]).delete_watched


# ------------------------------------------------------------- build_index

def test_build_index_maps_shared_path(monkeypatch, tmp_path: Path) -> None:
    class FakeClient:
        def collection(self):
            return {
                "lists": [{
                    "entries": [{
                        "mediaId": 7,
                        "media": {
                            "title": {"romaji": "Show", "english": "Show"},
                            "episodes": 12,
                        },
                        "libraryData": {"sharedPath": str(tmp_path / "Show")},
                        "listData": {"progress": 3},
                    }],
                }],
            }

        def anilist_collection(self):
            return {"lists": []}

    by_folder = delete.build_index(FakeClient())
    folder = (tmp_path / "Show").resolve()
    assert folder in by_folder
    assert by_folder[folder]["media_id"] == 7
    assert by_folder[folder]["title"] == "Show"
    assert by_folder[folder]["total"] == 12
    # AniList has no entry for this mediaId → falls back to library's own progress
    assert by_folder[folder]["progress"] == 3


def test_build_index_anilist_progress_overrides(monkeypatch, tmp_path: Path) -> None:
    class FakeClient:
        def collection(self):
            return {
                "lists": [{
                    "entries": [{
                        "mediaId": 7,
                        "media": {"title": {"romaji": "Show"}, "episodes": 12},
                        "libraryData": {"sharedPath": str(tmp_path)},
                        "listData": {"progress": 2},
                    }],
                }],
            }

        def anilist_collection(self):
            return {
                "lists": [{
                    "entries": [{
                        "mediaId": 7,
                        "progress": 5,
                    }],
                }],
            }

    by_folder = delete.build_index(FakeClient())
    assert by_folder[tmp_path.resolve()]["progress"] == 5


def test_build_index_skips_entries_without_shared_path(tmp_path: Path) -> None:
    class FakeClient:
        def collection(self):
            return {
                "lists": [{
                    "entries": [{
                        "mediaId": 7,
                        "libraryData": {},
                    }],
                }],
            }

        def anilist_collection(self):
            return {"lists": []}

    assert delete.build_index(FakeClient()) == {}


# ------------------------------------------------------------ find_watched

def test_find_watched_returns_watched_files(tmp_path: Path) -> None:
    folder = tmp_path / "Show"
    folder.mkdir()
    (folder / "[G] Show - 01.mkv").write_bytes(b"x" * 100)
    (folder / "[G] Show - 02.mkv").write_bytes(b"x" * 200)
    (folder / "[G] Show - 03.mkv").write_bytes(b"x" * 300)
    by_folder = {folder.resolve(): {"media_id": 7, "title": "Show", "total": 12, "progress": 2}}

    items = delete.find_watched(tmp_path, by_folder)

    assert len(items) == 2
    assert [item["episode"] for item in items] == [1, 2]
    assert items[0]["size"] == 100
    assert items[1]["size"] == 200


def test_find_watched_skips_unwatched(tmp_path: Path) -> None:
    folder = tmp_path / "Show"
    folder.mkdir()
    (folder / "[G] Show - 01.mkv").write_bytes(b"x")
    (folder / "[G] Show - 02.mkv").write_bytes(b"x")
    by_folder = {folder.resolve(): {"progress": 1, "title": "Show"}}

    items = delete.find_watched(tmp_path, by_folder)
    assert [item["episode"] for item in items] == [1]


def test_find_watched_skips_non_video_files(tmp_path: Path) -> None:
    folder = tmp_path / "Show"
    folder.mkdir()
    (folder / "[G] Show - 01.mkv").write_bytes(b"x")
    (folder / "poster.jpg").write_bytes(b"x")
    (folder / "[G] Show - 02.srt").write_bytes(b"x")
    by_folder = {folder.resolve(): {"progress": 12, "title": "Show"}}

    items = delete.find_watched(tmp_path, by_folder)
    assert len(items) == 1
    assert items[0]["episode"] == 1


def test_find_watched_missing_root_is_empty(tmp_path: Path) -> None:
    assert delete.find_watched(tmp_path / "missing", {}) == []


def test_find_watched_unindexed_folder(tmp_path: Path) -> None:
    folder = tmp_path / "Unknown"
    folder.mkdir()
    (folder / "Unknown - 01.mkv").write_bytes(b"x")
    # No entry in by_folder → progress defaults to 0 → nothing watched
    items = delete.find_watched(tmp_path, {})
    assert items == []


# --------------------------------------------------------------------- run

class FakeClient:
    def __init__(self, collection=None, anilist=None) -> None:
        self._collection = collection or {"lists": []}
        self._anilist = anilist or {"lists": []}
        self.deleted: list[str] = []

    def collection(self):
        return self._collection

    def anilist_collection(self):
        return self._anilist


def test_run_dry_run_deletes_nothing(tmp_path: Path, monkeypatch) -> None:
    folder = tmp_path / "Show"
    folder.mkdir()
    ep1 = folder / "[G] Show - 01.mkv"
    ep1.write_bytes(b"x" * 100)
    ep2 = folder / "[G] Show - 02.mkv"
    ep2.write_bytes(b"x" * 200)

    client = FakeClient()
    args = argparse.Namespace(delete_watched=True, lib=str(tmp_path), dry_run=True, yes=False)
    monkeypatch.setattr(delete, "build_index", lambda c: {
        folder.resolve(): {"progress": 2, "title": "Show", "total": 12, "media_id": 7}
    })

    code = delete.run(args, client)
    assert code == cli.EXIT_OK
    assert ep1.exists()
    assert ep2.exists()


def test_run_deletes_confirmed(tmp_path: Path, monkeypatch) -> None:
    folder = tmp_path / "Show"
    folder.mkdir()
    ep1 = folder / "[G] Show - 01.mkv"
    ep1.write_bytes(b"x" * 100)
    ep2 = folder / "[G] Show - 02.mkv"
    ep2.write_bytes(b"x" * 200)

    client = FakeClient()
    args = argparse.Namespace(delete_watched=True, lib=str(tmp_path), dry_run=False, yes=True)
    monkeypatch.setattr(delete, "build_index", lambda c: {
        folder.resolve(): {"progress": 2, "title": "Show", "total": 12, "media_id": 7}
    })

    code = delete.run(args, client)
    assert code == cli.EXIT_OK
    assert not ep1.exists()
    assert not ep2.exists()


def test_run_cancelled_keeps_files(tmp_path: Path, monkeypatch) -> None:
    folder = tmp_path / "Show"
    folder.mkdir()
    ep1 = folder / "[G] Show - 01.mkv"
    ep1.write_bytes(b"x")

    client = FakeClient()
    args = argparse.Namespace(delete_watched=True, lib=str(tmp_path), dry_run=False, yes=False)
    monkeypatch.setattr(delete, "build_index", lambda c: {
        folder.resolve(): {"progress": 1, "title": "Show", "total": 12, "media_id": 7}
    })
    monkeypatch.setattr(delete, "confirm", lambda q: False)

    code = delete.run(args, client)
    assert code == cli.EXIT_SKIP
    assert ep1.exists()


def test_run_no_watched_returns_skip(tmp_path: Path, monkeypatch) -> None:
    client = FakeClient()
    args = argparse.Namespace(delete_watched=True, lib=str(tmp_path), dry_run=False, yes=True)
    monkeypatch.setattr(delete, "build_index", lambda c: {})

    assert delete.run(args, client) == cli.EXIT_SKIP


def test_run_reports_library_error(tmp_path: Path, monkeypatch) -> None:
    class BrokenClient:
        def collection(self):
            raise HttpError(500, "boom", "http://x")

        def anilist_collection(self):
            raise HttpError(500, "boom", "http://x")

    args = argparse.Namespace(delete_watched=True, lib=str(tmp_path), dry_run=False, yes=True)
    assert delete.run(args, BrokenClient()) == cli.EXIT_ERROR


def test_run_delete_failure_returns_error(tmp_path: Path, monkeypatch) -> None:
    folder = tmp_path / "Show"
    folder.mkdir()
    ep1 = folder / "[G] Show - 01.mkv"
    ep1.write_bytes(b"x" * 100)

    def broken_unlink(self, *args, **kwargs):
        raise OSError("permission denied")

    monkeypatch.setattr(Path, "unlink", broken_unlink)

    args = argparse.Namespace(delete_watched=True, lib=str(tmp_path), dry_run=False, yes=True)
    client = FakeClient()
    monkeypatch.setattr(delete, "build_index", lambda c: {
        folder.resolve(): {"progress": 1, "title": "Show", "total": 12, "media_id": 7}
    })

    code = delete.run(args, client)
    assert code == cli.EXIT_ERROR