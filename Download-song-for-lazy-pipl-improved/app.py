import csv
import json
import os
import queue
import re
import threading
import tkinter as tk
from dataclasses import dataclass
from tkinter import filedialog, messagebox, ttk

import customtkinter as ctk
from typing import Callable, Optional
from urllib.parse import quote_plus, urljoin, urlparse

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


@dataclass
class DownloadResult:
    song: Song
    ok: bool
    source: str = ""
    path: str = ""
    message: str = ""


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

    # iframe src=...
    m = re.search(r'src\s*=\s*["\']([^"\']+)["\']', raw, re.I)
    if m and "music.yandex" in m.group(1).lower():
        return m.group(1).strip()

    # any URL containing music.yandex
    m = re.search(r'(https?://[^\s"\'<>]+)', raw, re.I)
    if m and "music.yandex" in m.group(1).lower():
        return m.group(1).rstrip(")>.,\"'")

    # url without scheme
    m = re.search(r'((?:www\.)?music\.yandex\.[^\s"\'<>]+)', raw, re.I)
    if m:
        return "https://" + m.group(1).lstrip("/").rstrip(")>.,\"'")

    # owner/kind like Nelamu11/3
    m = re.fullmatch(r'([A-Za-z0-9_.@-]+)/(\d+)', raw)
    if m:
        return f"https://music.yandex.ru/users/{m.group(1)}/playlists/{m.group(2)}"

    # last resort: if it looks like a yandex playlist path/id
    if "music.yandex" in raw.lower():
        cleaned = re.sub(r'[\s<>"\']', '', raw)
        if cleaned.startswith("http"):
            return cleaned
    raise ValueError("Не удалось найти ссылку/iframe Яндекс Музыки")


def _extract_yandex_owner_kind(url: str, html: str = "") -> tuple[str | None, str | None]:
    # from URL patterns
    m = re.search(r"/users/([^/?#]+)/playlists/(\d+)", url)
    if m:
        return m.group(1), m.group(2)
    m = re.search(r"/iframe/playlist/([^/?#]+)/(\d+)", url)
    if m:
        return m.group(1), m.group(2)
    # from html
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


def _fetch_yandex_tracks_api(owner: str, kind: str, timeout: int = 30) -> list[Song]:
    headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept-Language": "ru-RU,ru;q=0.9"}
    api_url = f"https://api.music.yandex.net/users/{owner}/playlists/{kind}"
    resp = requests.get(api_url, headers=headers, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    result = data.get("result", data)
    if isinstance(result, list):
        result = result[0] if result else {}
    tracks = result.get("tracks", []) if isinstance(result, dict) else []
    songs: list[Song] = []
    seen = set()
    for item in tracks:
        tr = item.get("track") if isinstance(item, dict) and "track" in item else item
        if not isinstance(tr, dict):
            continue
        title = str(tr.get("title") or "").strip()
        artists = []
        for a in tr.get("artists") or []:
            if isinstance(a, dict):
                name = str(a.get("name") or "").strip()
                if name:
                    artists.append(name)
        artist = ", ".join(artists)
        key = (title.lower(), artist.lower())
        if not title or key in seen:
            continue
        seen.add(key)
        dur_ms = int(tr.get("durationMs") or 0)
        dur_s = dur_ms // 1000
        duration = f"{dur_s//60}:{dur_s%60:02d}" if dur_ms else ""
        songs.append(Song(title=title, artist=artist, duration=duration))
    return songs


def _extract_playlist_uuid(url: str) -> str | None:
    m = re.search(r"/playlists?/((?:lk\.[A-Za-z0-9.-]+|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}))", url, re.I)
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
    data = resp.json()
    result = data.get("result", data)
    if isinstance(result, list):
        result = result[0] if result else {}
    tracks = result.get("tracks", []) if isinstance(result, dict) else []
    songs: list[Song] = []
    seen = set()
    for item in tracks:
        tr = item.get("track") if isinstance(item, dict) and "track" in item else item
        if not isinstance(tr, dict):
            continue
        title = str(tr.get("title") or "").strip()
        artists = []
        for a in tr.get("artists") or []:
            if isinstance(a, dict):
                name = str(a.get("name") or "").strip()
                if name:
                    artists.append(name)
        artist = ", ".join(artists)
        key = (title.lower(), artist.lower())
        if not title or key in seen:
            continue
        seen.add(key)
        dur_ms = int(tr.get("durationMs") or 0)
        dur_s = dur_ms // 1000
        duration = f"{dur_s//60}:{dur_s%60:02d}" if dur_ms else ""
        songs.append(Song(title=title, artist=artist, duration=duration))
    return songs


def fetch_yandex_playlist(url: str, timeout: int = 20) -> list[Song]:
    headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept-Language": "ru-RU,ru;q=0.9"}
    orig_url = url
    # Normalize iframe URL to a page URL where possible
    m = re.search(r"/iframe/playlist/([^/?#]+)/(\d+)", url)
    if m:
        url = f"https://music.yandex.ru/users/{m.group(1)}/playlists/{m.group(2)}"

    pl_uuid = _extract_playlist_uuid(url)
    html = ""
    owner, kind = _extract_yandex_owner_kind(url)

    # Try UUID API (works for lk.* playlists)
    if pl_uuid:
        try:
            songs = _fetch_yandex_tracks_by_uuid(pl_uuid, timeout=max(timeout, 30))
            if songs:
                return songs
        except Exception:
            pass

    # Try API first if we know owner/kind
    if owner and kind:
        try:
            songs = _fetch_yandex_tracks_api(owner, kind, timeout=max(timeout, 30))
            if songs:
                return songs
        except Exception:
            pass

    # Fetch page for owner/kind detection and/or HTML fallback
    try:
        resp = requests.get(url, headers=headers, timeout=timeout)
        resp.raise_for_status()
        html = resp.text
    except Exception as e:
        if owner and kind or pl_uuid:
            # we already tried APIs; report API/page failure
            raise ValueError(f"Не удалось загрузить плейлист Яндекс Музыки: {e}")
        raise ValueError(f"Не удалось загрузить страницу плейлиста: {e}")

    if not owner or not kind:
        owner, kind = _extract_yandex_owner_kind(url, html)

    if owner and kind:
        try:
            songs = _fetch_yandex_tracks_api(owner, kind, timeout=max(timeout, 30))
            if songs:
                return songs
        except Exception:
            pass

    # HTML fallback (may return partial list)
    songs: list[Song] = []
    seen = set()
    for m in re.finditer(r'"title":"((?:[^"\\]|\\.)*)","trackSource":"[^"]*","durationMs":(\d+)', html):
        title_raw = m.group(1)
        try:
            title = json.loads(f'"{title_raw}"')
        except Exception:
            title = title_raw.replace('\\"', '"')
        dur_ms = int(m.group(2))
        start = max(0, m.start() - 3000)
        before = html[start:m.start()]
        artist_names = []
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
        duration = f"{dur_s//60}:{dur_s%60:02d}" if dur_ms else ""
        songs.append(Song(title=title.strip(), artist=artist.strip(), duration=duration))

    if not songs:
        raise ValueError("Не удалось извлечь треки. Проверьте, что плейлист публичный.")
    return songs

class Downloader:
    def __init__(self, output_dir: str, timeout: int = 15, retries: int = 2,
                 skip_existing: bool = True, log: Optional[Callable[[str], None]] = None,
                 is_cancelled: Optional[Callable[[], bool]] = None):
        self.output_dir = output_dir
        self.timeout = timeout
        self.retries = retries
        self.skip_existing = skip_existing
        self.log = log or (lambda _: None)
        self.is_cancelled = is_cancelled or (lambda: False)
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": DEFAULT_USER_AGENT})
        self.sites = [
            {"name": "HitMotop", "search_base_url": "https://rus.hitmotop.com/search?q={query}",
             "download_selector": ".song-link > a[href]"},
            {"name": "Zvukofon", "search_base_url": "https://muz.zvukofon.com/music/{query}",
             "download_selector": ".topcharts__item-info-btn_download"},
        ]

    def _check_cancel(self):
        if self.is_cancelled():
            raise DownloadCancelled()

    def _request(self, url: str, **kwargs) -> requests.Response:
        last_exc = None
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
                links = soup.select(site["download_selector"])
                if not links:
                    last_error = f"Не найдено: {name}"
                    continue
                href = (links[0].get("href") or "").strip()
                if not href:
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



# ----------------------------- GUI -----------------------------

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

ACCENT = "#22c55e"
ACCENT_HOVER = "#16a34a"
DANGER = "#ef4444"
DANGER_HOVER = "#dc2626"
SURFACE = "#111827"
SURFACE2 = "#0b1220"
CARD = "#182235"
MUTED = "#94a3b8"
TEXT = "#e5e7eb"


class SplashScreen(ctk.CTkToplevel):
    def __init__(self, master):
        super().__init__(master)
        self.overrideredirect(True)
        self.configure(fg_color=SURFACE2)
        w, h = 520, 300
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        x = (sw - w) // 2
        y = (sh - h) // 2
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.attributes("-alpha", 0.0)

        self.card = ctk.CTkFrame(self, corner_radius=20, fg_color=CARD, border_width=1, border_color="#243247")
        self.card.pack(fill="both", expand=True, padx=12, pady=12)

        ctk.CTkLabel(self.card, text="🎵", font=ctk.CTkFont(size=42)).pack(pady=(34, 6))
        ctk.CTkLabel(self.card, text=APP_TITLE, font=ctk.CTkFont(size=24, weight="bold"), text_color=TEXT).pack()
        ctk.CTkLabel(self.card, text="Подготовка интерфейса...", font=ctk.CTkFont(size=13), text_color=MUTED).pack(pady=(6, 18))

        self.bar = ctk.CTkProgressBar(self.card, width=360, height=12, corner_radius=8)
        self.bar.pack(pady=(0, 10))
        self.bar.set(0)
        self.status = ctk.CTkLabel(self.card, text="Загрузка модулей", font=ctk.CTkFont(size=12), text_color=MUTED)
        self.status.pack()

        self._dots = 0
        self._progress = 0.0
        self._pulse = 0
        self._fade_in()

    def _fade_in(self):
        a = float(self.attributes("-alpha"))
        if a < 1.0:
            self.attributes("-alpha", min(1.0, a + 0.08))
            self.after(16, self._fade_in)
        else:
            self._animate()

    def _animate(self):
        self._dots = (self._dots + 1) % 4
        self.status.configure(text="Загрузка модулей" + "." * self._dots)
        self._progress = min(1.0, self._progress + 0.035)
        self.bar.set(self._progress)
        # subtle pulse by changing border color
        self._pulse += 1
        glow = 36 + (self._pulse % 20)
        self.card.configure(border_color=f"#24{glow:02x}47")
        if self._progress < 1.0:
            self.after(60, self._animate)
        else:
            self.status.configure(text="Готово!")
            self.after(250, self._fade_out)

    def _fade_out(self):
        a = float(self.attributes("-alpha"))
        if a > 0:
            self.attributes("-alpha", max(0.0, a - 0.08))
            self.after(16, self._fade_out)
        else:
            self.destroy()


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1180x780")
        self.minsize(1020, 680)
        self.configure(fg_color=SURFACE2)

        self.input_path = tk.StringVar()
        self.output_path = tk.StringVar(value=os.path.join(os.getcwd(), "downloads"))
        self.yandex_input = tk.StringVar()
        self.skip_existing = tk.BooleanVar(value=True)
        self.timeout_var = tk.IntVar(value=15)
        self.retries_var = tk.IntVar(value=2)
        self.status_var = tk.StringVar(value="Готов к работе")

        self._queue: queue.Queue = queue.Queue()
        self._worker: Optional[threading.Thread] = None
        self._cancel = threading.Event()
        self._total = self._done = self._ok = self._fail = 0
        self._songs: list[Song] = []

        self._build_ui()
        self.after(100, self._poll_queue)
        self._animate_status()
        self._target_progress = 0.0
        self._display_progress = 0.0
        self._toast_job = None
        self._toast = ctk.CTkLabel(self, text="", font=ctk.CTkFont(size=12, weight="bold"),
                                   text_color=TEXT, fg_color="#1d4ed8", corner_radius=12, padx=14, pady=8)
        self._toast.place_forget()
        self.after(30, self._smooth_progress_tick)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 8))
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(header, text=APP_TITLE, font=ctk.CTkFont(size=28, weight="bold"), text_color=TEXT).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(header, text="Импорт из Яндекс Музыки • файлы • скачивание • standalone EXE", font=ctk.CTkFont(size=13), text_color=MUTED).grid(row=1, column=0, sticky="w", pady=(2,0))
        self.badge = ctk.CTkLabel(header, text="● READY", font=ctk.CTkFont(size=12, weight="bold"), text_color=ACCENT, fg_color="#052e16", corner_radius=20, padx=12, pady=6)
        self.badge.grid(row=0, column=1, rowspan=2, sticky="e")

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 10))
        top.grid_columnconfigure((0,1), weight=1)

        src = ctk.CTkFrame(top, corner_radius=18, fg_color=CARD, border_width=1, border_color="#243247")
        src.grid(row=0, column=0, sticky="nsew", padx=(0,8))
        src.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(src, text="Источники", font=ctk.CTkFont(size=16, weight="bold"), text_color=TEXT).grid(row=0, column=0, sticky="w", padx=16, pady=(14,8))

        ctk.CTkLabel(src, text="Файл списка (.txt/.csv)", font=ctk.CTkFont(size=12), text_color=MUTED).grid(row=1, column=0, sticky="w", padx=16)
        fr = ctk.CTkFrame(src, fg_color="transparent")
        fr.grid(row=2, column=0, sticky="ew", padx=16, pady=(4,10))
        fr.grid_columnconfigure(0, weight=1)
        ctk.CTkEntry(fr, textvariable=self.input_path, height=38, corner_radius=10).grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(fr, text="Обзор", width=90, height=38, corner_radius=10, command=self._pick_input).grid(row=0, column=1, padx=(8,0))
        ctk.CTkButton(fr, text="Загрузить", width=110, height=38, corner_radius=10, fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#052e16", command=self.load_file).grid(row=0, column=2, padx=(8,0))

        ctk.CTkLabel(src, text="Яндекс Музыка: ссылка или iframe HTML", font=ctk.CTkFont(size=12), text_color=MUTED).grid(row=3, column=0, sticky="w", padx=16)
        yr = ctk.CTkFrame(src, fg_color="transparent")
        yr.grid(row=4, column=0, sticky="ew", padx=16, pady=(4,6))
        yr.grid_columnconfigure(0, weight=1)
        self.yandex_entry = ctk.CTkEntry(yr, textvariable=self.yandex_input, height=38, corner_radius=10, placeholder_text="Вставьте ссылку или <iframe ...>")
        self.yandex_entry.grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(yr, text="Вставить", width=90, height=38, corner_radius=10, command=self._paste_yandex).grid(row=0, column=1, padx=(8,0))
        ctk.CTkButton(yr, text="Импортировать", width=130, height=38, corner_radius=10, fg_color="#3b82f6", hover_color="#2563eb", command=self.import_yandex).grid(row=0, column=2, padx=(8,0))
        ctk.CTkLabel(src, text="Поддержка публичных плейлистов, включая lk... ссылки", font=ctk.CTkFont(size=11), text_color="#64748b").grid(row=5, column=0, sticky="w", padx=16, pady=(0,14))

        out = ctk.CTkFrame(top, corner_radius=18, fg_color=CARD, border_width=1, border_color="#243247")
        out.grid(row=0, column=1, sticky="nsew", padx=(8,0))
        out.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(out, text="Скачивание", font=ctk.CTkFont(size=16, weight="bold"), text_color=TEXT).grid(row=0, column=0, sticky="w", padx=16, pady=(14,8))

        ctk.CTkLabel(out, text="Папка сохранения", font=ctk.CTkFont(size=12), text_color=MUTED).grid(row=1, column=0, sticky="w", padx=16)
        orow = ctk.CTkFrame(out, fg_color="transparent")
        orow.grid(row=2, column=0, sticky="ew", padx=16, pady=(4,10))
        orow.grid_columnconfigure(0, weight=1)
        ctk.CTkEntry(orow, textvariable=self.output_path, height=38, corner_radius=10).grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(orow, text="Обзор", width=90, height=38, corner_radius=10, command=self._pick_output).grid(row=0, column=1, padx=(8,0))
        ctk.CTkButton(orow, text="Открыть", width=90, height=38, corner_radius=10, command=self._open_output).grid(row=0, column=2, padx=(8,0))

        srow = ctk.CTkFrame(out, fg_color="transparent")
        srow.grid(row=3, column=0, sticky="ew", padx=16, pady=(6,6))
        ctk.CTkCheckBox(srow, text="Пропускать существующие", variable=self.skip_existing).pack(side="left")
        ctk.CTkLabel(srow, text="Таймаут", text_color=MUTED).pack(side="left", padx=(16,6))
        ctk.CTkEntry(srow, textvariable=self.timeout_var, width=70, height=32).pack(side="left")
        ctk.CTkLabel(srow, text="Повторы", text_color=MUTED).pack(side="left", padx=(12,6))
        ctk.CTkEntry(srow, textvariable=self.retries_var, width=70, height=32).pack(side="left")

        actions = ctk.CTkFrame(out, fg_color="transparent")
        actions.grid(row=4, column=0, sticky="ew", padx=16, pady=(10,16))
        self.start_btn = ctk.CTkButton(actions, text="▶ Скачать все", height=40, corner_radius=12, fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#052e16", font=ctk.CTkFont(weight="bold"), command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ctk.CTkButton(actions, text="■ Стоп", height=40, corner_radius=12, fg_color=DANGER, hover_color=DANGER_HOVER, command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=(8,0))
        ctk.CTkButton(actions, text="Копировать лог", height=40, corner_radius=12, command=self._copy_log).pack(side="left", padx=(8,0))
        ctk.CTkButton(actions, text="Очистить", height=40, corner_radius=12, fg_color="#334155", hover_color="#475569", command=self._clear_songs).pack(side="left", padx=(8,0))

        main = ctk.CTkFrame(self, fg_color="transparent")
        main.grid(row=2, column=0, sticky="nsew", padx=18, pady=(0,16))
        main.grid_columnconfigure(0, weight=1)
        main.grid_rowconfigure(2, weight=1)

        status_row = ctk.CTkFrame(main, fg_color="transparent")
        status_row.grid(row=0, column=0, sticky="ew", pady=(0,6))
        status_row.grid_columnconfigure(0, weight=1)
        self.status_label = ctk.CTkLabel(status_row, textvariable=self.status_var, text_color=MUTED, font=ctk.CTkFont(size=12))
        self.status_label.grid(row=0, column=0, sticky="w")
        self.count_label = ctk.CTkLabel(status_row, text="Треков: 0", text_color=MUTED, font=ctk.CTkFont(size=12))
        self.count_label.grid(row=0, column=1, sticky="e")

        self.progress = ctk.CTkProgressBar(main, height=14, corner_radius=8)
        self.progress.grid(row=1, column=0, sticky="ew", pady=(0,10))
        self._target_progress = 0.0; self._display_progress = 0.0; self.progress.set(0)

        bottom = ctk.CTkFrame(main, fg_color="transparent")
        bottom.grid(row=2, column=0, sticky="nsew")
        bottom.grid_columnconfigure(0, weight=3)
        bottom.grid_columnconfigure(1, weight=2)
        bottom.grid_rowconfigure(0, weight=1)

        table_card = ctk.CTkFrame(bottom, corner_radius=18, fg_color=CARD, border_width=1, border_color="#243247")
        table_card.grid(row=0, column=0, sticky="nsew", padx=(0,8))
        table_card.grid_rowconfigure(1, weight=1)
        table_card.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(table_card, text="Треки / Результаты", font=ctk.CTkFont(size=15, weight="bold"), text_color=TEXT).grid(row=0, column=0, sticky="w", padx=14, pady=(12,6))

        table_wrap = ctk.CTkFrame(table_card, fg_color="transparent")
        table_wrap.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0,12))
        table_wrap.grid_rowconfigure(0, weight=1)
        table_wrap.grid_columnconfigure(0, weight=1)
        # Use tk.Treeview inside CTk for table; styled dark
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Dark.Treeview", background="#0f172a", fieldbackground="#0f172a", foreground=TEXT, rowheight=30, borderwidth=0)
        style.configure("Dark.Treeview.Heading", background="#111827", foreground=MUTED, font=("Segoe UI Semibold", 10))
        style.map("Dark.Treeview", background=[("selected", "#2563eb")], foreground=[("selected", "white")])
        cols = ("status", "track", "source", "message")
        self.tree = ttk.Treeview(table_wrap, columns=cols, show="headings", style="Dark.Treeview")
        for c, t, w, a in [("status","Статус",90,"center"), ("track","Трек",420,"w"), ("source","Источник",100,"center"), ("message","Сообщение",280,"w")]:
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor=a)
        tscroll = ttk.Scrollbar(table_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=tscroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        tscroll.grid(row=0, column=1, sticky="ns")

        log_card = ctk.CTkFrame(bottom, corner_radius=18, fg_color=CARD, border_width=1, border_color="#243247")
        log_card.grid(row=0, column=1, sticky="nsew", padx=(8,0))
        log_card.grid_rowconfigure(2, weight=1)
        log_card.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(log_card, text="Лог", font=ctk.CTkFont(size=15, weight="bold"), text_color=TEXT).grid(row=0, column=0, sticky="w", padx=14, pady=(12,6))
        lbar = ctk.CTkFrame(log_card, fg_color="transparent")
        lbar.grid(row=1, column=0, sticky="ew", padx=12)
        ctk.CTkButton(lbar, text="Копировать", width=100, height=30, command=self._copy_log).pack(side="left")
        ctk.CTkButton(lbar, text="Выделить всё", width=100, height=30, command=self._select_all_log).pack(side="left", padx=(6,0))
        ctk.CTkButton(lbar, text="Очистить", width=90, height=30, fg_color="#334155", hover_color="#475569", command=self._clear_log).pack(side="left", padx=(6,0))

        self.log_text = tk.Text(log_card, wrap="word", bg="#0f172a", fg=TEXT, insertbackground=TEXT,
                                relief="flat", bd=0, font=("Consolas", 10), padx=10, pady=10)
        self.log_text.grid(row=2, column=0, sticky="nsew", padx=12, pady=(8,12))
        self.log_text.bind("<Key>", self._on_log_key)
        self.log_text.bind("<Control-a>", lambda e: (self._select_all_log(), "break")[1])
        self.log_text.bind("<Control-A>", lambda e: (self._select_all_log(), "break")[1])
        self._log_menu = tk.Menu(self.log_text, tearoff=0)
        self._log_menu.add_command(label="Копировать", command=self._copy_log_selection)
        self._log_menu.add_command(label="Выделить всё", command=self._select_all_log)
        self._log_menu.add_command(label="Копировать весь лог", command=self._copy_log)
        self.log_text.bind("<Button-3>", self._show_log_menu)

    # ----------------------- animations/helpers -----------------------
        self._target_progress = 0.0
        self._display_progress = 0.0
        self._toast_job = None
        self._toast = ctk.CTkLabel(self, text="", font=ctk.CTkFont(size=12, weight="bold"),
                                   text_color=TEXT, fg_color="#1d4ed8", corner_radius=12, padx=14, pady=8)
        self._toast.place_forget()
        self.after(30, self._smooth_progress_tick)

    def _animate_status(self):
        if self._worker and self._worker.is_alive():
            cur = self.badge.cget("text_color")
            self.badge.configure(text_color="#86efac" if cur == ACCENT else ACCENT)
        self.after(500, self._animate_status)

    def _set_badge(self, text, color, bg):
        self.badge.configure(text=text, text_color=color, fg_color=bg)

    def _smooth_progress_tick(self):
        # interpolate displayed progress toward target for smooth animation
        diff = self._target_progress - self._display_progress
        if abs(diff) > 0.001:
            step = diff * 0.18
            if abs(step) < 0.002:
                step = 0.002 if diff > 0 else -0.002
            self._display_progress += step
            if (diff > 0 and self._display_progress > self._target_progress) or (diff < 0 and self._display_progress < self._target_progress):
                self._display_progress = self._target_progress
            try:
                self.progress.set(max(0.0, min(1.0, self._display_progress)))
            except Exception:
                pass
        self.after(30, self._smooth_progress_tick)

    def _on_close(self):
        try:
            self._cancel.set()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass
        # Hard exit to ensure background threads/processes don't keep app alive
        os._exit(0)

    def show_toast(self, text, color="#1d4ed8", duration=1800):
        try:
            if self._toast_job:
                self.after_cancel(self._toast_job)
        except Exception:
            pass
        self._toast.configure(text=text, fg_color=color)
        self._toast.place(relx=0.5, rely=0.97, anchor="s")
        self._toast.lift()
        self._toast_job = self.after(duration, lambda: self._toast.place_forget())

    def fade_in(self, step=0.08):
        try:
            a = float(self.attributes("-alpha"))
        except Exception:
            a = 1.0
        if a < 1.0:
            self.attributes("-alpha", min(1.0, a + step))
            self.after(16, lambda: self.fade_in(step))

    def _log(self, msg: str):
        self._queue.put(("log", msg))

    def _set_running(self, running: bool):
        self.start_btn.configure(state="disabled" if running else "normal")
        self.stop_btn.configure(state="normal" if running else "disabled")
        if running:
            self._set_badge("● RUNNING", ACCENT, "#052e16")
        else:
            self._set_badge("● READY", ACCENT, "#052e16")

    def _pick_input(self):
        path = filedialog.askopenfilename(title="Список треков", filetypes=[("Text/CSV", "*.txt *.csv"), ("All", "*.*")])
        if path:
            self.input_path.set(path)

    def _pick_output(self):
        path = filedialog.askdirectory(title="Папка для сохранения")
        if path:
            self.output_path.set(path)

    def _open_output(self):
        path = self.output_path.get().strip()
        if not path:
            return
        os.makedirs(path, exist_ok=True)
        try:
            os.startfile(path)  # type: ignore[attr-defined]
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc))

    def _paste_yandex(self):
        try:
            text = self.clipboard_get()
        except Exception:
            text = ""
        if text:
            self.yandex_input.set(text.strip())
            self._log("Вставлено из буфера обмена")
            try:
                self.yandex_entry.icursor("end")
            except Exception:
                pass

    def _on_log_key(self, event):
        if event.state & 0x4 and event.keysym.lower() in ("c", "a", "insert"):
            return None
        if event.keysym in ("Left","Right","Up","Down","Home","End","Prior","Next","Shift_L","Shift_R","Control_L","Control_R"):
            return None
        return "break"

    def _show_log_menu(self, event):
        try:
            self.log_text.focus_set()
            self._log_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._log_menu.grab_release()

    def _copy_log_selection(self):
        try:
            sel = self.log_text.get("sel.first", "sel.last")
        except Exception:
            sel = ""
        if sel:
            self.clipboard_clear()
            self.clipboard_append(sel)
            self.status_var.set("Скопировано выделение лога")

    def _select_all_log(self):
        self.log_text.tag_add("sel", "1.0", "end-1c")
        self.log_text.mark_set("insert", "1.0")
        self.log_text.see("insert")
        return "break"

    def _copy_log(self):
        content = self.log_text.get("1.0", "end-1c")
        if content.strip():
            self.clipboard_clear()
            self.clipboard_append(content)
            self.status_var.set("Лог скопирован в буфер обмена")

    def _clear_log(self):
        self.log_text.delete("1.0", "end")

    def _clear_songs(self):
        if self._worker and self._worker.is_alive():
            return
        self._songs = []
        for item in self.tree.get_children():
            self.tree.delete(item)
        self.count_label.configure(text="Треков: 0")
        self.status_var.set("Список очищен")
        self._target_progress = 0.0; self._display_progress = 0.0; self.progress.set(0)

    def _populate_songs(self, songs: list[Song]):
        self._songs = songs
        for item in self.tree.get_children():
            self.tree.delete(item)
        for s in songs:
            self.tree.insert("", "end", values=("READY", s.display_name, "", s.duration))
        self.count_label.configure(text=f"Треков: {len(songs)}")
        self.status_var.set(f"Загружено треков: {len(songs)}")

    # ----------------------- actions -----------------------
    def load_file(self):
        path = self.input_path.get().strip()
        if not path or not os.path.isfile(path):
            messagebox.showwarning(APP_TITLE, "Выберите файл .txt/.csv")
            return
        try:
            songs = read_songs(path)
        except Exception as exc:
            messagebox.showerror(APP_TITLE, f"Ошибка чтения файла:\n{exc}")
            return
        if not songs:
            messagebox.showwarning(APP_TITLE, "Треки не найдены в файле")
            return
        self._populate_songs(songs)
        self._log(f"Загружен файл: {path} ({len(songs)} треков)")
        self.show_toast(f"Загружено {len(songs)} треков", "#16a34a")

    def import_yandex(self):
        raw = self.yandex_input.get().strip()
        if not raw:
            messagebox.showwarning(APP_TITLE, "Вставьте ссылку на плейлист Яндекс Музыки или iframe HTML")
            return
        self.status_var.set("Импорт из Яндекс Музыки...")
        self._set_badge("● IMPORT", "#60a5fa", "#0c2d57")
        self._log("Импорт плейлиста Яндекс Музыки...")

        def worker():
            try:
                url = parse_yandex_input(raw)
                self._queue.put(("log", f"URL: {url}"))
                songs = fetch_yandex_playlist(url)
                self._queue.put(("yandex_songs", songs))
            except Exception as exc:
                self._queue.put(("yandex_error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def start(self):
        if self._worker and self._worker.is_alive():
            return
        songs = list(self._songs)
        if not songs:
            path = self.input_path.get().strip()
            if path and os.path.isfile(path):
                try:
                    songs = read_songs(path)
                    self._populate_songs(songs)
                except Exception:
                    pass
        if not songs:
            messagebox.showwarning(APP_TITLE, "Нет треков. Загрузите файл или импортируйте плейлист Яндекс Музыки.")
            return
        out_path = self.output_path.get().strip()
        if not out_path:
            messagebox.showwarning(APP_TITLE, "Укажите папку сохранения")
            return

        for item in self.tree.get_children():
            self.tree.delete(item)
        for s in songs:
            self.tree.insert("", "end", values=("...", s.display_name, "", ""))

        self._cancel.clear()
        self._total = len(songs)
        self._done = self._ok = self._fail = 0
        self.progress.set(0)
        self.status_var.set(f"0/{self._total}")
        self._set_running(True)
        self._log(f"Старт: {self._total} треков -> {out_path}")

        timeout = max(5, int(self.timeout_var.get() or 15))
        retries = max(0, int(self.retries_var.get() or 0))
        skip_existing = bool(self.skip_existing.get())
        self._worker = threading.Thread(target=self._run_worker, args=(songs, out_path, timeout, retries, skip_existing), daemon=True)
        self._worker.start()

    def stop(self):
        if self._worker and self._worker.is_alive():
            self._cancel.set()
            self._set_badge("● STOPPING", "#fbbf24", "#422006")
            self._log("Запрошена остановка...")

    def _run_worker(self, songs, out_path, timeout, retries, skip_existing):
        downloader = Downloader(output_dir=out_path, timeout=timeout, retries=retries,
                                skip_existing=skip_existing, log=self._log, is_cancelled=self._cancel.is_set)
        try:
            for idx, song in enumerate(songs):
                if self._cancel.is_set():
                    break
                self._queue.put(("status", f"Скачиваю: {song.display_name}"))
                self._queue.put(("mark", (idx, "RUN", song.display_name, "", "")))
                self._log(f"\n==> {song.display_name}")
                try:
                    result = downloader.download_song(song)
                except DownloadCancelled:
                    break
                except Exception as exc:
                    result = DownloadResult(song=song, ok=False, message=str(exc))
                self._queue.put(("result", (idx, result)))
        finally:
            self._queue.put(("done", self._cancel.is_set()))

    def _poll_queue(self):
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "log":
                    self.log_text.insert("end", str(payload) + "\n")
                    self.log_text.see("end")
                elif kind == "status":
                    self.status_var.set(str(payload))
                elif kind == "mark":
                    idx, st, track, src, msg = payload
                    children = self.tree.get_children()
                    if 0 <= idx < len(children):
                        self.tree.item(children[idx], values=(st, track, src, msg))
                elif kind == "result":
                    idx, res = payload
                    self._done += 1
                    if res.ok:
                        self._ok += 1
                        st = "OK"
                    else:
                        self._fail += 1
                        st = "FAIL"
                    children = self.tree.get_children()
                    if 0 <= idx < len(children):
                        self.tree.item(children[idx], values=(st, res.song.display_name, res.source, res.message))
                    prog = self._done / self._total if self._total else 0
                    self._target_progress = float(prog)
                    self.status_var.set(f"{self._done}/{self._total} | OK: {self._ok} | Ошибки: {self._fail}")
                elif kind == "yandex_songs":
                    songs = payload
                    self._populate_songs(songs)
                    self._set_badge("● READY", ACCENT, "#052e16")
                    self._log(f"Импортировано из Яндекс Музыки: {len(songs)} треков")
                    self.show_toast(f"Импортировано {len(songs)} треков", "#2563eb")
                elif kind == "yandex_error":
                    self.status_var.set("Ошибка импорта Яндекс Музыки")
                    self._set_badge("● ERROR", "#f87171", "#450a0a")
                    self._log(f"Ошибка импорта: {payload}")
                    messagebox.showerror(APP_TITLE, f"Не удалось импортировать плейлист:\n{payload}")
                elif kind == "done":
                    cancelled = bool(payload)
                    self._set_running(False)
                    if cancelled:
                        self.status_var.set(f"Остановлено: {self._done}/{self._total} | OK: {self._ok} | Ошибки: {self._fail}")
                        self._set_badge("● STOPPED", "#fbbf24", "#422006")
                        self._log("\nОстановлено пользователем.")
                    else:
                        self.status_var.set(f"Готово: {self._done}/{self._total} | OK: {self._ok} | Ошибки: {self._fail}")
                        self._set_badge("● DONE", ACCENT, "#052e16")
                        self._log(f"\nГотово. Успешно: {self._ok}, Ошибки: {self._fail}")
                        self.show_toast(f"Готово: {self._ok} OK, {self._fail} ошибок", "#16a34a" if self._fail==0 else "#f59e0b")
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)


def main():
    try:
        from ctypes import windll
        windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    app = App()
    app.withdraw()
    splash = SplashScreen(app)
    app.wait_window(splash)
    try:
        app.deiconify()
        app.lift()
        app.focus_force()
        app.attributes("-alpha", 1.0)
        app.after(200, lambda: (app.deiconify(), app.lift(), app.focus_force()))
    except Exception:
        pass
    app.mainloop()


if __name__ == "__main__":
    main()
