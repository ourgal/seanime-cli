"""Delete local files for episodes you have already watched.

Uses the AniList collection for up-to-date progress and the Seanime library
collection for shared paths on disk. Every video file whose episode number is
at or below the user's watched count is removed to free space.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from .batch import entry_progress
from .config import EXIT_ERROR, EXIT_OK, EXIT_SKIP
from .net import HttpError
from .pick import VIDEO_EXTS, episode_of
from .report import human_size
from .seanime import Seanime, SeanimeError
from .text import confirm


def build_index(client: Seanime) -> dict[Path, dict[str, Any]]:
    """Map each library folder to its entry info with AniList progress.

    The library collection supplies shared paths (where files live on disk);
    the AniList collection supplies the freshest watched count. When AniList
    has no entry for a library item, fall back to the library's own progress.
    """
    library = client.collection()
    anilist = client.anilist_collection()

    anilist_progress: dict[int, int] = {}
    for lst in anilist.get("lists") or []:
        for entry in lst.get("entries") or []:
            media_id = entry.get("mediaId")
            if media_id is not None:
                anilist_progress[media_id] = entry_progress(entry)

    by_folder: dict[Path, dict[str, Any]] = {}
    for lst in library.get("lists") or []:
        for entry in lst.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            shared = (entry.get("libraryData") or {}).get("sharedPath")
            if not isinstance(shared, str) or not shared:
                continue
            media = entry.get("media") or {}
            if not isinstance(media, dict):
                media = {}
            title_obj = media.get("title") or {}
            if not isinstance(title_obj, dict):
                title_obj = {}
            name = title_obj.get("romaji") or title_obj.get("english") or Path(shared).name
            media_id = entry.get("mediaId") or media.get("id")
            progress = anilist_progress.get(media_id) if media_id is not None else None
            if progress is None:
                progress = entry_progress(entry)
            by_folder[Path(shared).resolve()] = {
                "media_id": media_id,
                "title": name,
                "total": media.get("episodes"),
                "progress": progress,
            }
    return by_folder


def find_watched(root: Path, by_folder: dict[Path, dict[str, Any]]) -> list[dict[str, Any]]:
    """Every watched video under ``root``, labelled with series info."""
    items: list[dict[str, Any]] = []
    if not root.is_dir():
        return items
    for dirpath, _dirs, files in os.walk(root):
        resolved_dir = Path(dirpath).resolve()
        for name in files:
            if os.path.splitext(name)[1].lower() not in VIDEO_EXTS:
                continue
            path = resolved_dir / name
            info: dict[str, Any] = {}
            for parent in (resolved_dir, *resolved_dir.parents):
                if parent in by_folder:
                    info = by_folder[parent]
                    break
            progress = int(info.get("progress") or 0)
            number = episode_of(name)
            if number is None or number > progress:
                continue
            title = info.get("title") or resolved_dir.name
            label = f"{title} - E{number:02d}" if number else f"{title} - {name}"
            try:
                size = os.stat(path).st_size
            except OSError:
                size = 0
            items.append({
                "label": label,
                "path": path,
                "size": size,
                "episode": number,
                "total": info.get("total"),
            })
    return sorted(items, key=lambda i: (i["label"].lower(), i["episode"] or 0))


def run(args: argparse.Namespace, client: Seanime) -> int:
    try:
        by_folder = build_index(client)
    except (SeanimeError, HttpError) as exc:
        print(f"error: could not read Seanime library: {exc}", file=sys.stderr)
        return EXIT_ERROR

    root = Path(args.lib)
    items = find_watched(root, by_folder)
    if not items:
        print(f"Delete   : no watched episodes under {root}")
        return EXIT_SKIP

    total_size = sum(item["size"] for item in items)
    print(f"Delete   : {len(items)} watched episode(s) under {root} ({human_size(total_size)})")
    for item in items:
        print(f"  {item['label']}  ({human_size(item['size'])})")

    if args.dry_run:
        print("Dry run  : nothing deleted")
        return EXIT_OK

    if not args.yes and not confirm(f"Delete {len(items)} episode(s) ({human_size(total_size)})?"):
        print("Cancelled: nothing deleted")
        return EXIT_SKIP

    deleted_size = 0
    deleted_count = 0
    for item in items:
        try:
            item["path"].unlink()
            deleted_size += item["size"]
            deleted_count += 1
            print(f"  Deleted : {item['label']}")
        except OSError as exc:
            print(f"  Failed  : {item['label']} - {exc}", file=sys.stderr)

    print(f"Deleted  : {deleted_count} file(s), {human_size(deleted_size)} freed")
    return EXIT_OK if deleted_count else EXIT_ERROR