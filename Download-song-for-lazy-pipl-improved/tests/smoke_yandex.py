"""End-to-end Qt smoke test for Yandex playlist import.

Run with: py tests/smoke_yandex.py
It uses the real playlist URL and quits when the bridge reports ready/error.
"""

from __future__ import annotations

import json
import os
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--disable-background-networking --disable-default-apps --disable-sync "
    "--no-first-run --disable-features=Translate,MediaRouter",
)
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QTimer
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWidgets import QApplication

from smoke_ui import ConsolePage
import desktop_app

URL = "https://music.yandex.ru/playlists/lk.2693c075-3cae-4fed-902b-01ab9f96076d"


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    errors: list[str] = []
    window = desktop_app.MainWindow(ConsolePage(errors))
    page = window.view.page()
    deadline = time.monotonic() + 60.0
    finished = {"ok": False, "done": False}

    def run_js(code: str, callback) -> None:
        page.runJavaScript(code, callback)

    def poll() -> None:
        if time.monotonic() > deadline:
            print("[RESULT] FAIL (timeout)", flush=True)
            finished["done"] = True
            app.quit()
            return

        def request_done(*_args: object) -> None:
            QTimer.singleShot(
                400,
                lambda: run_js(
                    "JSON.stringify(window.__yandexState || {status: 'waiting'})",
                    read_done,
                ),
            )

        def read_done(value: object) -> None:
            payload = None
            if isinstance(value, str) and value.strip().startswith("{"):
                try:
                    payload = json.loads(value)
                    if isinstance(payload, str):
                        payload = json.loads(payload)
                except json.JSONDecodeError:
                    payload = None
            print("[poll] " + json.dumps(payload or value, ensure_ascii=False), flush=True)

            status = str((payload or {}).get("status", ""))
            count = int((payload or {}).get("count", 0) or 0)
            if status == "ready" and count > 0:
                finished["ok"] = True
                finished["done"] = True
            elif status in {"error", "failed"}:
                finished["done"] = True

            if finished["done"]:
                app.quit()
            else:
                QTimer.singleShot(1200, poll)

        run_js(
            "window.__yandexState = null; window.api.getState(s => {"
            "window.__yandexState = {"
            "status: s.status, count: s.tracks.length, first: s.tracks[0] || null,"
            " log: String(s.log || '').slice(-500)"
            "};});",
            request_done,
        )

    def start_import() -> None:
        QApplication.clipboard().setText(URL)
        run_js("window.api.pasteYandex();", lambda *_: None)
        QTimer.singleShot(
            300,
            lambda: run_js(
                "window.api.importYandex(document.getElementById('yandexInput').value);",
                lambda *_: None,
            ),
        )
        print("[import_started]", URL, flush=True)
        QTimer.singleShot(1500, poll)

    window.show()
    QTimer.singleShot(4500, start_import)
    app.exec()

    print("[console_errors] " + json.dumps(errors, ensure_ascii=False), flush=True)
    ok = finished["ok"] and not errors
    print("[RESULT] " + ("PASS" if ok else "FAIL"), flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
