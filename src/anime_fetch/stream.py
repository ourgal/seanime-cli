"""Stream an anime episode from a torrent without downloading it.

`--stream` works like `--watch` but for streaming: it scans the AniList
Watching collection and lists each series' unwatched episodes (fast, no
torrent search). After the user picks a series and episode, it searches
torrents for that episode, lists every streamable release, lets the user
pick one, and opens the stream URL in the default browser. Seanime tracks
playback and advances AniList progress itself.

With a title argument, only that series is scanned. The torrent search is
deferred until a series and episode are chosen, so `--stream` returns the
episode list quickly instead of searching every Watching series upfront.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import webbrowser
from dataclasses import dataclass
from typing import Any

from .batch import entry_media_id, entry_progress
from .config import EXIT_ERROR, EXIT_OK, EXIT_SKIP
from .media import aired_episode_count, base_title
from .net import HttpError
from .pick import acceptable_release
from .resolve import Ambiguous, resolve_media
from .seanime import Seanime, SeanimeError


@dataclass
class StreamItem:
    """One unwatched episode of a Watching series, listed before any search."""

    label: str
    media: dict[str, Any]
    episode: int
    title: str


@dataclass
class TorrentItem:
    label: str
    torrent: dict[str, Any]
    episode: int | None


def available_episodes(media: dict[str, Any], watched: int) -> list[int]:
    """Episode numbers available to watch: ``watched+1`` through the aired count.

    A finished series uses ``media.episodes``; an ongoing one uses the aired
    count from ``nextAiringEpisode``. When neither is known, fall back to the
    next unwatched episode alone so the list is never empty.
    """
    total = media.get("episodes")
    if not isinstance(total, int) or total <= 0:
        total = aired_episode_count(media)
    if not isinstance(total, int) or total <= 0:
        return [watched + 1]
    return list(range(watched + 1, total + 1))


def _episodes_for(
    media: dict[str, Any],
    title: str,
    watched: int,
    episodes: int | None,
) -> list[StreamItem]:
    """One StreamItem per available episode of a series."""
    numbers = [episodes] if episodes is not None else available_episodes(media, watched)
    return [
        StreamItem(f"{title} - E{num:02d}", media, num, title)
        for num in numbers
        if num > watched
    ]


def list_episodes(
    client: Seanime,
    query: str | None = None,
    *,
    episodes: int | None = None,
) -> list[StreamItem]:
    """Unwatched episodes across Watching series (or one title), fast.

    Reads only the AniList collection; no torrent search is performed. When
    *episodes* is given, only that episode number is offered.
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
        return _episodes_for(media, base_title(query), watched, episodes)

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
            items.extend(_episodes_for(media, base_title(title), entry_progress(entry), episodes))
    return sorted(items, key=lambda i: (i.label.lower(), i.episode))


def search_episode(client: Seanime, item: StreamItem) -> list[TorrentItem]:
    """Search torrents for one episode and keep acceptable HEVC/AV1 releases.

    This is the only torrent search in the flow, deferred until the user has
    picked a series and episode.
    """
    found: dict[str, dict[str, Any]] = {}
    try:
        torrents = client.search_torrents(
            item.media, item.title, batch=False, episode=item.episode,
        )
    except (SeanimeError, HttpError) as exc:
        print(f"error: torrent search failed: {exc}", file=sys.stderr)
        return []
    for torrent in torrents:
        name = torrent.get("name") or ""
        if not acceptable_release(name):
            continue
        key = (torrent.get("infoHash") or name).lower()
        found.setdefault(key, torrent)
    releases: list[TorrentItem] = []
    for torrent in found.values():
        name = torrent.get("name") or ""
        label = f"{item.title} - E{item.episode:02d} - {name[:50]}"
        releases.append(TorrentItem(label, torrent, item.episode))
    return sorted(releases, key=lambda i: i.label.lower())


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


def open_stream(url: str) -> None:
    """Open the stream URL in the default browser."""
    webbrowser.open(url)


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
        print("Streaming: scanning AniList Watching list for unwatched episodes")
    else:
        print(f"Streaming: searching {query}")

    items = list_episodes(client, query or None, episodes=args.episodes)
    if not items:
        print("Stream   : no unwatched episode found")
        return EXIT_SKIP

    print(f"Stream   : {len(items)} unwatched episode(s) found")
    for item in items:
        print(f"  {item.label}")

    item = _select(items, "Pick an episode to stream (number, 0 to cancel):")
    if item is None:
        print("Cancelled: nothing streamed")
        return EXIT_SKIP

    print(f"Searching: {item.label}")
    releases = search_episode(client, item)
    if not releases:
        print("Stream   : no acceptable HEVC/AV1 release found")
        return EXIT_SKIP

    print(f"Stream   : {len(releases)} release(s) found")
    for release in releases:
        print(f"  {release.label}")

    release = _select(releases, "Pick a release to stream (number, 0 to cancel):")
    if release is None:
        print("Cancelled: nothing streamed")
        return EXIT_SKIP

    print(f"Streaming: {release.label}")
    try:
        result = client.stream(release.torrent)
    except (SeanimeError, HttpError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR

    url = result.get("streamUrl", "")
    print(f"URL      : {url}")
    open_stream(url)
    print("Watched  : Seanime is streaming it; progress is tracked there")
    return EXIT_OK