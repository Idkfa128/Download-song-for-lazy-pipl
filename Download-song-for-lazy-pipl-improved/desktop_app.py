"""PySide6 + QtWebEngine entry point with real backdrop-filter liquid glass UI."""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
from typing import Any

import core

from PySide6.QtCore import QEvent, QObject, QStandardPaths, QTimer, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication, QIcon
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMessageBox

REVEAL_TIMEOUT = 8.0  # screens kept off-screen must never block start-up


def resource_path(relative: str) -> str:
    """Resolve a bundled resource both in source mode and in PyInstaller onefile."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, relative)


BOOTSTRAP_JS = """
(() => {
  const root = document.documentElement;
  window.uiFinish = window.uiFinish || { layout: 0, handler: 0, frames: 0 };
  if (root.hasAttribute('data-native-boot')) return;
  // Before the module runs: keep the load phase, but make it the *visible*
  // first render -- no blur, no filters, no entrance motion until the module
  // takes over and switches the UI to its final state.
  root.setAttribute('data-native-boot', '');
  root.classList.add('is-loading');
  root.classList.remove('ui-ready');
})();
"""


def log_note(message: str) -> None:
    """Diagnostics channel: stderr in source runs, a log file in the EXE."""
    try:
        if sys.stderr is not None:
            print(f"[ui] {message}", file=sys.stderr, flush=True)
    except Exception:
        pass


def close_splash() -> None:
    """Close the PyInstaller splash once the UI is up (no-op in source runs)."""
    try:
        import pyi_splash  # type: ignore[import-not-found]

        pyi_splash.close()
    except Exception:
        pass


def default_output_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(sys.executable), "downloads")
    return os.path.join(os.getcwd(), "downloads")


def _as_int(value: Any, fallback: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


class Api(QObject):
    """Python side of the QWebChannel bridge."""

    log = Signal(str, str)
    progress = Signal(float, str)
    state = Signal(str, dict)
    tracks = Signal(list)
    toast = Signal(str, str)
    inputPicked = Signal(str)
    outputPicked = Signal(str)
    yandexPasted = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._options: dict[str, Any] = {
            "inputPath": "",
            "outputPath": default_output_dir(),
            "yandexInput": "",
            "skipExisting": True,
            "timeout": 15,
            "retries": 2,
        }
        self._songs: list[core.Song] = []
        self._log_lines: list[str] = []
        self._status = "idle"
        self._counts: dict[str, int] = {"total": 0, "done": 0, "ok": 0, "failed": 0}
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._running = False

    # --------------------------- helpers ---------------------------

    def _emit_state(self, status: str, counts: dict[str, int] | None = None) -> None:
        self._status = status
        if counts is not None:
            self._counts = dict(counts)
        self.state.emit(self._status, dict(self._counts))

    def _log_line(self, message: str, level: str = "info") -> None:
        text = str(message)
        self._log_lines.append(text)
        if len(self._log_lines) > 8000:
            self._log_lines = self._log_lines[-4000:]
        self.log.emit(text, level)

    def _emit_tracks(self) -> None:
        self.tracks.emit([song.to_dict() for song in self._songs])

    def _start_thread(self, target, *args: Any) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._running = True
        self._thread = threading.Thread(target=self._wrapped, args=(target, *args), daemon=True)
        self._thread.start()

    def _wrapped(self, target, *args: Any) -> None:
        try:
            target(*args)
        except Exception as exc:  # pragma: no cover - defensive bridge boundary
            self._log_line(f"Внутренняя ошибка: {exc}", "error")
            self.toast.emit(f"Ошибка: {exc}", "error")
            self._emit_state("error", self._counts)
        finally:
            self._running = False

    # --------------------------- slots ---------------------------

    @Slot(str)
    def loadFile(self, path: str) -> None:
        path = (path or "").strip()
        if not path or not os.path.isfile(path):
            self.toast.emit("Выберите файл .txt или .csv", "error")
            return
        try:
            songs = core.read_songs(path)
        except Exception as exc:
            self._log_line(f"Ошибка чтения файла: {exc}", "error")
            self.toast.emit(f"Ошибка чтения файла: {exc}", "error")
            return
        if not songs:
            self.toast.emit("В файле не найдено треков", "error")
            return
        self._songs = songs
        self._counts = {"total": len(songs), "done": 0, "ok": 0, "failed": 0}
        self._log_line(f"Загружен файл: {path} ({len(songs)} треков)")
        self._emit_tracks()
        self._emit_state("ready", self._counts)
        self.toast.emit(f"Загружено {len(songs)} треков", "ok")

    @Slot(str)
    def importYandex(self, source: str) -> None:
        raw = (source or "").strip()
        if not raw:
            self.toast.emit("Вставьте ссылку или iframe Яндекс Музыки", "error")
            return
        if self._running:
            self.toast.emit("Дождитесь завершения текущей операции", "warn")
            return
        self._cancel.clear()
        self._log_line("Импорт плейлиста Яндекс Музыки...")
        self._emit_state("importing", {"total": 0, "done": 0, "ok": 0, "failed": 0})
        self._start_thread(self._import_worker, raw)

    def _import_worker(self, raw: str) -> None:
        url = core.parse_yandex_input(raw)
        self._log_line(f"URL: {url}")
        songs = core.fetch_yandex_playlist(
            url,
            timeout=_as_int(self._options.get("timeout"), 15),
        )
        if self._cancel.is_set():
            self._log_line("Импорт остановлен пользователем.", "warn")
            self._emit_state("stopped", self._counts)
            self.toast.emit("Импорт остановлен", "warn")
            return
        self._songs = songs
        self._counts = {"total": len(songs), "done": 0, "ok": 0, "failed": 0}
        self._log_line(f"Импортировано из Яндекс Музыки: {len(songs)} треков")
        self._emit_tracks()
        self._emit_state("ready", self._counts)
        self.toast.emit(f"Импортировано {len(songs)} треков", "ok")

    @Slot()
    def start(self) -> None:
        if self._running:
            self.toast.emit("Загрузка уже идёт", "warn")
            return

        songs = list(self._songs)
        if not songs:
            path = str(self._options.get("inputPath") or "").strip()
            if path and os.path.isfile(path):
                try:
                    songs = core.read_songs(path)
                    self._songs = songs
                    self._emit_tracks()
                except Exception as exc:
                    self._log_line(f"Ошибка чтения файла: {exc}", "error")
        if not songs:
            self.toast.emit("Нет треков: загрузите файл или импортируйте плейлист", "error")
            return

        out_path = str(self._options.get("outputPath") or "").strip()
        if not out_path:
            self.toast.emit("Укажите папку сохранения", "error")
            return

        self._cancel.clear()
        self._counts = {"total": len(songs), "done": 0, "ok": 0, "failed": 0}
        self._log_line(f"Старт: {self._counts['total']} треков -> {out_path}")
        self.progress.emit(0.0, f"0/{self._counts['total']}")
        self._emit_state("downloading", self._counts)
        self._start_thread(
            self._download_worker,
            songs,
            out_path,
            _as_int(self._options.get("timeout"), 15),
            _as_int(self._options.get("retries"), 2),
            bool(self._options.get("skipExisting", True)),
        )

    def _download_worker(
        self,
        songs: list[core.Song],
        out_path: str,
        timeout: int,
        retries: int,
        skip_existing: bool,
    ) -> None:
        downloader = core.Downloader(
            output_dir=out_path,
            timeout=max(5, timeout),
            retries=max(0, retries),
            skip_existing=skip_existing,
            log=self._log_line,
            is_cancelled=self._cancel.is_set,
        )
        counts = dict(self._counts)
        try:
            for song in songs:
                if self._cancel.is_set():
                    break
                self._log_line(f"\n==> {song.display_name}")
                try:
                    result = downloader.download_song(song)
                except core.DownloadCancelled:
                    break
                except Exception as exc:
                    result = core.DownloadResult(song=song, ok=False, message=str(exc))

                counts["done"] += 1
                if result.ok:
                    counts["ok"] += 1
                else:
                    counts["failed"] += 1
                    self._log_line(f"[FAIL] {result.message}", "error")
                self._counts = counts
                value = counts["done"] / counts["total"] * 100 if counts["total"] else 0.0
                label = (
                    f"{counts['done']}/{counts['total']} | "
                    f"OK: {counts['ok']} | Ошибки: {counts['failed']}"
                )
                self.progress.emit(float(value), label)
                self.state.emit("downloading", dict(counts))
        finally:
            cancelled = self._cancel.is_set()
            self._counts = counts
            if cancelled:
                self._log_line("Остановлено пользователем.", "warn")
                self._emit_state("stopped", counts)
                self.toast.emit("Загрузка остановлена", "warn")
            else:
                self._log_line(f"Готово. Успешно: {counts['ok']}, Ошибки: {counts['failed']}")
                self._emit_state("done", counts)
                level = "ok" if counts["failed"] == 0 else "warn"
                self.toast.emit(f"Готово: {counts['ok']} OK, {counts['failed']} ошибок", level)

    @Slot()
    def stop(self) -> None:
        if self._running:
            self._cancel.set()
            self._log_line("Запрошена остановка...", "warn")
            self._emit_state("stopping", self._counts)
            self.toast.emit("Запрошена остановка", "warn")
        else:
            self.toast.emit("Нет активной операции", "info")

    @Slot(str)
    def clear(self, kind: str) -> None:
        kind = (kind or "all").strip().lower()
        if kind in {"songs", "all"}:
            self._songs = []
            self._counts = {"total": 0, "done": 0, "ok": 0, "failed": 0}
            self._emit_tracks()
            self.progress.emit(0.0, "")
            self._emit_state("idle", self._counts)
        if kind in {"log", "all"}:
            self._log_lines = []
            self.log.emit("", "clear")
        self.toast.emit("Очищено", "info")

    @Slot()
    def pickInput(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self.parent(),
            "Выбрать файл треков",
            str(self._options.get("outputPath") or ""),
            "Текст и CSV (*.txt *.csv);;Все файлы (*.*)",
        )
        if path:
            self._options["inputPath"] = path
            self.inputPicked.emit(path)

    @Slot()
    def pickOutput(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self.parent(),
            "Папка сохранения",
            str(self._options.get("outputPath") or ""),
        )
        if path:
            self._options["outputPath"] = path
            self.outputPicked.emit(path)

    @Slot()
    def pasteYandex(self) -> None:
        """Reliable clipboard paste through Qt, used by the web Paste button."""
        text = QApplication.clipboard().text().strip()
        if text:
            self.yandexPasted.emit(text)
        else:
            self.toast.emit("Буфер обмена пуст", "warn")

    @Slot()
    def openOutput(self) -> None:
        path = str(self._options.get("outputPath") or "")
        if path and os.path.isdir(path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        else:
            self.toast.emit("Папка сохранения ещё не создана", "warn")

    @Slot()
    def copyLog(self) -> None:
        text = "\n".join(self._log_lines)
        QApplication.clipboard().setText(text)
        self.toast.emit("Лог скопирован", "ok")

    @Slot(dict)
    def setOptions(self, options: dict) -> None:
        if not isinstance(options, dict):
            return
        if "inputPath" in options:
            self._options["inputPath"] = str(options["inputPath"] or "")
        if "outputPath" in options:
            self._options["outputPath"] = str(options["outputPath"] or "")
        if "yandexInput" in options:
            self._options["yandexInput"] = str(options["yandexInput"] or "")
        if "skipExisting" in options:
            self._options["skipExisting"] = bool(options["skipExisting"])
        if "timeout" in options:
            self._options["timeout"] = max(5, _as_int(options["timeout"], 15))
        if "retries" in options:
            self._options["retries"] = max(0, _as_int(options["retries"], 2))

    @Slot(result="QVariantMap")
    def getState(self) -> dict:
        return {
            "status": self._status,
            "counts": dict(self._counts),
            "options": dict(self._options),
            "tracks": [song.to_dict() for song in self._songs],
            "log": "\n".join(self._log_lines),
        }


class MainWindow(QMainWindow):
    WIDTH = 1180
    HEIGHT = 672
    # True once the document has layouted at the real viewport size and the
    # module ran; the backed-filter stack is excluded here on purpose (a renderer
    # that dies on filters would otherwise never pass).
    _LAYOUT_PROBE = (
        "(() => {"
        " const root = document.documentElement;"
        " if (!root || !document.querySelector('.app-shell')) return false;"
        " const f = window.uiFinish || {};"
        ' return !!(root.hasAttribute("data-native-boot")'
        " && f.layout && window.innerWidth > 600);"
        "})()"
    )

    def __init__(self, page: QWebEnginePage | None = None) -> None:
        super().__init__()
        self._shown = True  # a plain construction shows the view straight away
        self._reveal_deadline = 0.0
        self._reveal_poll: QTimer | None = None
        self.setWindowTitle(core.APP_TITLE)
        self.setMinimumSize(1000, 620)
        self._center()

        self.api = Api(self)

        # Parent-less and kept as Python attributes: setCentralWidget reparents
        # nothing, so the C++ objects are not owned/deleted by the window layout.
        self.view: QWebEngineView = QWebEngineView()
        if page is not None:
            self.view.setPage(page)
        self.page: QWebEnginePage = self.view.page()  # ownership like the view
        # Hidden until shown: showing an unmapped window hands Chromium a
        # zero-size surface (see reveal_when_painted).
        self.view.hide()

        settings = self.page.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)

        # Dark viewport from the first committed frame: the document renders its
        # own opaque background, so neither white flash nor default-styled markup
        # can show through before styles.css/app.js are applied.
        self.page.setBackgroundColor(QColor("#070a12"))

        self.channel: QWebChannel = QWebChannel()  # also parent-less
        self.channel.registerObject("api", self.api)
        self.page.setWebChannel(self.channel)

        # A dead renderer never retries by itself: reload the page as a backstop.
        self.page.renderProcessTerminated.connect(self._on_renderer_gone)

        index = resource_path(os.path.join("web", "index.html"))
        if not os.path.isfile(index):
            raise FileNotFoundError(f"Не найден UI: {index}")
        self.view.load(QUrl.fromLocalFile(index))
        self.view.loadFinished.connect(self._on_load_finished)

        if os.environ.get("DSFL_SCREENSHOT"):
            QTimer.singleShot(5000, self._save_screenshot)

    def _on_load_finished(self, ok: bool) -> None:
        if not ok:
            return
        # app.js self-starts, but only once its DOMContentLoaded, which has
        # come and gone after a renderer eviction: re-enter it there.
        script = "window.__lazyPipBoot && !(window.uiFinish && window.uiFinish.layout) && window.__lazyPipBoot()"
        self.page.runJavaScript(script, lambda _v: None)

    def _on_renderer_gone(self, status, code) -> None:
        log_note(f"Рендерер остановлен ({status.name} {code}), перезагрузка UI.")
        QTimer.singleShot(300, lambda: self.view.reload())

    def reveal_when_painted(self) -> None:
        """Show the window at once and release the splash only when the page
        proves it rendered at a real viewport size.

        Chromium never lays out a hidden widget (``innerWidth`` stays 0 and
        ``visibilityState`` is ``hidden``), so the view must be attached and
        mapped before the layout handshake can ever pass. The splash stays on
        top until then, and a watchdog forces the swap after REVEAL_TIMEOUT.
        """

        self._shown = False
        self._reveal_deadline = time.monotonic() + REVEAL_TIMEOUT
        self._swap_central(self.view)
        self.view.show()
        self.show()
        self._fit_to_screen()
        QTimer.singleShot(0, self._fit_to_screen)
        QTimer.singleShot(150, self._fit_to_screen)
        self.raise_()
        self.activateWindow()
        self.view.setFocus()
        self._reveal_poll = QTimer(self)
        self._reveal_poll.timeout.connect(self._poll_layout)
        self._reveal_poll.start(150)

    def _fit_to_screen(self) -> None:
        """Keep the whole frame inside the available desktop.

        The fixed design is 1180x672, but the window frame adds a title bar.
        On a 1280x720 desktop at 150% scale (680 px available) a 672 px client
        would tuck its bottom edge under the taskbar, so shrink just enough to
        fit and re-center on the available area. Called more than once because
        the native decorations are only known after the first show.
        """

        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        frame = self.frameGeometry()
        client = self.geometry()
        extra_w = max(0, frame.width() - client.width())
        extra_h = max(0, frame.height() - client.height())
        width = max(self.minimumWidth(), min(self.WIDTH, avail.width() - extra_w - 8))
        height = max(self.minimumHeight(), min(self.HEIGHT, avail.height() - extra_h - 8))
        if (width, height) != (client.width(), client.height()):
            self.resize(width, height)
        frame = self.frameGeometry()
        dx = avail.center().x() - frame.center().x()
        dy = avail.center().y() - frame.center().y()
        if dx or dy:
            self.move(frame.x() + dx, frame.y() + dy)

    def _swap_central(self, widget) -> None:
        """Replace the central widget; this one keeps its size either way."""
        old = self.centralWidget()
        self.setCentralWidget(widget)
        if old is not None and old is not widget:
            old.hide()

    def _poll_layout(self) -> None:
        if self._shown:
            return
        if time.monotonic() >= self._reveal_deadline:
            self._swap_in_view()
            return
        self.view.page().runJavaScript(self._LAYOUT_PROBE, self._on_layout)

    def _on_layout(self, ready) -> None:
        if self._shown or ready is not True:
            return
        self._swap_in_view()

    def _swap_in_view(self) -> None:
        if self._shown:
            return
        self._shown = True
        self._reveal_poll.stop()
        self.view.setFocus()
        # Let the freshly shown surface commit a frame, then drop the splash
        # that covered everything until now.
        QTimer.singleShot(250, close_splash)

    def _center(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        # Fixed frame: the window never resizes with the desktop, so a game
        # overlay or resolution switch cannot trigger a relayout. 1180x672
        # (CSS pixels) needs 1180x710 physical on DPR 1.5 and still fits a
        # 1280x720 desktop, taskbar included.
        self.resize(self.WIDTH, self.HEIGHT)
        geometry = self.frameGeometry()
        geometry.moveCenter(available.center())
        self.move(geometry.topLeft())

    def _save_screenshot(self) -> None:
        try:
            folder = os.path.join(tempfile.gettempdir(), "opencode")
            os.makedirs(folder, exist_ok=True)
            # Screen grab by HWND: QWebEngineView.grab() re-renders the widget
            # in-place and disturbs Chromium's surface (frames go stale).
            screen = QGuiApplication.primaryScreen()
            hwnd = int(self.windowHandle().winId()) if self.windowHandle() else int(self.winId())
            pixmap = screen.grabWindow(hwnd)
            if pixmap.isNull():
                pixmap = self.view.grab()
            pixmap.save(os.path.join(folder, "qt_app_screen.png"))
        except Exception:
            pass

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        self.api.stop()
        if self._reveal_poll is not None:
            self._reveal_poll.stop()
        close_splash()
        event.accept()


def main() -> int:
    os.environ.setdefault(
        "QTWEBENGINE_CHROMIUM_FLAGS",
        "--disable-background-networking --disable-default-apps "
        "--disable-sync --no-first-run --disable-features=Translate,MediaRouter",
    )
    os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

    app = QApplication(sys.argv)
    app.setApplicationName(core.APP_TITLE)
    app.setOrganizationName("LazyPipl")
    icon_path = resource_path(os.path.join("web", "assets", "app.ico"))
    if os.path.isfile(icon_path):
        app.setWindowIcon(QIcon(icon_path))

    try:
        window = MainWindow()
    except Exception as exc:
        QMessageBox.critical(None, core.APP_TITLE, f"Не удалось запустить интерфейс:\n{exc}")
        return 1

    # The splash covers the screen; the window comes up with a placeholder and
    # the real view replaces it as soon as the page has rendered, then the
    # splash closes (15 s watchdog in any case).
    window.reveal_when_painted()
    QTimer.singleShot(15_000, close_splash)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
