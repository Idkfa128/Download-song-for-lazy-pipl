# Download Song For Lazy Pipl v2

Standalone Windows-приложение (Tkinter + PyInstaller) для импорта треков и скачивания аудио.

## Возможности

- Современный тёмный GUI (Tkinter/ttk).
- Импорт треков из файла `.txt` / `.csv`.
- Импорт плейлиста Яндекс Музыки по ссылке или по вставленному `<iframe ...>` HTML.
- Поиск/скачивание через HitMotop и Zvukofon.
- Пропуск уже скачанных, таймаут, повторы, остановка загрузки.
- Потоковое скачивание, санитизация имён файлов, лог и таблица результатов.
- Сборка в один `exe` без дополнительных загрузок рантайма (Python runtime bundled PyInstaller).

## Импорт Яндекс Музыки

Вставьте в поле одно из:

- ссылку на плейлист: `https://music.yandex.ru/playlists/...`
- ссылку вида `https://music.yandex.ru/users/<user>/playlists/<id>`
- iframe HTML, например:

```html
<iframe ... src="https://music.yandex.ru/iframe/playlist/Nelamu11/3"></iframe>
```

Приложение извлечёт URL, загрузит публичную страницу плейлиста и попробует распарсить треки.

## Запуск

### Готовый EXE
`DownloadSongForLazyPipl.exe`

### Из исходников
```bat
python -m pip install -r requirements.txt
python app.py
```

### Сборка EXE
```bat
build_exe.bat
```

или вручную:
```bat
python -m PyInstaller --noconfirm --clean --onefile --windowed --name "DownloadSongForLazyPipl" app.py
```

## Ограничения

- Импорт Яндекс Музыки работает для публичных плейлистов и зависит от структуры страницы Яндекс Музыки.
- Скачивание зависит от доступности/разметки источников (HitMotop, Zvukofon).
- Используйте только для контента, на который у вас есть права/разрешение.