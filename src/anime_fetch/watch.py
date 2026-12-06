"""Play a downloaded episode with mpv and sync Seanime's watched progress.

`--watch` lists the video files under the library root that AniList has not
marked watched, lets fzf pick one, plays it with mpv, and once playback passes
--watch-threshold advances that episode's AniList progress through Seanime's
library update-progress endpoint. Files Seanime has not indexed are still
playable; only the progress write is skipped for them.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .batch import entry_progress
from .config import EXIT_ERROR, EXIT_OK, EXIT_SKIP
from .net import HttpError
from .pick import VIDEO_EXTS, episode_of
from .seanime import Seanime, SeanimeError

_WIN_PIPE = "\\\\.\\pipe\\"


@dataclass
class Item:
    label: str
    path: Path
    media_id: int | None
    episode: int | None
    total: int | None


def entries_by_folder(client: Seanime) -> dict[Path, dict[str, Any]]:
    """Map each library folder to the Seanime entry that owns it."""
    collection = client.collection()
    by_folder: dict[Path, dict[str, Any]] = {}
    for lst in collection.get("lists") or []:
        for entry in lst.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            shared = (entry.get("libraryData") or {}).get("sharedPath")
            if not isinstance(shared, str) or not shared:
                continue
            media = entry.get("media") or {}
            if not isinstance(media, dict):
                media = {}
            title = media.get("title") or {}
            if not isinstance(title, dict):
                title = {}
            name = title.get("romaji") or title.get("english") or Path(shared).name
            by_folder[Path(shared).resolve()] = {
                "media_id": entry.get("mediaId") or media.get("id"),
                "title": name,
                "total": media.get("episodes"),
                "progress": entry_progress(entry),
            }
    return by_folder


def discover(root: Path, by_folder: dict[Path, dict[str, Any]]) -> list[Item]:
    """Every unwatched video under ``root``, labelled with its Seanime title when known."""
    items: list[Item] = []
    if not root.is_dir():
        return items
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            if Path(name).suffix.lower() not in VIDEO_EXTS:
                continue
            path = (Path(dirpath) / name).resolve()
            info: dict[str, Any] = {}
            for parent in (path.parent, *path.parent.parents):
                if parent in by_folder:
                    info = by_folder[parent]
                    break
            number = episode_of(name)
            if number is not None and number <= int(info.get("progress") or 0):
                continue
            title = info.get("title") or path.parent.name
            label = f"{title} - E{number:02d}" if number else f"{title} - {name}"
            items.append(Item(label, path, info.get("media_id"), number, info.get("total")))
    return sorted(items, key=lambda i: (i.label.lower(), i.episode or 0, str(i.path).lower()))


def choose(items: list[Item], *, fzf: str = "fzf") -> Item | None:
    """One item through fzf; None means the user cancelled."""
    if shutil.which(fzf) is None:
        raise RuntimeError(f"{fzf} is not on PATH")
    text = "".join(f"{item.label}\t{item.path}\n" for item in items)
    result = subprocess.run([fzf], input=text, capture_output=True, text=True)
    if result.returncode != 0 or not result.stdout:
        return None
    selected = result.stdout.splitlines()[0].split("\t", 1)[-1].strip()
    return next((item for item in items if str(item.path) == selected), None)


def _ipc_address(name: str) -> str:
    if sys.platform == "win32":
        return _WIN_PIPE + name
    return os.path.join(tempfile.gettempdir(), name + ".sock")


def _connect(address: str, *, timeout: float = 10.0):
    """Open mpv's JSON IPC connection (named pipe on Windows, socket elsewhere)."""
    deadline = time.monotonic() + timeout
    if sys.platform == "win32":
        while time.monotonic() < deadline:
            try:
                return open(address, "r+b", buffering=0)
            except OSError:
                time.sleep(0.1)
    else:
        while time.monotonic() < deadline:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                sock.connect(address)
                return sock.makefile("rwb", buffering=0)
            except OSError:
                sock.close()
                time.sleep(0.1)
    raise RuntimeError("could not connect to mpv's IPC socket")


def _property(conn, name: str, request_id: int = 1) -> Any:
    try:
        conn.write((json.dumps({"command": ["get_property", name],
                                "request_id": request_id}) + "\n").encode())
    except OSError:
        return None
    while True:
        line = conn.readline()
        if not line:
            return None
        try:
            message = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            continue
        if message.get("request_id") == request_id:
            return message.get("data")


def play_and_track(
    item: Item, threshold: int, mark: Callable[[Item], bool],
    *, mpv: str, report: Callable[[Item, float, float], bool] | None = None,
) -> bool:
    """Play ``item``; call ``mark`` once when playback passes ``threshold``.

    If playback stops before the threshold, ``report(item, seconds, duration)``
    is called with the last position so the partial progress is not lost.
    """
    name = "animefetch" + uuid.uuid4().hex
    address = _ipc_address(name)
    proc = subprocess.Popen(
        [mpv, "--input-ipc-server=" + name, str(item.path)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    attempted = False
    last_time = 0.0
    last_duration = 0.0
    try:
        conn = _connect(address)
        try:
            while proc.poll() is None:
                percent = _property(conn, "percent-pos")
                pos = _property(conn, "time-pos")
                dur = _property(conn, "duration")
                if isinstance(pos, (int, float)) and pos > last_time:
                    last_time = float(pos)
                if isinstance(dur, (int, float)) and dur > last_duration:
                    last_duration = float(dur)
                if isinstance(percent, (int, float)) and percent >= threshold and not attempted:
                    attempted = True
                    print(f"Watched : {percent:.0f}% reached")
                    mark(item)
                time.sleep(1.0)
        finally:
            conn.close()
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        if sys.platform != "win32":
            try:
                os.unlink(address)
            except OSError:
                pass
    if not attempted and report is not None and last_time > 0 and last_duration > 0:
        report(item, last_time, last_duration)
    return attempted


def run(args: argparse.Namespace, client: Seanime) -> int:
    threshold = args.watch_threshold
    if not 1 <= threshold <= 100:
        print("error: --watch-threshold must be between 1 and 100", file=sys.stderr)
        return EXIT_ERROR
    fzf, mpv = shutil.which("fzf"), shutil.which("mpv")
    if fzf is None or mpv is None:
        missing = [n for n, path in (("fzf", fzf), ("mpv", mpv)) if path is None]
        print(f"error: {' and '.join(missing)} not found on PATH", file=sys.stderr)
        return EXIT_ERROR

    try:
        by_folder = entries_by_folder(client)
    except (SeanimeError, HttpError) as exc:
        print(f"warning: could not read Seanime library: {exc}", file=sys.stderr)
        by_folder = {}
    root = Path(args.lib)
    items = discover(root, by_folder)
    if not items:
        print(f"Library: no videos under {root}")
        return EXIT_SKIP
    print(f"Library: {len(items)} video(s) under {root}")

    if not sys.stdin.isatty():
        print('error: --watch needs an interactive terminal for fzf', file=sys.stderr)
        return EXIT_ERROR
    try:
        item = choose(items, fzf=fzf)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"error: fzf failed: {exc}", file=sys.stderr)
        return EXIT_ERROR
    if item is None:
        print("Cancelled: nothing played")
        return EXIT_SKIP

    def mark(selected: Item) -> bool:
        if selected.media_id is None or selected.episode is None:
            print("Watched : no Seanime entry/episode for this file; progress not updated")
            return False
        # AniList reports episodes=null for ongoing series; passing the episode
        # as the total would make the endpoint treat it as the last episode and
        # mark the whole series Completed. -1 is Seanime's "unknown total"
        # sentinel (see its playback manager), so it advances without completing.
        total = selected.total if isinstance(selected.total, int) and selected.total > 0 else -1
        try:
            client.update_progress(int(selected.media_id), selected.episode, total)
        except (SeanimeError, HttpError) as exc:
            print(f"error: could not update Seanime progress: {exc}", file=sys.stderr)
            return False
        print(f"Watched : {selected.label} -> Seanime progress {selected.episode}")
        return True

    def report_position(selected: Item, current_time: float, duration: float) -> bool:
        if selected.media_id is None or selected.episode is None:
            return False
        try:
            client.update_continuity(
                int(selected.media_id), selected.episode,
                current_time, duration, selected.path.as_posix(),
            )
        except (SeanimeError, HttpError) as exc:
            print(f"warning: could not save playback position: {exc}", file=sys.stderr)
            return False
        print(f"Position: {selected.label} -> saved {current_time:.0f}s / {duration:.0f}s in Seanime")
        return True

    print(f"Playing : {item.path}")
    play_and_track(item, threshold, mark, mpv=mpv, report=report_position)
    return EXIT_OK
