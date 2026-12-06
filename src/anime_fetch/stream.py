"""Stream an anime episode from a torrent without downloading it.

`--stream` works like `--watch` but for streaming: it scans the AniList
Watching collection, searches torrents for each series' unwatched episodes,
lists every streamable release, lets the user pick one (fzf or numbered),
and opens the stream URL in the default browser. Seanime tracks playback
and advances AniList progress itself.

With a title argument, only that series is scanned.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from .batch import entry_media_id, entry_progress
from .config import EXIT_ERROR, EXIT_OK, EXIT_SKIP
from .media import base_title, titles_of
from .net import HttpError
from .pick import acceptable_release, episode_of
from .resolve import Ambiguous, resolve_media
from .seanime import Seanime, SeanimeError


@dataclass
class TorrentItem:
    label: str
    torrent: dict[str, Any]
    episode: int | None


def _search_one(
    client: Seanime,
    media: dict[str, Any],
    query: str,
    watched: int,
) -> list[TorrentItem]:
    """Search torrents for one series and filter to unwatched HEVC/AV1 releases."""
    titles = titles_of(media)[:3]
    title = titles[0] if titles else query
    found: dict[str, dict[str, Any]] = {}
    try:
        torrents = client.search_torrents(media, query, batch=True)
    except (SeanimeError, HttpError):
        return []
    for torrent in torrents:
        name = torrent.get("name") or ""
        if not acceptable_release(name):
            continue
        key = (torrent.get("infoHash") or name).lower()
        found.setdefault(key, torrent)
    items: list[TorrentItem] = []
    for torrent in found.values():
        name = torrent.get("name") or ""
        number = episode_of(name)
        if number is not None and number <= watched:
            continue
        label = f"{title} - E{number:02d}" if number else f"{title} - {name[:50]}"
        items.append(TorrentItem(label, torrent, number))
    return items


def discover_streamable(
    client: Seanime,
    query: str | None = None,
    *,
    episodes: int | None = None,
) -> list[TorrentItem]:
    """Every streamable HEVC/AV1 release across Watching series (or one title).

    When *query* is given, only that series is searched. Otherwise the AniList
    Watching collection is scanned and torrents are fetched concurrently.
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
        try:
            anilist = client.anilist_collection()
            entry = Seanime.find_entry(anilist, media["id"])
            if entry is not None:
                watched = entry_progress(entry)
        except (SeanimeError, HttpError, TypeError):
            pass
        if watched:
            print(f"Progress : {watched} episode(s) already watched")
        items = _search_one(client, media, base_title(query), watched)
        if episodes is not None:
            items = [i for i in items if i.episode == episodes]
        return items

    try:
        anilist = client.anilist_collection()
    except (SeanimeError, HttpError) as exc:
        print(f"error: could not read the AniList collection: {exc}", file=sys.stderr)
        return []

    entries: list[dict[str, Any]] = []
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
            entries.append(entry)

    if not entries:
        return []

    def search(entry: dict[str, Any]) -> list[TorrentItem]:
        media = entry.get("media") or {}
        title = (media.get("title") or {}).get("romaji") or str(entry_media_id(entry))
        watched = entry_progress(entry)
        return _search_one(client, media, base_title(title), watched)

    all_items: list[TorrentItem] = []
    with ThreadPoolExecutor(max_workers=min(4, len(entries))) as pool:
        for items in pool.map(search, entries):
            all_items.extend(items)

    if episodes is not None:
        all_items = [i for i in all_items if i.episode == episodes]
    return sorted(all_items, key=lambda i: (i.label.lower(), i.episode or 0))


def choose(items: list[TorrentItem], *, fzf: str = "fzf") -> TorrentItem | None:
    """Pick one torrent via fzf; None means cancelled."""
    if shutil.which(fzf) is None:
        raise RuntimeError(f"{fzf} is not on PATH")
    text = "".join(f"{item.label}\t{item.torrent.get('name', '')}\n" for item in items)
    result = subprocess.run([fzf], input=text, capture_output=True, text=True)  # noqa: PLW1510
    if result.returncode != 0 or not result.stdout:
        return None
    selected = result.stdout.splitlines()[0].split("\t", 1)[0].strip()
    return next((item for item in items if item.label == selected), None)


def pick_by_number(items: list[TorrentItem]) -> TorrentItem | None:
    """Fallback picker when fzf is not installed."""
    print("Pick a release to stream (number, 0 to cancel):")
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


def open_stream(url: str) -> None:
    """Open the stream URL in the default browser."""
    webbrowser.open(url)


def run(args: argparse.Namespace, client: Seanime) -> int:
    query = " ".join(args.query).strip()
    if not query:
        print("Streaming: scanning AniList Watching list for streamable episodes")
    else:
        print(f"Streaming: searching {query}")

    items = discover_streamable(client, query or None, episodes=args.episodes)
    if not items:
        print("Stream   : no acceptable HEVC/AV1 release found")
        return EXIT_SKIP

    print(f"Stream   : {len(items)} release(s) found")
    for item in items:
        print(f"  {item.label}")

    if not sys.stdin.isatty():
        print("error: --stream needs an interactive terminal to pick a release",
              file=sys.stderr)
        return EXIT_ERROR

    fzf = shutil.which("fzf")
    try:
        item = choose(items, fzf=fzf) if fzf else pick_by_number(items)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"error: selection failed: {exc}", file=sys.stderr)
        return EXIT_ERROR
    if item is None:
        print("Cancelled: nothing streamed")
        return EXIT_SKIP

    print(f"Streaming: {item.label}")
    try:
        result = client.stream(item.torrent)
    except (SeanimeError, HttpError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR

    url = result.get("streamUrl", "")
    print(f"URL      : {url}")
    open_stream(url)
    print("Watched  : Seanime is streaming it; progress is tracked there")
    return EXIT_OK