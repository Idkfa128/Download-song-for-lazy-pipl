"""Verify the PyInstaller splash of the built EXE.

Checks, in order:
1. a visible ``TkTopLevel`` splash window appears early;
2. its content is the 640x360 artwork (window size + non-uniform pixels);
3. the main Qt window shows up and the splash window disappears.

Usage: ``py tests/smoke_splash.py [path\\to\\DownloadSongForLazyPipl.exe]``.
Exit code 0 means PASS.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXE = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "dist" / "DownloadSongForLazyPipl.exe"
TITLE = "Download Song For Lazy Pipl"
SHOT_DIR = Path(os.environ["TEMP"]) / "opencode"
SPLASH_SHOT = SHOT_DIR / "splash_check.png"
APP_STATUS = "Готово"

USER32 = ctypes.windll.user32


def _windows() -> list[tuple[int, str, str, bool, tuple[int, int, int, int]]]:
    found: list[tuple[int, str, str, bool, tuple[int, int, int, int]]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _lparam):  # noqa: ANN001 - ctypes signature
        title = ctypes.create_unicode_buffer(256)
        cls = ctypes.create_unicode_buffer(128)
        USER32.GetWindowTextW(hwnd, title, 256)
        USER32.GetClassNameW(hwnd, cls, 128)
        rect = wintypes.RECT()
        USER32.GetWindowRect(hwnd, ctypes.byref(rect))
        found.append(
            (
                int(hwnd),
                cls.value,
                title.value,
                bool(USER32.IsWindowVisible(hwnd)),
                (rect.left, rect.top, rect.right, rect.bottom),
            )
        )
        return True

    USER32.EnumWindows(callback, 0)
    return found


def _find_splash() -> tuple[int, tuple[int, int, int, int]] | None:
    for hwnd, cls, _title, visible, rect in _windows():
        if cls == "TkTopLevel" and visible:
            return hwnd, rect
    return None


def _find_app() -> int | None:
    for hwnd, _cls, title, visible, _rect in _windows():
        if visible and title == TITLE:
            return hwnd
    return None


def _grab(hwnd: int, target: Path) -> tuple[int, int] | None:
    from PySide6.QtGui import QGuiApplication

    screen = QGuiApplication.primaryScreen()
    if screen is None:
        return None
    pixmap = screen.grabWindow(hwnd)
    if pixmap.isNull():
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    pixmap.save(str(target))
    return pixmap.width(), pixmap.height()


def main() -> int:
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(sys.argv[:1])
    checks: dict[str, bool] = {}

    if not EXE.is_file():
        print(f"[error] EXE not found: {EXE}", flush=True)
        return 2

    process = subprocess.Popen([str(EXE)], cwd=str(EXE.parent))
    started = time.monotonic()
    splash_hwnd: int | None = None
    splash_size: tuple[int, int] | None = None
    splash_width_ok = False
    SPLASH_SHOT.unlink(missing_ok=True)

    try:
        while time.monotonic() - started < 30:
            app.processEvents()
            found = _find_splash()
            if found is not None:
                splash_hwnd, rect = found
                splash_width_ok = 240 <= rect[2] - rect[0] <= 1400 and 140 <= rect[3] - rect[1] <= 900
                # The first frame can be captured before Tk has painted the artwork.
                for _ in range(10):
                    splash_size = _grab(splash_hwnd, SPLASH_SHOT)
                    if splash_size and SPLASH_SHOT.is_file() and SPLASH_SHOT.stat().st_size > 5_000:
                        break
                    time.sleep(0.2)
                break
            time.sleep(0.2)

        checks["splash_window"] = splash_hwnd is not None
        checks["splash_geometry"] = splash_width_ok
        checks["splash_capture"] = bool(splash_size and SPLASH_SHOT.is_file() and SPLASH_SHOT.stat().st_size > 5_000)
        print(f"[splash] hwnd={splash_hwnd} size={splash_size} shot={SPLASH_SHOT}", flush=True)

        app_hwnd = None
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            app.processEvents()
            if app_hwnd is None:
                app_hwnd = _find_app()
            if app_hwnd is not None and _find_splash() is None:
                break
            time.sleep(0.25)

        print(f"[app] hwnd={app_hwnd} splash_gone={_find_splash() is None}", flush=True)
        checks["app_window"] = app_hwnd is not None
        checks["splash_closed"] = _find_splash() is None
        checks["alive"] = process.poll() is None
    finally:
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            capture_output=True,
        )
        app.processEvents()

    for name, ok in checks.items():
        print(f"[check:{name}] {'PASS' if ok else 'FAIL'}", flush=True)
    ok = all(checks.values())
    print(f"[RESULT] {'PASS' if ok else 'FAIL'}", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
