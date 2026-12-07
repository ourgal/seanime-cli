"""Client for the local Seanime API (AniList, library, torrents)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .net import HttpError, request_json

DEFAULT_BASE = "http://localhost:43211"
DEFAULT_PROVIDER = "animetosho-new"

# Seanime reports a missing settings row as runtime.GOOS. Accept the platforms
# it builds for so a remote server's message still matches.
_MISSING_SETTINGS_ERRORS = frozenset(
    {"android", "darwin", "freebsd", "linux", "netbsd", "openbsd", "windows"}
)


def _torrent_already_queued(exc: HttpError) -> bool:
    """Whether Seanime is hiding a harmless "torrent already added" conflict.

    The download endpoint surfaces a downstream 409 Conflict from the torrent
    client as HTTP 500 with ``{"error":"invalid status 409 Conflict"}``. A 409
    on add-torrent means the torrent is already registered, so the requested
    end state holds even though the server answered with an error.
    """
    if exc.status != 500:
        return False
    payload = exc.as_json()
    message = str(payload.get("error") or "") if isinstance(payload, dict) else ""
    return "409" in message and "conflict" in message.lower()


def _deep_merge(dst: dict[str, Any], src: dict[str, Any]) -> dict[str, Any]:
    """Merge src over dst in place; nested dicts recurse, scalars replace."""
    for key, value in src.items():
        if isinstance(value, dict) and isinstance(dst.get(key), dict):
            _deep_merge(dst[key], value)
        else:
            dst[key] = value
    return dst


class SeanimeError(RuntimeError):
    pass


class Seanime:
    def __init__(self, base: str = DEFAULT_BASE, provider: str = DEFAULT_PROVIDER) -> None:
        self.base = base.rstrip("/") + "/api/v1"
        self.provider = provider

    @property
    def _origin(self) -> str:
        return self.base.removesuffix("/api/v1")

    # ------------------------------------------------------------------ helpers
    def _url(self, path: str) -> str:
        return f"{self.base}{path}"

    def _post(self, path: str, payload: Any, *, retries: int = 1, timeout: float = 90.0,
              headers: dict[str, str] | None = None) -> Any:
        return request_json("POST", self._url(path), payload, retries=retries, timeout=timeout,
                            headers=headers)

    # ------------------------------------------------------------------- AniList
    def search_anime(self, query: str, per_page: int = 10) -> list[dict[str, Any]]:
        """Search AniList through Seanime (uses the server's token + cache)."""
        body = {"search": query, "perPage": per_page, "page": 1}
        try:
            data = self._post("/anilist/list-anime", body)
        except HttpError as exc:
            raise SeanimeError(f"AniList search failed: {exc}") from None
        media = ((data or {}).get("data") or {}).get("Page", {}).get("media") or []
        return [m for m in media if m.get("id")]

    def collection(self) -> dict[str, Any]:
        """The synced AniList collection with library stats (what is downloaded)."""
        data = request_json("GET", self._url("/library/collection"), timeout=120)
        return (data or {}).get("data") or {}

    def anilist_collection(self) -> dict[str, Any]:
        """The full AniList media-list collection (every Watching entry, not just
        the ones Seanime has files for)."""
        try:
            data = request_json("GET", self._url("/anilist/collection"), timeout=120)
        except HttpError as exc:
            raise SeanimeError(f"could not read the AniList collection: {exc}") from None
        return (((data or {}).get("data") or {}).get("MediaListCollection")) or {}

    @staticmethod
    def find_entry(collection: dict[str, Any], media_id: int) -> dict[str, Any] | None:
        for lst in collection.get("lists") or []:
            for entry in lst.get("entries") or []:
                if entry.get("mediaId") == media_id:
                    return entry
        return None

    def set_planning(self, media_id: int) -> str:
        """Add the media to the user's Planning list (never downgrades an entry)."""
        body = {"mediaId": media_id, "status": "PLANNING", "score": 0, "progress": 0}
        try:
            self._post("/anilist/list-entry", body, retries=0, timeout=60)
        except HttpError as exc:
            raise SeanimeError(f"could not set Planning for {media_id}: {exc}") from None
        return "PLANNING"

    def scan_library(self) -> None:
        """Ask Seanime to rescan the library folders (new files get indexed).

        The server ignores its own response; the client re-fetches what it
        needs, so this returns as soon as the scan is queued.
        """
        try:
            self._post("/library/scan", {})
        except HttpError as exc:
            raise SeanimeError(f"library scan failed: {exc}") from None

    def _missing_settings_error(self, exc: HttpError) -> bool:
        """Whether the GET /settings 500 is Seanime's 'no settings row' error.

        Seanime 3.10 returns runtime.GOOS as the error when its settings table
        is empty (it only writes the row during onboarding). The response is
        normally ``{"error": "<goos>"}``; older builds returned the bare
        string. /status is authoritative when available, so this is only the
        fallback for servers that don't expose it.
        """
        payload = exc.as_json()
        if isinstance(payload, dict):
            error = payload.get("error")
        else:
            error = exc.body.strip()
        return isinstance(error, str) and error in _MISSING_SETTINGS_ERRORS

    def _server_settings_missing(self) -> bool | None:
        """Whether the server reports that it has no settings row.

        Returns None when /status is unavailable or has a shape that doesn't
        say, so the caller can fall back to the error signature instead of
        guessing.
        """
        try:
            status = request_json("GET", self._url("/status"), timeout=30)
        except HttpError:
            return None
        data = (status or {}).get("data") or {}
        if "settings" not in data:
            return None
        return data["settings"] is None

    def get_settings(self) -> dict[str, Any]:
        """The server's current settings (same GET sync_settings uses)."""
        try:
            data = request_json("GET", self._url("/settings"), headers={"Origin": self._origin})
        except HttpError as exc:
            raise SeanimeError(f"could not read Seanime settings: {exc}") from None
        settings = (data or {}).get("data") or {}
        return dict(settings) if isinstance(settings, dict) else {}

    def sync_settings(self, overrides: dict[str, Any]) -> None:
        """Apply the `[settings]` config section onto the server.

        Merged over the server's current settings so untouched categories
        survive the full-body PATCH. The server only accepts same-origin
        requests for the settings save, hence the Origin header.

        A server that was never onboarded has no settings row: GET /settings
        500s and /status reports no settings. The config is then the only
        source of truth, so it is applied through the onboarding endpoint
        (POST /api/v1/start), which creates the row.
        """
        if not overrides:
            return
        try:
            current = request_json(
                "GET", self._url("/settings"), headers={"Origin": self._origin}
            )
        except HttpError as exc:
            missing = self._server_settings_missing()
            if missing is False or (
                missing is None and not self._missing_settings_error(exc)
            ):
                raise SeanimeError(f"could not sync settings: {exc}") from None
            try:
                self._post("/start", overrides, headers={"Origin": self._origin})
            except HttpError as start_exc:
                raise SeanimeError(
                    "could not initialize Seanime settings (server is not onboarded): "
                    f"{start_exc}"
                ) from None
            return
        merged = _deep_merge(dict(current.get("data") or {}), overrides)
        try:
            request_json(
                "PATCH",
                self._url("/settings"),
                merged,
                headers={"Origin": self._origin},
            )
        except HttpError as exc:
            raise SeanimeError(f"could not sync settings: {exc}") from None

    def nakama_play(self, path: str, media_id: int | None, anidb_episode: str = "") -> None:
        """Ask Seanime to play a host-shared library file via Nakama.

        The local server proxies the stream from the host and tracks playback,
        so the caller only hands over the file path.
        """
        body = {"path": path, "mediaId": media_id or 0, "anidbEpisode": anidb_episode or ""}
        try:
            self._post("/nakama/play", body, retries=0, timeout=60,
                       headers={"Origin": self._origin})
        except HttpError as exc:
            raise SeanimeError(f"could not play {path} via Nakama: {exc}") from None

    def play(self, filepath: str) -> None:
        """Ask Seanime to play a local file with its configured media player.

        The server launches the player, tracks the playback, and advances
        AniList progress itself, so the caller only hands over the file path.
        """
        try:
            self._post("/playback-manager/play", {"path": filepath}, retries=0, timeout=60,
                       headers={"Origin": self._origin})
        except HttpError as exc:
            raise SeanimeError(f"could not play {filepath} in Seanime: {exc}") from None

    # ------------------------------------------------------------------- torrents
    def search_torrents(
        self,
        media: dict[str, Any],
        query: str,
        *,
        batch: bool | None = None,
        episode: int | None = None,
        resolution: str = "1080p",
        retries: int = 1,
    ) -> list[dict[str, Any]]:
        body: dict[str, Any] = {
            "type": "smart",
            "provider": self.provider,
            "media": media,
            "query": query,
            "resolution": resolution,
        }
        if batch is not None:
            body["batch"] = batch
        if episode is not None:
            body["episodeNumber"] = episode
        try:
            data = self._post("/torrent/search", body, retries=retries, timeout=120)
        except HttpError as exc:
            raise SeanimeError(f"torrent search failed ({query!r}): {exc}") from None
        return (data or {}).get("data", {}).get("torrents") or []

    def torrent_files(self, torrent: dict[str, Any], *, retries: int = 2) -> list[str]:
        body = {"torrent": torrent, "provider": torrent.get("provider") or self.provider}
        try:
            data = self._post("/torrent-client/get-files", body, retries=retries, timeout=120)
        except HttpError as exc:
            raise SeanimeError(f"could not list torrent files for {torrent.get('name')!r}: {exc}") from None
        files = (data or {}).get("data") or []
        return [f for f in files if isinstance(f, str)]

    def stream(self, torrent: dict[str, Any]) -> dict[str, Any]:
        """Stream a torrent via Seanime's streaming proxy and return the URL.

        Seanime spins up a streaming server for the torrent and returns a
        playable URL. The caller opens it in a media player; Seanime tracks
        the playback and advances AniList progress itself.
        """
        body = {"torrent": torrent, "provider": torrent.get("provider") or self.provider}
        try:
            data = self._post("/stream", body, retries=0, timeout=120)
        except HttpError as exc:
            raise SeanimeError(f"could not stream {torrent.get('name')!r}: {exc}") from None
        result = (data or {}).get("data") or {}
        if not result.get("streamUrl"):
            raise SeanimeError(f"stream returned no URL for {torrent.get('name')!r}")
        return result

    def download(
        self,
        torrents: Iterable[dict[str, Any]],
        destination: str,
        media: dict[str, Any],
        episodes: list[int],
    ) -> Any:
        torrents = list(torrents)
        # Smart select resolves episode numbers to file indices inside one torrent;
        # the server rejects it when the episode list is empty.
        smart = {"enabled": len(torrents) == 1 and bool(episodes), "missingEpisodeNumbers": episodes}
        body = {
            "torrents": torrents,
            "destination": destination,
            "smartSelect": smart,
            "deselect": {"enabled": False},
            "media": media,
        }
        try:
            return self._post("/torrent-client/download", body, retries=0, timeout=120, headers={"Origin": self._origin})
        except HttpError as exc:
            if _torrent_already_queued(exc):
                # The torrent was already in the client; nothing to add and
                # no failure to report (the episode is downloading already).
                return {}
            raise SeanimeError(f"download request failed: {exc}") from None
