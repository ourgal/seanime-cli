"""Profile the CLI's pure-Python hot paths with py-spy.

Exercises the CPU-bound code that runs without a Seanime server: file discovery,
episode parsing, codec filtering, candidate construction, and plan selection.
Run ``make profile`` to record a flamegraph.

Usage:
    uv run python scripts/profile.py [--duration 5] [--output profile.svg]
"""

from __future__ import annotations

import argparse
import os
import random
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from anime_fetch import pick
from anime_fetch.delete import find_watched
from anime_fetch.watch import discover

GROUPS = ["[Judas]", "[DKB]", "[EMBER]", "[ASW]", "[VARYG]", "[ERAI]", "[ToonsHub]"]
CODECS = ["x265", "HEVC", "AV1", "x264", "H.264"]
RESOLUTIONS = ["1080p", "720p", "2160p"]
TITLES = [
    "Attack on Titan", "Fullmetal Alchemist", "Steins;Gate",
    "Cowboy Bebop", "Death Note", "One Piece", "Naruto",
    "Tokyo Ghoul", "Demon Slayer", "Jujutsu Kaisen",
]


def make_torrent_name(group: str, codec: str, title: str, ep: int, total: int) -> str:
    res = random.choice(RESOLUTIONS)
    if random.random() < 0.3 and total > 12:
        start = random.randint(1, total - 12)
        return f"{group} {title} S01 ({start:02d}-{start + 11:02d}) {codec} {res}"
    return f"{group} {title} - {ep:02d} [{codec}] {res}"


def make_library(root: Path, titles: list[str], episodes: int) -> None:
    """Create a synthetic library with one folder per title and episode files."""
    for title in titles:
        folder = root / title.replace(" ", "_")
        folder.mkdir(parents=True, exist_ok=True)
        for ep in range(1, episodes + 1):
            name = f"[{random.choice(GROUPS)}] {title} - {ep:02d}.mkv"
            (folder / name).write_bytes(b"\0" * 1024)


def profile_file_discovery(root: Path, by_folder: dict, iterations: int) -> int:
    """Count how many video files the discovery passes find."""
    total = 0
    for _ in range(iterations):
        total += len(find_watched(root, by_folder))
        total += len(discover(root, by_folder))
    return total


def profile_episode_parsing(iterations: int) -> int:
    """Run episode_of over many synthetic names."""
    count = 0
    for _ in range(iterations):
        for title in TITLES:
            for ep in range(1, 25):
                name = make_torrent_name(random.choice(GROUPS), "x265", title, ep, 24)
                if pick.episode_of(name) is not None:
                    count += 1
    return count


def profile_codec_filtering(iterations: int) -> int:
    """Run codec_of and acceptable_release over many names."""
    count = 0
    for _ in range(iterations):
        for title in TITLES:
            for ep in range(1, 25):
                for codec in CODECS:
                    name = make_torrent_name(random.choice(GROUPS), codec, title, ep, 24)
                    if pick.acceptable_release(name):
                        count += 1
    return count


def profile_candidate_construction(iterations: int) -> int:
    """Build candidates from synthetic torrents and select a plan."""
    total = 24
    count = 0
    for _ in range(iterations):
        torrents: list[dict] = []
        for title in TITLES:
            for ep in range(1, total + 1):
                name = make_torrent_name(random.choice(GROUPS), "x265", title, ep, total)
                torrents.append({
                    "name": name,
                    "infoHash": f"hash_{ep}_{random.randint(0, 9999)}",
                    "seeders": random.randint(0, 500),
                    "size": random.randint(500_000_000, 2_000_000_000),
                    "releaseGroup": random.choice(GROUPS).strip("[]"),
                    "isBatch": False,
                })
        # Build candidates (no HTTP probe needed for singles)
        candidates: list[pick.Candidate] = []
        for torrent in torrents[:200]:
            name = torrent.get("name") or ""
            codec = pick.codec_of(name, any_codec=True) or ""
            number = pick.episode_of(name)
            if number is not None and 1 <= number <= total:
                candidates.append(pick.Candidate(torrent=torrent, episodes={number}, codec=codec))
        plan = pick.choose(candidates, total)
        if plan is not None:
            count += len(plan.episodes)
    return count


def run(duration: float) -> None:
    """Run the profiling workload for *duration* seconds."""
    random.seed(42)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        make_library(root, TITLES, 24)
        by_folder: dict[Path, dict] = {}
        for title in TITLES:
            folder = root / title.replace(" ", "_")
            by_folder[folder.resolve()] = {
                "media_id": random.randint(1, 1000),
                "title": title,
                "total": 24,
                "progress": 12,
            }

        iterations = max(1, int(duration * 10))
        discovery = profile_file_discovery(root, by_folder, iterations)
        parsing = profile_episode_parsing(iterations)
        filtering = profile_codec_filtering(iterations)
        candidates = profile_candidate_construction(iterations)

        print(f"Discovery : {discovery} items")
        print(f"Parsing   : {parsing} episodes parsed")
        print(f"Filtering : {filtering} releases accepted")
        print(f"Candidates: {candidates} episodes covered")


def main() -> int:
    parser = argparse.ArgumentParser(description="Profile seanime-cli hot paths")
    parser.add_argument("--duration", type=float, default=5.0,
                        help="seconds to run the workload (default 5)")
    parser.add_argument("--output", default="",
                        help="output path (used by py-spy record, ignored here)")
    args = parser.parse_args()
    pid_file = os.environ.get("PROFILE_PID_FILE")
    if pid_file:
        Path(pid_file).write_text(str(os.getpid()))
    run(args.duration)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())