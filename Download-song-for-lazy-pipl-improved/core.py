"""Backend logic for Download Song For Lazy Pipl.

No GUI imports live here. The Qt bridge in ``desktop_app.py`` and the legacy
Tkinter app in ``app.py`` can both reuse this module.
"""

from __future__ import annotations

import csv
import json
import os
import re
from dataclasses import asdict, dataclass
from typing import Callable, Optional
from urllib.parse import quote_plus, urljoin

import requests
from bs4 import BeautifulSoup


APP_TITLE = "Download Song For Lazy Pipl"
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


@dataclass
class Song:
    title: str
    artist: str
    duration: str = ""

    @property
    def query(self) -> str:
        return f"{self.artist} {self.title}".strip()

    @property
    def display_name(self) -> str:
        if self.artist and self.title:
            return f"{self.artist} - {self.title}"
        return self.title or self.artist or "Unknown"

    def to_dict(self) -> dict:
        data = asdict(self)
        data["display_name"] = self.display_name
        data["query"] = self.query
        return data


@dataclass
class DownloadResult:
    song: Song
    ok: bool
    source: str = ""
    path: str = ""
    message: str = ""

    def to_dict(self) -> dict:
        data = asdict(self)
        data["song"] = self.song.to_dict()
        return data


class DownloadCancelled(Exception):
    pass


def sanitize_filename(name: str, replacement: str = "_") -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', replacement, name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name or "track"


def read_songs(path: str) -> list[Song]:
    songs: list[Song] = []
    ext = os.path.splitext(path)[1].lower()

    if ext == ".csv":
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            sample = f.read(4096)
            f.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
            except csv.Error:
                dialect = csv.excel
            reader = csv.DictReader(f, dialect=dialect)
            if reader.fieldnames:
                normalized = {n.strip().lower(): n for n in reader.fieldnames if n}
                title_key = normalized.get("название") or normalized.get("title") or normalized.get("name")
                artist_key = normalized.get("исполнитель") or normalized.get("artist") or normalized.get("author")
                duration_key = normalized.get("длительность") or normalized.get("duration")
                if title_key or artist_key:
                    for row in reader:
                        title = (row.get(title_key, "") if title_key else "").strip()
                        artist = (row.get(artist_key, "") if artist_key else "").strip()
                        duration = (row.get(duration_key, "") if duration_key else "").strip()
                        if title or artist:
                            songs.append(Song(title=title, artist=artist, duration=duration))
                    return songs
            f.seek(0)
            plain = csv.reader(f, dialect=dialect)
            for row in plain:
                if not row or all(not c.strip() for c in row):
                    continue
                title = row[0].strip() if len(row) > 0 else ""
                artist = row[1].strip() if len(row) > 1 else ""
                duration = row[2].strip() if len(row) > 2 else ""
                if title.lower() in {"название", "title", "name"}:
                    continue
                if title or artist:
                    songs.append(Song(title=title, artist=artist, duration=duration))
            return songs

    with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
        for raw in f:
            line = raw.strip()
            if not line:
                continue
            parts = [p.strip() for p in line.split("\t")]
            if len(parts) == 1:
                parts = [p.strip() for p in re.split(r"\s[-–—]\s", line, maxsplit=1)]
            title = parts[0] if len(parts) > 0 else ""
            artist = parts[1] if len(parts) > 1 else ""
            duration = parts[2] if len(parts) > 2 else ""
            if title.lower() in {"название", "title", "name"}:
                continue
            if title or artist:
                songs.append(Song(title=title, artist=artist, duration=duration))
    return songs


def parse_yandex_input(text: str) -> str:
    """Extract a Yandex Music playlist URL from raw URL, iframe HTML, or text."""
    raw = (text or "").strip().strip('"\'`')
    if not raw:
        raise ValueError("Пустой ввод")

    m = re.search(r'src\s*=\s*["\']([^"\']+)["\']', raw, re.I)
    if m and "music.yandex" in m.group(1).lower():
        return m.group(1).strip()

    m = re.search(r'(https?://[^\s"\'<>]+)', raw, re.I)
    if m and "music.yandex" in m.group(1).lower():
        return m.group(1).rstrip(")>.,\"'")

    m = re.search(r'((?:www\.)?music\.yandex\.[^\s"\'<>]+)', raw, re.I)
    if m:
        return "https://" + m.group(1).lstrip("/").rstrip(")>.,\"'")

    m = re.fullmatch(r'([A-Za-z0-9_.@-]+)/(\d+)', raw)
    if m:
        return f"https://music.yandex.ru/users/{m.group(1)}/playlists/{m.group(2)}"

    if "music.yandex" in raw.lower():
        cleaned = re.sub(r'[\s<>"\']', '', raw)
        if cleaned.startswith("http"):
            return cleaned
    raise ValueError("Не удалось найти ссылку/iframe Яндекс Музыки")


def _extract_yandex_owner_kind(url: str, html: str = "") -> tuple[str | None, str | None]:
    m = re.search(r"/users/([^/?#]+)/playlists/(\d+)", url)
    if m:
        return m.group(1), m.group(2)
    m = re.search(r"/iframe/playlist/([^/?#]+)/(\d+)", url)
    if m:
        return m.group(1), m.group(2)
    if html:
        m = re.search(r'"uid":(\d+),"login":"([^"]+)"', html)
        uid, login = (m.group(1), m.group(2)) if m else (None, None)
        m2 = re.search(r'"kind":(\d+)', html)
        kind = m2.group(1) if m2 else None
        if login and kind:
            return login, kind
        if uid and kind:
            return uid, kind
    return None, None


def _songs_from_yandex_json(data: object) -> list[Song]:
    result = data.get("result", data) if isinstance(data, dict) else data
    if isinstance(result, list):
        result = result[0] if result else {}
    tracks = result.get("tracks", []) if isinstance(result, dict) else []

    songs: list[Song] = []
    seen: set[tuple[str, str]] = set()
    for item in tracks:
        tr = item.get("track") if isinstance(item, dict) and "track" in item else item
        if not isinstance(tr, dict):
            continue
        title = str(tr.get("title") or "").strip()
        artists: list[str] = []
        for artist in tr.get("artists") or []:
            if isinstance(artist, dict):
                name = str(artist.get("name") or "").strip()
                if name:
                    artists.append(name)
        artist = ", ".join(artists)
        key = (title.lower(), artist.lower())
        if not title or key in seen:
            continue
        seen.add(key)
        dur_ms = int(tr.get("durationMs") or 0)
        dur_s = dur_ms // 1000
        duration = f"{dur_s // 60}:{dur_s % 60:02d}" if dur_ms else ""
        songs.append(Song(title=title, artist=artist, duration=duration))
    return songs


def _fetch_yandex_tracks_api(owner: str, kind: str, timeout: int = 30) -> list[Song]:
    headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept-Language": "ru-RU,ru;q=0.9"}
    api_url = f"https://api.music.yandex.net/users/{owner}/playlists/{kind}"
    resp = requests.get(api_url, headers=headers, timeout=timeout)
    resp.raise_for_status()
    return _songs_from_yandex_json(resp.json())


def _extract_playlist_uuid(url: str) -> str | None:
    m = re.search(
        r"/playlists?/((?:lk\.[A-Za-z0-9.-]+|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}))",
        url,
        re.I,
    )
    if m:
        return m.group(1)
    m = re.search(r"(lk\.[A-Za-z0-9.-]+)", url, re.I)
    if m:
        return m.group(1)
    return None


def _fetch_yandex_tracks_by_uuid(pl_uuid: str, timeout: int = 30) -> list[Song]:
    headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept-Language": "ru-RU,ru;q=0.9"}
    api_url = f"https://api.music.yandex.net/playlist/{pl_uuid}"
    resp = requests.get(api_url, headers=headers, timeout=timeout)
    resp.raise_for_status()
    return _songs_from_yandex_json(resp.json())


def _songs_from_yandex_html(html: str) -> list[Song]:
    songs: list[Song] = []
    seen: set[tuple[str, str]] = set()
    pattern = r'"title":"((?:[^"\\]|\\.)*)","trackSource":"[^"]*","durationMs":(\d+)'
    for m in re.finditer(pattern, html):
        title_raw = m.group(1)
        try:
            title = json.loads(f'"{title_raw}"')
        except Exception:
            title = title_raw.replace('\\"', '"')
        dur_ms = int(m.group(2))
        start = max(0, m.start() - 3000)
        before = html[start:m.start()]
        artist_names: list[str] = []
        ams = list(re.finditer(r'"artists":\[(.*?)\]', before, re.DOTALL))
        if ams:
            a_chunk = ams[-1].group(1)
            for nm in re.finditer(r'"name":"((?:[^"\\]|\\.)*)"', a_chunk):
                try:
                    artist_names.append(json.loads(f'"{nm.group(1)}"'))
                except Exception:
                    artist_names.append(nm.group(1).replace('\\"', '"'))
        artist = ", ".join([a for a in artist_names if a])
        key = (title.strip().lower(), artist.strip().lower())
        if not title.strip() or key in seen:
            continue
        seen.add(key)
        dur_s = dur_ms // 1000
        duration = f"{dur_s // 60}:{dur_s % 60:02d}" if dur_ms else ""
        songs.append(Song(title=title.strip(), artist=artist.strip(), duration=duration))
    return songs


def fetch_yandex_playlist(url: str, timeout: int = 20) -> list[Song]:
    headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept-Language": "ru-RU,ru;q=0.9"}

    m = re.search(r"/iframe/playlist/([^/?#]+)/(\d+)", url)
    if m:
        url = f"https://music.yandex.ru/users/{m.group(1)}/playlists/{m.group(2)}"

    pl_uuid = _extract_playlist_uuid(url)
    owner, kind = _extract_yandex_owner_kind(url)

    if pl_uuid:
        try:
            songs = _fetch_yandex_tracks_by_uuid(pl_uuid, timeout=max(timeout, 30))
            if songs:
                return songs
        except Exception:
            pass

    if owner and kind:
        try:
            songs = _fetch_yandex_tracks_api(owner, kind, timeout=max(timeout, 30))
            if songs:
                return songs
        except Exception:
            pass

    try:
        resp = requests.get(url, headers=headers, timeout=timeout)
        resp.raise_for_status()
        html = resp.text
    except Exception as exc:
        if (owner and kind) or pl_uuid:
            raise ValueError(f"Не удалось загрузить плейлист Яндекс Музыки: {exc}")
        raise ValueError(f"Не удалось загрузить страницу плейлиста: {exc}")

    if not owner or not kind:
        owner, kind = _extract_yandex_owner_kind(url, html)

    if owner and kind:
        try:
            songs = _fetch_yandex_tracks_api(owner, kind, timeout=max(timeout, 30))
            if songs:
                return songs
        except Exception:
            pass

    songs = _songs_from_yandex_html(html)
    if not songs:
        raise ValueError("Не удалось извлечь треки. Проверьте, что плейлист публичный.")
    return songs


class Downloader:
    def __init__(
        self,
        output_dir: str,
        timeout: int = 15,
        retries: int = 2,
        skip_existing: bool = True,
        log: Optional[Callable[[str], None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
    ):
        self.output_dir = output_dir
        self.timeout = timeout
        self.retries = retries
        self.skip_existing = skip_existing
        self.log = log or (lambda _: None)
        self.is_cancelled = is_cancelled or (lambda: False)
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": DEFAULT_USER_AGENT})
        self.sites = [
            {
                "name": "HitMotop",
                "search_base_url": "https://rus.hitmotop.com/search?q={query}",
                "download_selectors": [
                    ".song-link > a[href]",
                    "a.track-download[href]",
                    "a[href*='/get/music/']",
                ],
            },
            {
                "name": "Zvukofon",
                "search_base_url": "https://muz.zvukofon.com/music/{query}",
                "download_selectors": [
                    ".topcharts__item-info-btn_download",
                    "a.download[href]",
                    "a[href*='download']",
                ],
            },
            {
                "name": "Drivemusic",
                "search_base_url": "https://drivemusic.me/search?q={query}",
                "download_selectors": [
                    "a.music-download[href]",
                    "a[href*='/download/']",
                    ".song-item a[href$='.mp3']",
                ],
            },
            {
                "name": "Muzofond",
                "search_base_url": "https://muzofond.fm/search/{query}",
                "download_selectors": ["a.download[href]", "a[href*='/download/']", ".play-btn[href]"],
            },
            {
                "name": "SoundPool",
                "search_base_url": "https://soundpool.me/search?q={query}",
                "download_selectors": ["a.download[href]", "a[href*='download']", "a[href$='.mp3']"],
            },
        ]

    def _check_cancel(self) -> None:
        if self.is_cancelled():
            raise DownloadCancelled()

    def _request(self, url: str, **kwargs) -> requests.Response:
        last_exc: Exception | None = None
        for attempt in range(1, self.retries + 2):
            self._check_cancel()
            try:
                resp = self.session.get(url, timeout=self.timeout, **kwargs)
                resp.raise_for_status()
                return resp
            except requests.RequestException as exc:
                last_exc = exc
                if attempt <= self.retries:
                    self.log(f"  Повтор {attempt}/{self.retries}: {exc}")
        raise last_exc  # type: ignore[misc]

    def _target_path(self, song: Song) -> str:
        base = sanitize_filename(song.display_name)
        return os.path.join(self.output_dir, base + ".mp3")

    def download_song(self, song: Song) -> DownloadResult:
        self._check_cancel()
        os.makedirs(self.output_dir, exist_ok=True)
        target = self._target_path(song)
        if self.skip_existing and os.path.exists(target):
            self.log(f"[SKIP] Уже есть: {os.path.basename(target)}")
            return DownloadResult(song=song, ok=True, path=target, message="Уже существует")

        query = quote_plus(song.query)
        last_error = "Не найдено"
        for site in self.sites:
            self._check_cancel()
            name = site["name"]
            url = site["search_base_url"].format(query=query)
            self.log(f"  [{name}] Поиск...")
            try:
                resp = self._request(url)
                soup = BeautifulSoup(resp.text, "html.parser")
                selectors = site.get("download_selectors") or [site.get("download_selector", "")]
                href = ""
                for sel in selectors:
                    if not sel:
                        continue
                    links = soup.select(sel)
                    if links:
                        href = (links[0].get("href") or "").strip()
                        if href:
                            break
                if not href:
                    for a in soup.select("a[href]"):
                        h = (a.get("href") or "").strip()
                        hl = h.lower()
                        if any(k in hl for k in [".mp3", "download", "/get/", "/file/"]):
                            href = h
                            break
                if not href:
                    last_error = f"Не найдено: {name}"
                    continue
                download_url = urljoin(resp.url, href)
                self.log(f"  [{name}] Скачивание...")
                with self._request(download_url, stream=True) as media:
                    ctype = (media.headers.get("Content-Type") or "").lower()
                    if "text/html" in ctype:
                        last_error = f"HTML вместо аудио: {name}"
                        continue
                    tmp_path = target + ".part"
                    with open(tmp_path, "wb") as f:
                        for chunk in media.iter_content(chunk_size=8192):
                            self._check_cancel()
                            if chunk:
                                f.write(chunk)
                    os.replace(tmp_path, target)
                self.log(f"  [OK] {os.path.basename(target)}")
                return DownloadResult(song=song, ok=True, source=name, path=target, message="Скачано")
            except DownloadCancelled:
                raise
            except Exception as exc:
                last_error = str(exc)
                self.log(f"  [{name}] Ошибка: {exc}")
                try:
                    part = target + ".part"
                    if os.path.exists(part):
                        os.remove(part)
                except OSError:
                    pass
        return DownloadResult(song=song, ok=False, message=last_error)
