"""Pick a downloaded episode with fzf and let the Seanime server play it.

`--watch` lists the video files under the library root that AniList has not
marked watched, picks one (fzf when installed, otherwise a numbered prompt),
and asks the Seanime server to play it with its configured media player. Seanime
tracks the playback itself and advances AniList progress, so the CLI only hands
over the file path.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .batch import entry_progress
from .config import EXIT_ERROR, EXIT_OK, EXIT_SKIP
from .net import HttpError
from .pick import VIDEO_EXTS, episode_of
from .seanime import Seanime, SeanimeError


@dataclass
class Item:
    label: str
    path: Path
    media_id: int | None
    episode: int | None
    total: int | None
    updated: float = 0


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
        resolved_dir = Path(dirpath).resolve()
        info: dict[str, Any] = {}
        for parent in (resolved_dir, *resolved_dir.parents):
            if parent in by_folder:
                info = by_folder[parent]
                break
        for name in files:
            if os.path.splitext(name)[1].lower() not in VIDEO_EXTS:
                continue
            path = resolved_dir / name
            number = episode_of(name)
            if number is not None and number <= int(info.get("progress") or 0):
                continue
            title = info.get("title") or resolved_dir.name
            label = f"{title} - E{number:02d}" if number else f"{title} - {name}"
            try:
                updated = path.stat().st_mtime
            except OSError:
                updated = 0
            items.append(Item(label, path, info.get("media_id"), number, info.get("total"), updated))
    return sorted(items, key=lambda i: (-i.updated, i.label.lower(), i.episode or 0,
                                        str(i.path).lower()))


def choose(items: Sequence[Any], *, fzf: str = "fzf") -> Any | None:
    """One item through fzf; None means the user cancelled."""
    if shutil.which(fzf) is None:
        raise RuntimeError(f"{fzf} is not on PATH")
    text = "".join(f"{item.label}\t{item.path}\n" for item in items)
    # fzf exits non-zero when the user cancels (Esc/Ctrl-C); that is not an error
    result = subprocess.run([fzf], input=text, capture_output=True, text=True)  # noqa: PLW1510
    if result.returncode != 0 or not result.stdout:
        return None
    selected = result.stdout.splitlines()[0].split("\t", 1)[-1].strip()
    return next((item for item in items if str(item.path) == selected), None)


def pick_by_number(items: Sequence[Any]) -> Any | None:
    """Fallback picker when fzf is not installed: numbered list + one prompt."""
    print("Pick an episode to play (number, 0 to cancel):")
    for index, item in enumerate(items, 1):
        print(f"  {index}. {item.label}")
    while True:
        try:
            answer = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        if answer in {"", "0", "q", "c", "quit", "cancel"}:
            return None
        if answer.isdigit() and 1 <= int(answer) <= len(items):
            return items[int(answer) - 1]
        print(f"error: choose 1-{len(items)} or 0 to cancel", file=sys.stderr)


def run(args: argparse.Namespace, client: Seanime) -> int:
    fzf = shutil.which("fzf")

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
        print('error: --watch needs an interactive terminal to pick an episode',
              file=sys.stderr)
        return EXIT_ERROR
    try:
        item = choose(items, fzf=fzf) if fzf else pick_by_number(items)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"error: selection failed: {exc}", file=sys.stderr)
        return EXIT_ERROR
    if item is None:
        print("Cancelled: nothing played")
        return EXIT_SKIP

    print(f"Playing : {item.path}")
    try:
        client.play(item.path.as_posix())
    except (SeanimeError, HttpError) as exc:
        print(f"error: could not play in Seanime: {exc}", file=sys.stderr)
        return EXIT_ERROR
    print("Watched : Seanime is playing it; progress is tracked there")
    return EXIT_OK