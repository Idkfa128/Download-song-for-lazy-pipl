import csv
import json
import math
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
            {
                "name": "HitMotop",
                "search_base_url": "https://rus.hitmotop.com/search?q={query}",
                "download_selectors": [".song-link > a[href]", "a.track-download[href]", "a[href*='/get/music/']"],
            },
            {
                "name": "Zvukofon",
                "search_base_url": "https://muz.zvukofon.com/music/{query}",
                "download_selectors": [".topcharts__item-info-btn_download", "a.download[href]", "a[href*='download']"],
            },
            {
                "name": "Drivemusic",
                "search_base_url": "https://drivemusic.me/search?q={query}",
                "download_selectors": ["a.music-download[href]", "a[href*='/download/']", ".song-item a[href$='.mp3']"],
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
                    # generic fallback: any obvious audio/download link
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



# ----------------------------- GUI -----------------------------

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

# iOS-inspired dark palette
ACCENT = "#30d158"       # iOS green
ACCENT_HOVER = "#28b84c"
DANGER = "#ff453a"       # iOS red
DANGER_HOVER = "#e03b31"
SURFACE = "#1c1c1e"      # iOS secondary bg
SURFACE2 = "#000000"     # iOS primary bg
CARD = "#1c1c1e"         # iOS card
CARD_ALT = "#2c2c2e"
MUTED = "#8e8e93"        # iOS secondary label
TEXT = "#ffffff"


class SplashScreen(ctk.CTkToplevel):
    def __init__(self, master):
        super().__init__(master)
        self.overrideredirect(True)
        self.configure(fg_color="#050508")
        w, h = 560, 340
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        x = (sw - w) // 2
        y = (sh - h) // 2
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.attributes("-alpha", 0.0)

        self.bg_canvas = tk.Canvas(self, bg="#050508", highlightthickness=0, bd=0)
        self.bg_canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self._bg_phase = 0.0
        self._draw_splash_bg()

        self.card = ctk.CTkFrame(self, corner_radius=28, fg_color="#121218", border_width=1, border_color="#5a5a66")
        self.card.place(relx=0.5, rely=0.5, anchor="center", relwidth=0.88, relheight=0.78)
        self.card_canvas = tk.Canvas(self.card, bg="#121218", highlightthickness=0, bd=0)
        self.card_canvas.place(x=2, y=2, relwidth=1, relheight=1, width=-4, height=-4)
        self.card_canvas.bind("<Configure>", lambda e: self._draw_splash_bg())
        inner = ctk.CTkFrame(self.card, fg_color="transparent")
        inner.place(relx=0, rely=0, relwidth=1, relheight=1)

        ctk.CTkLabel(inner, text="??", font=ctk.CTkFont(size=46)).pack(pady=(38, 6))
        ctk.CTkLabel(inner, text=APP_TITLE, font=ctk.CTkFont(size=26, weight="bold"), text_color=TEXT).pack()
        ctk.CTkLabel(inner, text="Liquid glass interface loading...", font=ctk.CTkFont(size=13), text_color="#b0b0b8").pack(pady=(6, 20))

        self.bar = ctk.CTkProgressBar(inner, width=360, height=12, corner_radius=8, progress_color="#0a84ff")
        self.bar.pack(pady=(0, 10))
        self.bar.set(0)
        self.status = ctk.CTkLabel(inner, text="Loading modules", font=ctk.CTkFont(size=12), text_color=MUTED)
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
        self.status.configure(text="Loading modules" + "." * self._dots)
        self._progress = min(1.0, self._progress + 0.035)
        self.bar.set(self._progress)
        self._pulse += 1
        self._bg_phase = getattr(self, "_bg_phase", 0.0) + 0.08
        glow = 70 + (self._pulse % 30)
        self.card.configure(border_color=f"#6a{glow:02x}d4")
        self._draw_splash_bg()
        if self._progress < 1.0:
            self.after(60, self._animate)
        else:
            self.status.configure(text="Ready!")
            self.after(250, self._fade_out)

    def _fade_out(self):
        a = float(self.attributes("-alpha"))
        if a > 0:
            self.attributes("-alpha", max(0.0, a - 0.08))
            self.after(16, self._fade_out)
        else:
            self.destroy()

    def _draw_splash_bg(self):
        for canv, is_card in [(getattr(self, "bg_canvas", None), False), (getattr(self, "card_canvas", None), True)]:
            if canv is None:
                continue
            try:
                w = max(50, canv.winfo_width())
                h = max(50, canv.winfo_height())
            except Exception:
                continue
            canv.delete("all")
            base = "#121218" if is_card else "#050508"
            canv.create_rectangle(0, 0, w, h, fill=base, outline="")
            ph = getattr(self, "_bg_phase", 0.0)
            blobs = [
                (w*0.3 + 20*math.sin(ph), h*0.35, 180 if not is_card else 140, "#0a84ff"),
                (w*0.75, h*0.3 + 15*math.cos(ph*0.8), 160 if not is_card else 120, "#7c5cff"),
                (w*0.5, h*0.75, 140 if not is_card else 100, "#22c55e"),
            ]
            for cx, cy, rad, col in blobs:
                for sc, st in [(1.3, "gray12"), (0.9, "gray25"), (0.55, "gray50")]:
                    rr = rad * sc
                    canv.create_oval(cx-rr, cy-rr*0.65, cx+rr, cy+rr*0.65, fill=col, outline="", stipple=st)
            if is_card:
                canv.create_rectangle(0, 0, w, 2, fill="#ffffff", outline="", stipple="gray50")
                canv.create_rectangle(1, 1, w-1, h-1, outline="#666674", width=1)


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1180x780")
        self.minsize(1020, 680)
        self.configure(fg_color="#07070b")

        self.input_path = tk.StringVar()
        self.output_path = tk.StringVar(value=os.path.join(os.getcwd(), "downloads"))
        self.yandex_input = tk.StringVar()
        self.skip_existing = tk.BooleanVar(value=True)
        self.timeout_var = tk.IntVar(value=15)
        self.retries_var = tk.IntVar(value=2)
        self.status_var = tk.StringVar(value="????? ? ??????")

        self._queue: queue.Queue = queue.Queue()
        self._worker: Optional[threading.Thread] = None
        self._cancel = threading.Event()
        self._total = self._done = self._ok = self._fail = 0
        self._songs: list[Song] = []

        self._glass_cards = []
        self._glass_mouse = {"x": 0.5, "y": 0.3}
        self._glass_phase = 0.0
        self._glass_running = False
        self._build_ui()
        self.after(100, self._poll_queue)
        self._animate_status()
        self.after(200, self._draw_glass)
        self.after(250, self._tick_glass_cards)
        self._target_progress = 0.0
        self._display_progress = 0.0
        self._toast_job = None
        self._toast = ctk.CTkLabel(self, text="", font=ctk.CTkFont(size=12, weight="bold"),
                                   text_color=TEXT, fg_color="#1d4ed8", corner_radius=12, padx=14, pady=8)
        self._toast.place_forget()
        self.after(30, self._smooth_progress_tick)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self):
        # Window background liquid glass
        self._bg_canvas = tk.Canvas(self, bg="#07070b", highlightthickness=0, bd=0)
        self._bg_canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self._bg_phase = 0.0
        self.bind("<Configure>", self._on_window_resize, add="+")
        self.after(80, self._draw_window_bg)

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 8))
        header.grid_columnconfigure(0, weight=1)

        self.glass = tk.Canvas(header, height=96, bg="#07070b", highlightthickness=0, bd=0)
        self.glass.grid(row=0, column=0, sticky="ew")
        self.glass.bind("<Configure>", lambda e: self._draw_glass())
        self.bind("<Motion>", self._on_mouse_move, add="+")
        overlay = ctk.CTkFrame(header, fg_color="transparent")
        overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
        overlay.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(overlay, text=APP_TITLE, font=ctk.CTkFont(size=28, weight="bold"), text_color=TEXT).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(overlay, text="Импорт из Яндекс Музыки • файлы • несколько источников • standalone EXE", font=ctk.CTkFont(size=13), text_color=MUTED).grid(row=1, column=0, sticky="w", pady=(2,0))
        self.badge = ctk.CTkLabel(overlay, text="● READY", font=ctk.CTkFont(size=12, weight="bold"), text_color=ACCENT, fg_color="#0a2e16", corner_radius=20, padx=14, pady=7)
        self.badge.grid(row=0, column=1, rowspan=2, sticky="e", padx=(12,0))

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 10))
        top.grid_columnconfigure((0,1), weight=1)

        _src_outer, src = self._make_glass_card(top, row=0, column=0, sticky="nsew", padx=(0,8))
        src.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(src, text="Источники", font=ctk.CTkFont(size=16, weight="bold"), text_color=TEXT).grid(row=0, column=0, sticky="w", padx=16, pady=(14,8))

        ctk.CTkLabel(src, text="Файл списка (.txt/.csv)", font=ctk.CTkFont(size=12), text_color=MUTED).grid(row=1, column=0, sticky="w", padx=16)
        fr = ctk.CTkFrame(src, fg_color="transparent")
        fr.grid(row=2, column=0, sticky="ew", padx=16, pady=(4,10))
        fr.grid_columnconfigure(0, weight=1)
        ctk.CTkEntry(fr, textvariable=self.input_path, height=38, corner_radius=10).grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(fr, text="Обзор", width=90, height=38, corner_radius=10, command=self._pick_input).grid(row=0, column=1, padx=(8,0))
        ctk.CTkButton(fr, text="Загрузить", width=110, height=38, corner_radius=10, fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#001a08", command=self.load_file).grid(row=0, column=2, padx=(8,0))

        ctk.CTkLabel(src, text="Яндекс Музыка: ссылка или iframe HTML", font=ctk.CTkFont(size=12), text_color=MUTED).grid(row=3, column=0, sticky="w", padx=16)
        yr = ctk.CTkFrame(src, fg_color="transparent")
        yr.grid(row=4, column=0, sticky="ew", padx=16, pady=(4,6))
        yr.grid_columnconfigure(0, weight=1)
        self.yandex_entry = ctk.CTkEntry(yr, textvariable=self.yandex_input, height=38, corner_radius=10, placeholder_text="Вставьте ссылку или <iframe ...>")
        self.yandex_entry.grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(yr, text="Вставить", width=90, height=38, corner_radius=10, command=self._paste_yandex).grid(row=0, column=1, padx=(8,0))
        ctk.CTkButton(yr, text="Импортировать", width=130, height=38, corner_radius=10, fg_color="#0a84ff", hover_color="#0071e3", command=self.import_yandex).grid(row=0, column=2, padx=(8,0))
        ctk.CTkLabel(src, text="Поддержка публичных плейлистов, включая lk... ссылки", font=ctk.CTkFont(size=11), text_color="#8e8e93").grid(row=5, column=0, sticky="w", padx=16, pady=(0,14))

        _out_outer, out = self._make_glass_card(top, row=0, column=1, sticky="nsew", padx=(8,0))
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
        self.start_btn = ctk.CTkButton(actions, text="▶ Скачать все", height=40, corner_radius=14, fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#001a08", font=ctk.CTkFont(weight="bold"), command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ctk.CTkButton(actions, text="■ Стоп", height=40, corner_radius=14, fg_color=DANGER, hover_color=DANGER_HOVER, command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=(8,0))
        ctk.CTkButton(actions, text="?????????? ???", height=40, corner_radius=14, fg_color="#2a2a32", hover_color="#3a3a44", command=self._copy_log).pack(side="left", padx=(8,0))
        ctk.CTkButton(actions, text="Очистить", height=40, corner_radius=14, fg_color="#2c2c2e", hover_color="#3a3a3c", command=self._clear_songs).pack(side="left", padx=(8,0))

        main = ctk.CTkFrame(self, fg_color="transparent")
        main.grid(row=2, column=0, sticky="nsew", padx=18, pady=(0,16))
        main.grid_columnconfigure(0, weight=1)
        main.grid_rowconfigure(2, weight=1)

        status_row = ctk.CTkFrame(main, fg_color="transparent")
        status_row.grid(row=0, column=0, sticky="ew", pady=(0,6))
        status_row.grid_columnconfigure(0, weight=1)
        self.status_label = ctk.CTkLabel(status_row, textvariable=self.status_var, text_color=MUTED, font=ctk.CTkFont(size=12))
        self.status_label.grid(row=0, column=0, sticky="w")
        self.count_label = ctk.CTkLabel(status_row, text="??????: 0", text_color=MUTED, font=ctk.CTkFont(size=12))
        self.count_label.grid(row=0, column=1, sticky="e")

        self.progress = ctk.CTkProgressBar(main, height=14, corner_radius=8)
        self.progress.grid(row=1, column=0, sticky="ew", pady=(0,10))
        self._target_progress = 0.0; self._display_progress = 0.0; self.progress.set(0)

        bottom = ctk.CTkFrame(main, fg_color="transparent")
        bottom.grid(row=2, column=0, sticky="nsew")
        bottom.grid_columnconfigure(0, weight=3)
        bottom.grid_columnconfigure(1, weight=2)
        bottom.grid_rowconfigure(0, weight=1)

        _table_outer, table_card = self._make_glass_card(bottom, row=0, column=0, sticky="nsew", padx=(0,8))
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
        style.configure("Dark.Treeview", background="#1c1c1e", fieldbackground="#1c1c1e", foreground=TEXT, rowheight=30, borderwidth=0)
        style.configure("Dark.Treeview.Heading", background="#2c2c2e", foreground=MUTED, font=("Segoe UI Semibold", 10))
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

        _log_outer, log_card = self._make_glass_card(bottom, row=0, column=1, sticky="nsew", padx=(8,0))
        log_card.grid_rowconfigure(2, weight=1)
        log_card.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(log_card, text="Лог", font=ctk.CTkFont(size=15, weight="bold"), text_color=TEXT).grid(row=0, column=0, sticky="w", padx=14, pady=(12,6))
        lbar = ctk.CTkFrame(log_card, fg_color="transparent")
        lbar.grid(row=1, column=0, sticky="ew", padx=12)
        ctk.CTkButton(lbar, text="Копировать", width=100, height=30, command=self._copy_log).pack(side="left")
        ctk.CTkButton(lbar, text="Выделить всё", width=100, height=30, command=self._select_all_log).pack(side="left", padx=(6,0))
        ctk.CTkButton(lbar, text="Очистить", width=90, height=30, fg_color="#2c2c2e", hover_color="#3a3a3c", command=self._clear_log).pack(side="left", padx=(6,0))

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

    def _on_window_resize(self, event=None):
        try:
            if event is not None and event.widget is self:
                self._bg_canvas.place(x=0, y=0, relwidth=1, relheight=1)
        except Exception:
            pass

    def _draw_window_bg(self):
        c = getattr(self, "_bg_canvas", None)
        if c is None:
            return
        try:
            w = max(100, self.winfo_width())
            h = max(100, self.winfo_height())
        except Exception:
            self.after(120, self._draw_window_bg)
            return
        c.delete("all")
        # dark base with subtle vertical gradient
        for i in range(16):
            y0 = int(h * i / 16)
            y1 = int(h * (i + 1) / 16) + 1
            tt = i / 15
            rv = int(7 + (1-tt)*8)
            gv = int(7 + (1-tt)*10)
            bv = int(11 + (1-tt)*16)
            c.create_rectangle(0, y0, w, y1, fill=f"#{rv:02x}{gv:02x}{bv:02x}", outline="")
        ph = getattr(self, "_bg_phase", 0.0)
        mx = self._glass_mouse.get("x", 0.5)
        my = self._glass_mouse.get("y", 0.5)
        # ambient liquid blobs
        blobs = [
            (w*(0.18+0.04*math.sin(ph*0.4)), h*(0.18+0.03*math.cos(ph*0.3)), 320, "#0a84ff"),
            (w*(0.82-0.03*math.cos(ph*0.35)), h*(0.22+0.04*math.sin(ph*0.25)), 280, "#7c5cff"),
            (w*(0.5+0.05*math.sin(ph*0.2)), h*(0.82-0.03*math.cos(ph*0.3)), 300, "#22c55e"),
            (w*mx, h*my, 240, "#38bdf8"),
        ]
        for cx, cy, rad, col in blobs:
            for sc, st in [(1.5, "gray12"), (1.0, "gray12"), (0.6, "gray25")]:
                rr = rad * sc
                c.create_oval(cx-rr, cy-rr*0.7, cx+rr, cy+rr*0.7, fill=col, outline="", stipple=st)
        # frosted veil
        c.create_rectangle(0, 0, w, h, fill="#ffffff", outline="", stipple="gray12")
        self._bg_phase = ph + 0.008
        self.after(90, self._draw_window_bg)

    def _on_mouse_move(self, event):
        try:
            x = self.winfo_pointerx() - self.winfo_rootx()
            y = self.winfo_pointery() - self.winfo_rooty()
            w = max(1, self.winfo_width())
            h = max(1, self.winfo_height())
            self._glass_mouse = {"x": min(1.0, max(0.0, x / w)), "y": min(1.0, max(0.0, y / h))}
        except Exception:
            pass

    def _draw_glass(self):
        c = getattr(self, "glass", None)
        if c is None:
            return
        if not self._glass_running:
            self._glass_running = True
        try:
            w = max(100, c.winfo_width())
            h = max(60, c.winfo_height())
            c.delete("all")
            c.create_rectangle(0, 0, w, h, fill="#121214", outline="")
            mx = self._glass_mouse.get("x", 0.5)
            my = self._glass_mouse.get("y", 0.5)
            ph = self._glass_phase
            blobs = [
                (mx * w, my * h * 0.5, 220, "#0a84ff", "#30d158"),
                ((1-mx) * w * 0.8 + 40, h * (0.3 + 0.2*my), 180, "#5e5ce6", "#64d2ff"),
                (w * (0.2 + 0.6*mx) + 30*math.sin(ph), h * 0.7, 160, "#30d158", "#0a84ff"),
            ]
            for cx, cy, r, col1, col2 in blobs:
                for i in range(4):
                    rr = r * (1 + i*0.28)
                    color = col1 if i % 2 == 0 else col2
                    stipple = "gray50" if i < 2 else "gray25"
                    c.create_oval(cx-rr, cy-rr*0.55, cx+rr, cy+rr*0.55, fill=color, outline="", stipple=stipple)
            c.create_line(0, 1, w, 1, fill="#3a3a3c")
            c.create_line(0, h-1, w, h-1, fill="#2c2c2e")
            sx = int((math.sin(ph*0.8) * 0.5 + 0.5) * w)
            c.create_rectangle(sx-60, 0, sx+60, h, fill="#ffffff", outline="", stipple="gray12")
        except Exception:
            pass
        self._glass_phase += 0.06
        self.after(60, self._draw_glass)

    def _make_glass_card(self, parent, **grid_kwargs):
        """Create a liquid-glass card: outer frame + canvas bg + transparent content frame."""
        outer = ctk.CTkFrame(parent, corner_radius=24, fg_color="#101014", border_width=1, border_color="#4a4a52")
        if grid_kwargs:
            outer.grid(**grid_kwargs)
        outer.grid_rowconfigure(0, weight=1)
        outer.grid_columnconfigure(0, weight=1)
        canvas = tk.Canvas(outer, bg="#101014", highlightthickness=0, bd=0)
        canvas.place(x=2, y=2, relwidth=1, relheight=1, width=-4, height=-4)
        content = ctk.CTkFrame(outer, fg_color="transparent", corner_radius=24)
        content.grid(row=0, column=0, sticky="nsew", padx=1, pady=1)
        card = {"outer": outer, "canvas": canvas, "content": content, "phase": 0.0, "hover": 0.0, "hover_target": 0.0}
        self._glass_cards.append(card)
        def on_enter(e, c=card): c.__setitem__("hover_target", 1.0)
        def on_leave(e, c=card): c.__setitem__("hover_target", 0.0)
        for wdg in (outer, canvas, content):
            wdg.bind("<Enter>", on_enter, add="+")
            wdg.bind("<Leave>", on_leave, add="+")
        canvas.bind("<Configure>", lambda e, c=card: self._draw_glass_card(c), add="+")
        return outer, content

    def _draw_glass_card(self, card):
        c = card["canvas"]
        try:
            w = max(60, c.winfo_width())
            h = max(60, c.winfo_height())
        except Exception:
            return
        c.delete("all")
        ph = card.get("phase", 0.0)
        hover = card.get("hover", 0.0)
        # local mouse
        try:
            rx = self.winfo_pointerx() - c.winfo_rootx()
            ry = self.winfo_pointery() - c.winfo_rooty()
            lmx = min(1.0, max(0.0, rx / max(1, w)))
            lmy = min(1.0, max(0.0, ry / max(1, h)))
        except Exception:
            lmx, lmy = 0.5, 0.3

        # base frosted gradient (simulated with horizontal bands)
        for i in range(12):
            y0 = int(h * i / 12)
            y1 = int(h * (i + 1) / 12) + 1
            t = i / 11
            # top lighter, bottom darker, slight cool tint
            r = int(22 + (1-t) * 18)
            g = int(23 + (1-t) * 20)
            b = int(30 + (1-t) * 28 - t*6)
            col = f"#{r:02x}{g:02x}{b:02x}"
            c.create_rectangle(0, y0, w, y1, fill=col, outline="")

        # frosted noise/stipple overlay
        for i in range(0, w, 24):
            alpha_col = "#ffffff" if i % 48 == 0 else "#dcecff"
            c.create_line(i, 0, i, h, fill=alpha_col, stipple="gray12")

        # large ambient liquid blobs (behind)
        intensity = 0.55 + 0.55 * hover
        blobs = [
            (lmx * w, lmy * h * 0.9, 220 * intensity, "#0a84ff"),
            (w * (0.72 - 0.25*lmx) + 30*math.sin(ph*0.3), h * (0.28 + 0.25*lmy), 170 * intensity, "#7c5cff"),
            (w * (0.25 + 0.35*math.sin(ph*0.22 + 1.0)), h * (0.72 - 0.18*lmy), 150 * intensity, "#22c55e"),
            (w * (0.85 - 0.15*lmy), h * (0.75 + 0.1*math.sin(ph*0.4)), 110 * intensity, "#38bdf8"),
        ]
        for cx, cy, rad, col in blobs:
            for k, (scale, stip) in enumerate([(1.35, "gray12"), (1.0, "gray25"), (0.62, "gray50")]):
                rr = rad * scale
                c.create_oval(cx-rr, cy-rr*0.62, cx+rr, cy+rr*0.62, fill=col, outline="", stipple=stip)

        # lens highlight near cursor - gives "liquid" refraction feel
        lx, ly = lmx * w, lmy * h
        for k, (rxr, ryr, stip, fill) in enumerate([(90, 34, "gray25", "#ffffff"), (55, 20, "gray50", "#ffffff"), (28, 10, "gray75", "#eaf6ff")]):
            c.create_oval(lx-rxr, ly-ryr, lx+rxr, ly+ryr, fill=fill, outline="", stipple=stip)

        # top specular rim
        c.create_rectangle(0, 0, w, 2, fill="#ffffff", outline="", stipple="gray50")
        c.create_line(0, 2, w, 2, fill="#9ec5ff", stipple="gray25")
        # bottom inner shadow
        c.create_rectangle(0, h-3, w, h, fill="#000000", outline="", stipple="gray25")

        # edge chromatic aberration hint
        c.create_line(1, 10, 1, h-10, fill="#60a5fa", stipple="gray25")
        c.create_line(w-2, 10, w-2, h-10, fill="#c084fc", stipple="gray25")

        # animated shimmer sweep
        sx = int((math.sin(ph*0.6 + lmx*1.8) * 0.5 + 0.5) * w)
        for dx, stip in [(0, "gray25"), (-30, "gray12"), (30, "gray12")]:
            x0 = sx + dx - 18
            x1 = sx + dx + 18
            c.create_rectangle(x0, 0, x1, h, fill="#ffffff", outline="", stipple=stip)

        # subtle border ring
        c.create_rectangle(1, 1, w-1, h-1, outline="#5a5a66", width=1)

    def _tick_glass_cards(self):
        for card in getattr(self, "_glass_cards", []):
            target = card.get("hover_target", 0.0)
            cur = card.get("hover", 0.0)
            card["hover"] = cur + (target - cur) * 0.12
            card["phase"] = card.get("phase", 0.0) + 0.035
            self._draw_glass_card(card)
        self.after(55, self._tick_glass_cards)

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
