"""Stream an anime episode from a torrent without downloading it.

`--stream` resolves a title on AniList, searches for HEVC/AV1 releases,
lets the user pick one, and asks Seanime to stream it. Seanime returns a
playable URL which the CLI opens in the default browser or media player.
Seanime tracks playback and advances AniList progress itself.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import webbrowser
from dataclasses import dataclass
from typing import Any

from .batch import entry_progress
from .config import EXIT_ERROR, EXIT_OK, EXIT_SKIP
from .media import base_title, titles_of
from .net import HttpError
from .pick import acceptable_release, episode_of
from .resolve import Ambiguous, resolve_media
from .seanime import Seanime, SeanimeError
from .text import clipboard_text, query_from_text


@dataclass
class TorrentItem:
    label: str
    torrent: dict[str, Any]
    episode: int | None


def gather_torrents(
    client: Seanime,
    media: dict[str, Any],
    query: str,
    *,
    episode: int | None = None,
    watched: int = 0,
) -> list[TorrentItem]:
    """Search torrents and keep acceptable HEVC/AV1 releases, skipping watched episodes."""
    titles = titles_of(media)[:3]
    found: dict[str, dict[str, Any]] = {}
    try:
        torrents = client.search_torrents(
            media, query, batch=episode is None, episode=episode,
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
    items: list[TorrentItem] = []
    for torrent in found.values():
        name = torrent.get("name") or ""
        number = episode_of(name)
        if episode is not None and number != episode:
            continue
        if number is not None and number <= watched:
            continue
        title = titles[0] if titles else query
        label = f"{title} - E{number:02d}" if number else f"{title} - {name[:50]}"
        items.append(TorrentItem(label, torrent, number))
    return sorted(items, key=lambda i: (i.label.lower(), i.episode or 0))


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
        text = clipboard_text()
        if text is None:
            print("error: no title given and the system clipboard is empty", file=sys.stderr)
            return EXIT_ERROR
        query = query_from_text(text)
        if not query:
            print("error: cannot derive a title from the clipboard; pass the title as an argument",
                  file=sys.stderr)
            return EXIT_ERROR
        print(f"Clipboard: {query}")

    query = base_title(query)

    try:
        media = resolve_media(client, query, args.pick)
    except Ambiguous as exc:
        print(exc, file=sys.stderr)
        return EXIT_ERROR
    except (SeanimeError, HttpError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR

    romaji = (media.get("title") or {}).get("romaji") or (media.get("title") or {}).get("english") or query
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

    items = gather_torrents(client, media, query, episode=args.episodes, watched=watched)
    if not items:
        print("Stream   : no acceptable HEVC/AV1 release found")
        return EXIT_SKIP
    print(f"Stream   : {len(items)} release(s) found")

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