"""End-to-end Qt smoke test for download and stop through the bridge.

Run with: py tests/smoke_download.py
Downloads one real track into a temp folder, then verifies Stop on a list.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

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
from PySide6.QtWidgets import QApplication

from smoke_ui import ConsolePage
import desktop_app

SAMPLE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "muzik.sample.txt")


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    errors: list[str] = []
    window = desktop_app.MainWindow(ConsolePage(errors))
    page = window.view.page()

    out_dir = tempfile.mkdtemp(prefix="lazy_pipl_download_")
    song_file = os.path.join(out_dir, "one.txt")
    Path(song_file).write_text("Numb\tLinkin Park\t3:07\n", encoding="utf-8")
    expected = Path(out_dir) / "Linkin Park - Numb.mp3"
    first_deadline = time.monotonic() + 120.0
    stop_deadline = 0.0
    phase = {"value": "download"}
    done = {"value": False}
    checks = {"download": False, "file": False, "stop": False}

    def run_js(code: str, callback=lambda *_: None) -> None:
        page.runJavaScript(code, callback)

    def read_state(after_read) -> None:
        def requested(*_args: object) -> None:
            QTimer.singleShot(
                350,
                lambda: run_js(
                    "JSON.stringify(window.__downloadState || {status: 'waiting'})",
                    after_read,
                ),
            )

        run_js(
            "window.__downloadState = null; window.api.getState(s => {"
            "window.__downloadState = {status: s.status, counts: s.counts,"
            " log: String(s.log || '').slice(-400)};});",
            requested,
        )

    def poll() -> None:
        if done["value"]:
            return
        deadline = first_deadline if phase["value"] == "download" else stop_deadline
        if time.monotonic() > deadline:
            print(f"[timeout:{phase['value']}]", flush=True)
            done["value"] = True
            app.quit()
            return

        def read_done(value: object) -> None:
            payload = None
            if isinstance(value, str) and value.strip().startswith("{"):
                try:
                    payload = json.loads(value)
                except json.JSONDecodeError:
                    payload = None
            print(f"[{phase['value']}] " + json.dumps(payload or value, ensure_ascii=False), flush=True)
            status = str((payload or {}).get("status", ""))

            if phase["value"] == "download":
                if status == "done":
                    checks["download"] = True
                    checks["file"] = expected.is_file() and expected.stat().st_size > 0
                    start_stop()
                    return
                if status in {"error", "failed"}:
                    done["value"] = True
                    app.quit()
                    return
            elif status == "stopped":
                checks["stop"] = True
                done["value"] = True
                app.quit()
                return

            QTimer.singleShot(900, poll)

        read_state(read_done)

    def start_stop() -> None:
        nonlocal stop_deadline
        phase["value"] = "stop"
        stop_deadline = time.monotonic() + 30.0
        print("[stop_phase_started]", flush=True)
        run_js(f"window.api.loadFile({json.dumps(SAMPLE)});", lambda *_: None)
        QTimer.singleShot(
            250,
            lambda: run_js("window.api.start();", lambda *_: None),
        )
        QTimer.singleShot(900, lambda: run_js("window.api.stop();", lambda *_: None))
        QTimer.singleShot(1400, poll)

    def start_download() -> None:
        options = {
            "inputPath": song_file,
            "outputPath": out_dir,
            "yandexInput": "",
            "skipExisting": False,
            "timeout": 15,
            "retries": 0,
        }
        run_js(f"window.api.setOptions({json.dumps(options)});", lambda *_: None)
        run_js(f"window.api.loadFile({json.dumps(song_file)});", lambda *_: None)
        QTimer.singleShot(450, lambda: run_js("window.api.start();", lambda *_: None))
        QTimer.singleShot(1200, poll)

    window.show()
    QTimer.singleShot(4500, start_download)
    app.exec()

    if expected.is_file():
        print(f"[file] {expected} ({expected.stat().st_size} bytes)", flush=True)
    print("[console_errors] " + json.dumps(errors, ensure_ascii=False), flush=True)
    for name, passed in checks.items():
        print(f"[check:{name}] {'PASS' if passed else 'FAIL'}", flush=True)
    ok = all(checks.values()) and not errors
    print("[RESULT] " + ("PASS" if ok else "FAIL"), flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
