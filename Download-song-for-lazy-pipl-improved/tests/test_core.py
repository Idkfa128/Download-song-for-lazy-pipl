from pathlib import Path

import pytest

import core


def test_sanitize_filename_replaces_forbidden_characters():
    assert core.sanitize_filename("A/B") == "A_B"
    assert core.sanitize_filename("  ..track..  ") == "track"


def test_read_songs_from_txt(tmp_path: Path):
    path = tmp_path / "songs.txt"
    path.write_text("Numb\tLinkin Park\t3:07\n", encoding="utf-8")

    songs = core.read_songs(str(path))

    assert songs == [core.Song(title="Numb", artist="Linkin Park", duration="3:07")]


def test_read_songs_from_csv(tmp_path: Path):
    path = tmp_path / "songs.csv"
    path.write_text(
        "title,artist,duration\nBeliever,Imagine Dragons,3:24\n",
        encoding="utf-8",
    )

    songs = core.read_songs(str(path))

    assert songs == [core.Song(title="Believer", artist="Imagine Dragons", duration="3:24")]


def test_parse_yandex_input_formats():
    assert core.parse_yandex_input(
        "https://music.yandex.ru/playlists/lk.2693c075-3cae-4fed-902b-01ab9f96076d"
    ) == "https://music.yandex.ru/playlists/lk.2693c075-3cae-4fed-902b-01ab9f96076d"

    assert core.parse_yandex_input(
        '<iframe src="https://music.yandex.ru/iframe/playlist/Nelamu11/3"></iframe>'
    ) == "https://music.yandex.ru/iframe/playlist/Nelamu11/3"

    assert core.parse_yandex_input("Nelamu11/3") == (
        "https://music.yandex.ru/users/Nelamu11/playlists/3"
    )


def test_downloader_skips_existing_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    output = tmp_path / "out"
    output.mkdir()
    (output / "Linkin Park - Numb.mp3").write_bytes(b"existing")

    downloader = core.Downloader(str(output))

    def fail_request(*args, **kwargs):
        raise AssertionError("network must not be used for existing files")

    monkeypatch.setattr(downloader, "_request", fail_request)

    result = downloader.download_song(core.Song(title="Numb", artist="Linkin Park"))

    assert result.ok is True
    assert result.message == "Уже существует"


def test_downloader_honours_cancel_before_request(tmp_path: Path):
    downloader = core.Downloader(str(tmp_path), is_cancelled=lambda: True)

    with pytest.raises(core.DownloadCancelled):
        downloader.download_song(core.Song(title="Numb", artist="Linkin Park"))
