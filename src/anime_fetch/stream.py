"""Stream the next unwatched episode of a series from a torrent.

`--stream` works like `--watch` but for streaming: it scans the AniList
Watching collection and lists each series that still has unwatched episodes.
After the user picks a series, its lowest unwatched episode is selected
automatically; Seanime auto-selects a torrent, opens its configured media
player, and tracks playback and AniList progress itself.

With a title argument, only that series is scanned.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import Any

from .batch import entry_media_id, entry_progress
from .config import EXIT_ERROR, EXIT_OK, EXIT_SKIP
from .media import aired_episode_count, base_title
from .net import HttpError
from .resolve import Ambiguous, resolve_media
from .seanime import Seanime, SeanimeError


@dataclass
class StreamItem:
    """A Watching series and the next episode to stream."""

    label: str
    media: dict[str, Any]
    episode: int
    title: str
    updated: int = 0


def _updated_at(entry: dict[str, Any] | None) -> int:
    """AniList entry update time (epoch seconds); 0 when absent."""
    if not isinstance(entry, dict):
        return 0
    value = entry.get("updatedAt")
    return value if isinstance(value, int) and value > 0 else 0


def available_episodes(media: dict[str, Any], watched: int) -> list[int]:
    """Episode numbers available to watch: ``watched+1`` through the aired count.

    A finished series uses ``media.episodes``; an ongoing one uses the aired
    count from ``nextAiringEpisode``. When neither is known, fall back to the
    next unwatched episode alone so the list is never empty.
    """
    # AniList's episodes is the planned total; aired count is the real ceiling.
    total = aired_episode_count(media)
    if not isinstance(total, int) or total <= 0:
        total = media.get("episodes")
    if not isinstance(total, int) or total <= 0:
        return [watched + 1]
    return list(range(watched + 1, total + 1))


def _series_item(
    media: dict[str, Any], title: str, watched: int, updated: int
) -> StreamItem | None:
    """One item per series, pointing at its lowest unwatched episode."""
    numbers = available_episodes(media, watched)
    if not numbers:
        return None
    return StreamItem(title, media, min(numbers), title, updated)


def list_series(client: Seanime, query: str | None = None) -> list[StreamItem]:
    """Watching series (or one title) with their next unwatched episode.

    Reads only the AniList collection; the server picks the torrent later.
    """
    if query:
        try:
            media = resolve_media(client, query, None)
        except (Ambiguous, SeanimeError, HttpError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return []
        romaji = (media.get("title") or {}).get("romaji") or query
        print(f"AniList  : {romaji}")
        watched = 0
        entry: dict[str, Any] | None = None
        try:
            anilist = client.anilist_collection()
            entry = Seanime.find_entry(anilist, media["id"])
            if entry is not None:
                watched = entry_progress(entry)
        except (SeanimeError, HttpError, TypeError):
            pass
        if watched:
            print(f"Progress : {watched} episode(s) already watched")
        item = _series_item(media, base_title(query), watched, _updated_at(entry))
        return [item] if item is not None else []

    try:
        anilist = client.anilist_collection()
    except (SeanimeError, HttpError) as exc:
        print(f"error: could not read the AniList collection: {exc}", file=sys.stderr)
        return []

    items: list[StreamItem] = []
    seen: set[Any] = set()
    for lst in anilist.get("lists") or []:
        if str((lst or {}).get("status") or "").upper() not in {"CURRENT", "WATCHING"}:
            continue
        for entry in (lst or {}).get("entries") or []:
            if not isinstance(entry, dict):
                continue
            media = entry.get("media") or {}
            if not isinstance(media, dict):
                continue
            mid = entry_media_id(entry)
            if mid is None or mid in seen:
                continue
            seen.add(mid)
            title = (media.get("title") or {}).get("romaji") or str(mid)
            item = _series_item(media, base_title(title), entry_progress(entry),
                                _updated_at(entry))
            if item is not None:
                items.append(item)
    return sorted(items, key=lambda i: (-i.updated, i.label.lower()))


def choose(items: list[Any], *, fzf: str = "fzf", key: str = "label") -> Any | None:
    """Pick one item via fzf; None means cancelled."""
    if shutil.which(fzf) is None:
        raise RuntimeError(f"{fzf} is not on PATH")
    text = "".join(f"{getattr(item, key)}\n" for item in items)
    result = subprocess.run([fzf], input=text, capture_output=True, text=True)  # noqa: PLW1510
    if result.returncode != 0 or not result.stdout:
        return None
    selected = result.stdout.splitlines()[0].strip()
    return next((item for item in items if getattr(item, key) == selected), None)


def pick_by_number(items: list[Any], prompt: str, *, key: str = "label") -> Any | None:
    """Fallback picker when fzf is not installed."""
    print(prompt)
    for index, item in enumerate(items, 1):
        print(f"  {index}. {getattr(item, key)}")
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


def _select(items: list[Any], prompt: str, *, key: str = "label") -> Any | None:
    """One pick through fzf when available, else a numbered prompt."""
    if not sys.stdin.isatty():
        print("error: --stream needs an interactive terminal to pick", file=sys.stderr)
        return None
    fzf = shutil.which("fzf")
    try:
        return choose(items, fzf=fzf, key=key) if fzf else pick_by_number(items, prompt, key=key)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"error: selection failed: {exc}", file=sys.stderr)
        return None


def run(args: argparse.Namespace, client: Seanime) -> int:
    query = " ".join(args.query).strip()
    if not query:
        print("Streaming: scanning AniList Watching list for series to stream")
    else:
        print(f"Streaming: searching {query}")

    items = list_series(client, query or None)
    if not items:
        print("Stream   : no series with unwatched episodes found")
        return EXIT_SKIP

    print(f"Stream   : {len(items)} series with unwatched episodes found")
    for item in items:
        print(f"  {item.label}")

    item = _select(items, "Pick a series to stream (number, 0 to cancel):")
    if item is None:
        print("Cancelled: nothing streamed")
        return EXIT_SKIP

    print(f"Streaming: {item.title} - E{item.episode:02d}")
    try:
        client.stream(item.media["id"], item.episode)
    except (SeanimeError, HttpError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR

    print("Watched  : Seanime is streaming it; progress is tracked there")
    return EXIT_OK
