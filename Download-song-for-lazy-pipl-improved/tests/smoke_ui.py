"""QtWebEngine smoke test for the real window and QWebChannel bridge.

Run with: py tests/smoke_ui.py
It opens the app for a few seconds, exercises the bridge and exits.
"""

from __future__ import annotations

import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--enable-logging=stderr --v=0 --disable-background-networking "
    "--disable-default-apps --disable-sync --no-first-run "
    "--disable-features=Translate,MediaRouter",
)
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QTimer
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWidgets import QApplication

import desktop_app

URL = "https://music.yandex.ru/playlists/lk.2693c075-3cae-4fed-902b-01ab9f96076d"


class ConsolePage(QWebEnginePage):
    """Capture console output; PySide6 6.12 exposes this as a virtual method."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__()
        self._errors = errors

    def javaScriptConsoleMessage(self, level, message, line, source) -> None:
        self._errors.append(f"{level}: {message} ({source}:{line})")


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    console_errors: list[str] = []
    window = desktop_app.MainWindow(ConsolePage(console_errors))
    page = window.view.page()

    results: dict[str, object] = {}
    sample = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "muzik.sample.txt"
    )

    def js(code: str, key: str, delay: int) -> None:
        def run() -> None:
            def done(value: object) -> None:
                parsed = (
                    json.loads(value)
                    if isinstance(value, str) and value.strip().startswith("{")
                    else value
                )
                results[key] = parsed
                print(f"[{key}] {json.dumps(parsed, ensure_ascii=False, default=str)}", flush=True)

            page.runJavaScript(code, done)

        QTimer.singleShot(delay, run)

    def snapshot(name: str, expression: str, at: int, read_at: int, key: str) -> None:
        js(f"window.{name} = null; window.api.getState(s => {{ window.{name} = {expression}; }});",
           f"{key}_requested", at)
        js(f"JSON.stringify(window.{name} || {{error: 'no snapshot'}})", key, read_at)

    window.reveal_when_painted()

    def schedule_checks() -> None:
        window.raise_()
        window.activateWindow()
        js(
            """JSON.stringify((() => ({
                api: !!window.api,
                methods: window.api ? Object.keys(window.api).filter(k => typeof window.api[k] === 'function').sort() : [],
                status: document.getElementById('statusText')?.textContent,
                cards: document.querySelectorAll('[data-glass]').length,
                // Fast glass: zero live backdrop filters, one pre-blurred backdrop.
                glassFilters: Array.from(document.querySelectorAll('.glass-box')).filter(b => (b.style.backdropFilter || '').length > 0).length,
                preblur: getComputedStyle(document.querySelector('.app-bg-image')).filter
            }))())""",
            "bridge",
            200,
        )

        js(f"window.api.loadFile({json.dumps(sample)});", "load_called", 500)
        snapshot(
            "__smokeStateAfterLoad",
            """(s ? {
                status: s.status,
                tracks: s.tracks.length,
                first: s.tracks[0] || null,
                options: s.options,
                log: String(s.log || '').slice(0, 200)
            } : {error: 'no state'})""",
            800,
            1600,
            "state_after_load",
        )
        QTimer.singleShot(2000, set_clipboard_and_paste)
        js(
            """JSON.stringify({
                yandex: document.getElementById('yandexInput').value,
                toast: document.getElementById('toastHost').textContent
            })""",
            "after_paste",
            2700,
        )
        QTimer.singleShot(3100, copy_log)
        js("window.api.clear('songs');", "clear_called", 3700)
        js(
            """JSON.stringify({
                tracks: document.querySelectorAll('.track-row').length,
                empty: !!document.getElementById('tracksEmpty'),
                status: document.getElementById('statusText').textContent
            })""",
            "after_clear",
            4200,
        )
        QTimer.singleShot(4600, open_yandex_tab)
        QTimer.singleShot(8200, read_tab_state)
        QTimer.singleShot(8700, capture_tab)
        QTimer.singleShot(9600, app.quit)

    def set_clipboard_and_paste() -> None:
        QApplication.clipboard().setText(URL)
        page.runJavaScript("window.api.pasteYandex();", lambda *_: None)
        print("[paste_called]", flush=True)

    def copy_log() -> None:
        page.runJavaScript("window.api.copyLog();", lambda *_: None)
        QTimer.singleShot(
            400,
            lambda: results.update(
                clipboard=QApplication.clipboard().text()[:300]
            ),
        )

    tab_shot = os.path.join(os.environ.get("TEMP", "."), "opencode", "qt_tab_screen.png")

    def open_yandex_tab() -> None:
        page.runJavaScript("document.getElementById('tabYandexBtn').click();", lambda *_: None)

    def read_tab_state() -> None:
        def done(value: object) -> None:
            results["tabs"] = value
            print(f"[tabs] {value}", flush=True)

        page.runJavaScript(
            """JSON.stringify({
                fileHidden: document.getElementById('tabFile').hidden,
                yandexHidden: document.getElementById('tabYandex').hidden,
                active: document.querySelector('.tab.is-active')?.id
            })""",
            done,
        )

    def capture_tab() -> None:
        import ctypes

        hwnd = int(window.winId())
        u = ctypes.windll.user32
        u.ShowWindow(hwnd, 9)
        u.SetForegroundWindow(hwnd)
        u.BringWindowToTop(hwnd)
        window.raise_()
        window.activateWindow()
        app.processEvents()
        screen = app.primaryScreen()
        pix = screen.grabWindow(hwnd) if screen else window.grab()
        saved = pix.save(tab_shot)
        size = os.path.getsize(tab_shot) if os.path.isfile(tab_shot) else 0
        print(f"[tab_shot] {tab_shot} {saved} {size}", flush=True)
        page.runJavaScript("document.getElementById('tabFileBtn').click();", lambda *_: None)

    readiness = QTimer()
    readiness.setInterval(250)
    waited = {"ms": 0}

    def probe_ready() -> None:
        def got(value: object) -> None:
            if value is True:
                readiness.stop()
                schedule_checks()
                return
            waited["ms"] += 250
            if waited["ms"] >= 20_000:
                readiness.stop()
                schedule_checks()

        page.runJavaScript(
            "!!window.api && document.querySelectorAll('[data-glass]').length >= 6"
            " && !!(window.uiFinish && window.uiFinish.layout)",
            got,
        )

    readiness.timeout.connect(probe_ready)
    readiness.start()

    code = app.exec()

    print("[clipboard] " + json.dumps(results.get("clipboard", ""), ensure_ascii=False), flush=True)
    print("[console_errors] " + json.dumps(console_errors, ensure_ascii=False), flush=True)

    bridge = results.get("bridge")
    loaded = results.get("state_after_load")
    pasted = results.get("after_paste")
    cleared = results.get("after_clear")
    clipboard = str(results.get("clipboard", ""))
    tabs = json.loads(results["tabs"]) if isinstance(results.get("tabs"), str) else (results.get("tabs") or {})

    checks = {
        "bridge": isinstance(bridge, dict) and bool(bridge.get("api")),
        "glass": isinstance(bridge, dict) and bridge.get("cards", 0) >= 6 and bridge.get("glassFilters", 0) == 0 and "blur" in str(bridge.get("preblur", "")),
        "tabs": tabs.get("yandexHidden") is False and tabs.get("fileHidden") is True and tabs.get("active") == "tabYandexBtn" and os.path.isfile(tab_shot) and os.path.getsize(tab_shot) > 10_000,
        "load": isinstance(loaded, dict) and loaded.get("tracks") == 3 and loaded.get("status") == "ready",
        "default_output": isinstance(loaded, dict) and bool((loaded.get("options") or {}).get("outputPath")),
        "paste": isinstance(pasted, dict) and pasted.get("yandex") == URL,
        "copy_log": "Загружен файл" in clipboard,
        "clear": isinstance(cleared, dict) and cleared.get("tracks") == 0 and cleared.get("empty") is True,
        "no_console_errors": not console_errors,
    }
    for name, passed in checks.items():
        print(f"[check:{name}] {'PASS' if passed else 'FAIL'}", flush=True)

    ok = all(checks.values())
    print("[RESULT] " + ("PASS" if ok else "FAIL"), flush=True)
    return code if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
