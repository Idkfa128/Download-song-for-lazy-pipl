import threading

import pytest
from PySide6.QtCore import QCoreApplication, Qt

import core
import desktop_app


@pytest.fixture(scope="module")
def qapp():
    app = QCoreApplication.instance() or QCoreApplication([])
    yield app


def test_import_stop_sets_stopped_state(qapp, monkeypatch: pytest.MonkeyPatch):
    api = desktop_app.Api()
    started = threading.Event()
    release = threading.Event()
    states: list[str] = []

    def fake_fetch(url: str, timeout: int = 20):
        started.set()
        assert release.wait(3)
        return [core.Song(title="Numb", artist="Linkin Park")]

    monkeypatch.setattr(core, "fetch_yandex_playlist", fake_fetch)
    api.state.connect(lambda status, counts: states.append(status), Qt.ConnectionType.DirectConnection)

    api.importYandex("https://music.yandex.ru/playlists/lk.test")
    assert started.wait(3)
    api.stop()
    release.set()
    api._thread.join(3)

    assert states[0] == "importing"
    assert states[-1] == "stopped"
    assert api._songs == []
