"""Watch an episode from the host's shared library via Seanime's Nakama.

`--nakama` reads the remote host from the local Seanime server's
``nakama`` settings (``remoteServerURL`` / ``remoteServerPassword``, falling back to the
config file), fetches the host's
shared library through the host's Nakama endpoint, lets the user pick an
episode, and asks the local Seanime server to play it through Nakama. Seanime
proxies the stream from the host and tracks playback/AniList progress itself.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import Any

from .batch import entry_progress
from .config import EXIT_ERROR, EXIT_OK, EXIT_SKIP
from .net import HttpError, request_json
from .seanime import Seanime, SeanimeError
from .watch import choose, pick_by_number


@dataclass
class HostItem:
    label: str
    path: str
    media_id: int | None
    episode: int | None
    ani_db_episode: str | None


def nakama_settings(settings: dict[str, Any]) -> tuple[str, str] | None:
    """Remote host base URL and password from a settings dict, or None if unset."""
    nakama = settings.get("nakama") if isinstance(settings, dict) else None
    if not isinstance(nakama, dict):
        return None
    url = nakama.get("remoteServerURL")
    password = nakama.get("remoteServerPassword")
    if not isinstance(url, str) or not url.strip():
        return None
    if not isinstance(password, str) or not password:
        return None
    return url.strip(), password


def resolve_host(client: Seanime, cfg: dict[str, Any] | None) -> tuple[str, str] | None:
    """Host URL/password: from the local Seanime server's settings, config as fallback."""
    try:
        from_server = nakama_settings(client.get_settings())
    except SeanimeError:
        from_server = None
    if from_server:
        return from_server
    settings = (cfg or {}).get("settings")
    return nakama_settings(settings) if isinstance(settings, dict) else None


def fetch_host_files(remote_base: str, password: str) -> list[dict[str, Any]]:
    """Fetch the host's shared local files (Nakama library sharing)."""
    url = remote_base.rstrip("/") + "/api/v1/nakama/host/anime/library/files"
    try:
        data = request_json(
            "GET", url, headers={"X-Seanime-Nakama-Token": password}, timeout=60,
        )
    except HttpError as exc:
        raise SeanimeError(f"could not read the host's shared library: {exc}") from None
    files = (data or {}).get("data", {}).get("localFiles") or []
    return [f for f in files if isinstance(f, dict) and isinstance(f.get("path"), str)]


def progress_by_media(client: Seanime) -> dict[int, int]:
    """Watched-episode count per AniList media id from the local AniList collection."""
    try:
        collection = client.anilist_collection()
    except (SeanimeError, HttpError):
        return {}
    progress: dict[int, int] = {}
    for lst in collection.get("lists") or []:
        for entry in lst.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            media = entry.get("media") or {}
            mid = entry.get("mediaId") or (media.get("id") if isinstance(media, dict) else None)
            if isinstance(mid, int) and mid not in progress:
                progress[mid] = entry_progress(entry)
    return progress


def filter_unwatched(items: list[HostItem], progress: dict[int, int]) -> list[HostItem]:
    """Drop items whose episode AniList already counts as watched."""
    kept = []
    for item in items:
        watched = progress.get(item.media_id or -1, 0)
        if item.episode is not None and item.episode <= watched:
            continue
        kept.append(item)
    return kept


def items_from_files(files: list[dict[str, Any]]) -> list[HostItem]:
    """Flatten host files into pickable items."""
    items: list[HostItem] = []
    for f in files:
        metadata = f.get("metadata") or {}
        if not isinstance(metadata, dict):
            metadata = {}
        episode = metadata.get("episode")
        ani_db = metadata.get("aniDBEpisode")
        media_id = f.get("mediaId")
        name = f.get("name") or f.get("path") or "?"
        try:
            episode = int(episode) if episode else None
        except (TypeError, ValueError):
            episode = None
        label = f"{name} - E{episode:02d}" if episode else str(name)
        items.append(HostItem(label, str(f["path"]), media_id, episode,
                              str(ani_db) if ani_db else None))
    return sorted(items, key=lambda i: (i.label.lower(), i.episode or 0, i.path.lower()))


def run(args: argparse.Namespace, client: Seanime, cfg: dict[str, Any] | None = None) -> int:
    fzf = shutil.which("fzf")

    settings = resolve_host(client, cfg)
    if settings is None:
        print("error: Seanime has no nakama remoteServerURL/remoteServerPassword",
              file=sys.stderr)
        return EXIT_ERROR
    remote_base, password = settings

    try:
        files = fetch_host_files(remote_base, password)
    except SeanimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    items = items_from_files(files)
    progress = progress_by_media(client)
    items = filter_unwatched(items, progress)
    if not items:
        print("Nakama  : no unwatched shared file(s)")
        return EXIT_SKIP
    print(f"Nakama  : {len(items)} unwatched file(s) from the host")

    if not sys.stdin.isatty():
        print("error: --nakama needs an interactive terminal to pick an episode",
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

    print(f"Playing : {item.label} (host)")
    try:
        client.nakama_play(item.path, item.media_id, item.ani_db_episode or "")
    except (SeanimeError, HttpError) as exc:
        print(f"error: could not play via Nakama: {exc}", file=sys.stderr)
        return EXIT_ERROR
    print("Watched : Seanime is playing it via Nakama; progress is tracked there")
    return EXIT_OK
