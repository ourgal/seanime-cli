# seanime-cli

Download HEVC/AV1 anime releases into your [Seanime](https://github.com/Seanime/Seanime) library — automated release hunting, smart torrent selection, and AniList planning, all driven by one small CLI.

The CLI never touches torrents or AniList itself; it calls the local Seanime server, which handles downloading, smart file selection, and playback tracking. You need a running Seanime instance with a working AniList token and a torrent provider configured.

## Features

- **Safe by default**: resolves the title, inspects the library, and prints the selected releases *before* anything is downloaded or added to AniList. Nothing happens until you confirm.
- **Codec-aware selection**: accepts only HEVC/x265 or AV1 1080p releases. Prefers a complete Judas-style season batch, then DKB/EMBER/ASW-style x265 groups, then AV1.
- **No gaps, no H.264 seasons**: if some episodes have no acceptable release, one retry searches any 1080p codec and fills only the uncovered episodes — as singles. An H.264 season pack is never downloaded, and an episode with no release at all means nothing is downloaded.
- **Clipboard input**: run with no title and the query comes from your clipboard (title, or an AniList/MAL link).
- **Keep-watching mode** (`--watch`): lists downloaded-but-unwatched episodes newest first (fzf when installed, otherwise a numbered prompt) and plays the selection through Seanime's own media player — AniList progress advances itself.
- **Torrent streaming** (`--stream`): lists your Watching series most-recently-updated first, streams the lowest unwatched episode of the one you pick, and lets Seanime auto-select a torrent and open its media player — AniList progress advances itself.
- **Batch sync** (`--all`): processes every Releasing series on your AniList Watching list in one pass, downloading only episodes that are neither watched nor already on disk.
- **Library scan** (`--scan`): tells Seanime to rescan its library folders so files added outside the downloader get registered server-side.
- **Zero dependencies**: stdlib only; `uv`, `pytest` (dev) and `fzf` (for `--watch`) are the only requirements.

## Installation

```bash
git clone <this repo> && cd seanime-cli
uv sync
```

Then run it whenever you want a new series downloaded:

```bash
uv run seanime-cli
```

## Configuration

Per-machine defaults live in `~/.config/seanime-cli/config.toml` (Linux/macOS) or
`~/AppData/Local/seanime-cli/config.toml` (Windows); create the file yourself:

```toml
base = "http://localhost:8080"   # your Seanime server
```

CLI flags (`--base`, `--lib`, `--provider`) still work per invocation. Everything
else follows Seanime's settings page: a `[settings]` table is merged onto the
server's current settings before the run, so keys can live in one place instead
of the UI:

```toml
[settings.library]
libraryPath = "C:/Users/zxc/Videos/Seanime"
autoUpdateProgress = true
disableUpdateCheck = false
torrentProvider = "animetosho-new"
autoSelectTorrentProvider = ""
autoScan = true
enableOnlinestream = false
includeOnlineStreamingInLibrary = false
disableAnimeCardTrailers = false
enableManga = true
dohProvider = ""
openTorrentClientOnStart = false
openWebURLOnStart = false
refreshLibraryOnStart = false
autoPlayNextEpisode = true
enableWatchContinuity = true
autoSyncOfflineLocalData = false
scannerMatchingThreshold = 0
scannerMatchingAlgorithm = ""
autoSyncToLocalAccount = false
autoSaveCurrentMediaOffline = false
useFallbackMetadataProvider = false
scannerUseLegacyMatching = false
scannerConfig = ""
updateChannel = "github"
enableExtensionSecureMode = false
defaultPlaybackSource = ""
showTorrentAvailability = false

[settings.mediaPlayer]
defaultPlayer = "mpv"
host = "127.0.0.1"
vlcUsername = ""
vlcPassword = "***"
vlcPort = 8080
vlcPath = "C:\\Program Files\\VideoLAN\\VLC\\vlc.exe"
mpcPort = 13579
mpcPath = "C:/Program Files/MPC-HC/mpc-hc64.exe"
mpvSocket = "\\\\.\\pipe\\mpv_ipc"
mpvPath = ""
mpvArgs = ""
iinaSocket = "/tmp/iina_socket"
iinaPath = ""
iinaArgs = ""
vcTranslate = false
vcTranslateTargetLanguage = ""
vcTranslateProvider = ""
vcTranslateApiKey = ""
vcTranslateBaseUrl = ""
vcTranslateModel = ""
mpvPrismLogging = false
mpvPrismEnabled = false
screenshotDir = ""

[settings.torrent]
defaultTorrentClient = "qbittorrent"
qbittorrentPath = "C:/Program Files/qBittorrent/qbittorrent.exe"
qbittorrentHost = "127.0.0.1"
qbittorrentPort = 8081
qbittorrentUsername = ""
qbittorrentPassword = "***"
qbittorrentTags = ""
qbittorrentCategory = ""
transmissionPath = "C:/Program Files/Transmission/transmission-qt.exe"
transmissionHost = "127.0.0.1"
transmissionPort = 9091
transmissionUsername = ""
transmissionPassword = "***"
seanimePort = 50007
seanimeMaxConnections = 50
seanimeDownloadLimit = 0
seanimeUploadLimit = 0
seanimeMaxActiveDownloads = 3
showActiveTorrentCount = false
hideTorrentList = false

[settings.manga]
defaultMangaProvider = ""
mangaAutoUpdateProgress = false
mangaLocalSourceDirectory = ""

[settings.anilist]
hideAudienceScore = false
enableAdultContent = true
blurAdultContent = false
disableCacheLayer = false

[settings.autoDownloader]
provider = ""
interval = 20
enabled = false
downloadAutomatically = true
enableEnhancedQueries = true
enableSeasonCheck = false
useDebrid = false

[settings.discord]
enableRichPresence = false
enableAnimeRichPresence = true
enableMangaRichPresence = true
richPresenceHideSeanimeRepositoryButton = false
richPresenceShowAniListMediaButton = false
richPresenceShowAniListProfileButton = false
richPresenceUseMediaTitleStatus = false

[settings.notifications]
disableNotifications = false
disableAutoDownloaderNotifications = false
disableAutoScannerNotifications = false

[settings.nakama]
enabled = true
username = "nuc"
isHost = true
hostPassword = "***"
remoteServerURL = "http://192.168.0.108:43211"
remoteServerPassword = "***"
includeNakamaAnimeLibrary = true
hostShareLocalAnimeLibrary = true
hostEnablePortForwarding = false
```

That's every setting group Seanime's settings page offers. Keys you omit keep the
server's current value; run `--configure` after editing to apply.

If the server has no settings row yet (never onboarded), `--configure` creates
it from the config through Seanime's onboarding endpoint, and a normal run does
the same before doing anything else. A sync failure (server down) is a warning;
the CLI keeps running.

Run `seanime-cli --configure` to set Seanime's server settings from the config
file's `[settings]` section (config is the source of truth). Every normal run
also applies `[settings]` before doing anything else.

## Usage

### Download one series

```bash
# title as argument
uv run seanime-cli "Mushoku Tensei III"

# or paste a title/link and run without arguments
uv run seanime-cli

# skip the interactive confirmation
uv run seanime-cli "Mushoku Tensei III" --yes
```

The query is resolved on AniList through Seanime's token + cache. If the match is ambiguous, the top candidates are listed and `--pick N` selects one.

### Watch what you have

```bash
uv run seanime-cli --watch
```

Lists every downloaded episode AniList hasn't marked watched (under the library root), newest episode first, selects one (fzf when installed, otherwise a numbered prompt), and plays it via Seanime. AniList progress advances itself.

### Watch via Nakama (shared host library)

```bash
uv run seanime-cli --nakama
```

Lists the files shared by the Nakama host (host URL/password come from the local Seanime server's own `nakama` settings; the config file's `[settings.nakama]` is a fallback), skipping episodes AniList already counts as watched, selects one, and plays it through the local Seanime server's Nakama library sharing. The host must be sharing its library and the local instance must be connected to it.

### Stream without downloading

```bash
# pick a Watching series and stream its lowest unwatched episode
uv run seanime-cli --stream

# or search one series only
uv run seanime-cli --stream "Mushoku Tensei III"
```

`--stream` works like `--watch` but streams from a torrent instead of playing a local file. It scans the AniList Watching collection and lists each series with unwatched episodes, most recently updated first. After you pick a series, its lowest unwatched episode is selected automatically; Seanime auto-selects a torrent, starts the stream, opens its configured media player, and tracks progress itself — no second release picker in the CLI. `--episodes` is ignored here: the lowest unwatched episode always wins.

### Sync your whole backlog

```bash
# every Releasing series on the AniList Watching list, in one batch
uv run seanime-cli --all

# review what would be downloaded first
uv run seanime-cli --all --dry-run
```

`--all` needs no title. All plans are shown first and one confirmation covers the whole batch. Series already have a list status, so their AniList entries are never changed. On a re-run, only episodes still missing from the library folder are downloaded, so new episodes are picked up without re-fetching what's already on disk.

Airing/releasing series have no finished season pack, so they're searched per episode; releasing series use the aired count (`nextAiringEpisode` − 1, or `--episodes N`) as the target. Watched episodes are skipped.

### Refresh the library index

```bash
uv run seanime-cli --scan
```

Ask Seanime to rescan its configured library folders (files added outside the downloader get registered), then exit.

### Options

| Flag | Meaning |
| --- | --- |
| `--scan` | Rescan Seanime's library folders, then exit |
| `--all` | Process every Releasing series on the AniList Watching list |
| `--watch` | Pick an unwatched downloaded episode with fzf (newest first) and play it |
| `--stream` | Pick a Watching series (most recently updated first) and stream its lowest unwatched episode via Seanime's auto-selected torrent |
| `--provider NAME` | Torrent provider (repeatable or comma separated; default `animetosho-new`) |
| `--lib PATH` | Library root (default `~/Videos/Seanime`) |
| `--base URL` | Seanime base URL (default `http://localhost:43211`) |
| `--pick N` | Pick the Nth AniList search result |
| `--episodes N` | Target episode count (default: all for a finished series, aired count for a releasing one) |
| `--dry-run` | Search and select, but do not download |
| `-y, --yes` | Download without confirmation |
| `--ignore-library` | Select releases even when the title is already in the library |
| `--no-planning` | Do not add the title to the AniList Planning list |
| `--max-batch-probes N` | How many batch torrents to inspect for episode coverage (default 20) |
| `-v, --verbose` | Print progress details |

## Workflow

CLI for a single title:

1. Resolve the title on AniList through Seanime.
2. If the library already has the files, stop (use `--ignore-library` to override).
3. Search torrents (batch first, then per episode).
4. Accept only HEVC/x265 or AV1 1080p releases, preferring a complete Judas-style batch, then DKB/EMBER/ASW-style x265 groups, then AV1.
5. For episodes no acceptable release covers, retry once with any 1080p codec and use those only for the uncovered episodes (H.264 as single-episode fill only).
6. If even that leaves an episode uncovered, download nothing.
7. Otherwise add the torrents and put the title on the AniList Planning list.

Exit codes: `0` success, `1` error, `2` ambiguous match (use `--pick`), `3` skipped (already in library or nothing to do).

## Development

```bash
make test        # run pytest
make lint        # run ruff
make typecheck   # run ty
make cov         # run pytest with coverage (fails under 90%)
```

The project is a plain Python package under `src/anime_fetch`; module layout:

```
src/anime_fetch/
  cli.py        # argparse entry point and mode dispatch
  single.py     # single-title workflow
  batch.py      # --all batch workflow
  watch.py      # --watch fzf playback
  stream.py     # --stream series listing and torrent streaming
  resolve.py    # title -> AniList media entry
  search.py     # torrent searching and candidate construction
  pick.py       # codec filtering and release selection
  plan.py       # build/commit a release plan
  media.py      # titles, library folders, episode numbers
  seanime.py    # Seanime API client
  net.py        # tiny JSON-over-HTTP helper (stdlib only)
  text.py       # clipboard input and confirmation
  report.py     # human-readable plan output
```

## Requirements

- Python 3.13+
- A local Seanime server (default `http://localhost:43211`) with AniList token and torrent provider configured
- `fzf` is optional: `--watch` uses it when present, and falls back to a numbered prompt without it