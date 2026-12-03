# Download Song For Lazy Pipl

Десктоп-приложение для ленивого скачивания треков по списку или из плейлиста Яндекс Музыки.

Основная версия использует **PySide6 + QtWebEngine**: интерфейс сделан на HTML/CSS/SVG с настоящим `backdrop-filter`, displacement/refraction и хроматической аберрацией. Chromium встроен в `.exe`, системный Edge/WebView2 **не нужен**.

## Возможности

- **Реальный liquid glass** по мотивам MIT-проекта [`nikdelvin/liquid-glass`](https://github.com/nikdelvin/liquid-glass): SVG `feDisplacementMap`, `feGaussianBlur`, `feColorMatrix`, `backdrop-filter`, reaction на курсор, specular rim.
- **Импорт треков** из:
  - файла `.txt` / `.csv`;
  - плейлиста **Яндекс Музыки** по ссылке или вставленному `<iframe ...>` HTML.
- **Полный импорт Yandex-плейлиста** через API Яндекс Музыки, включая большие плейлисты (тестовый на ~2925 треков), с fallback на парсинг страницы.
- **Скачивание** через несколько источников (HitMotop, Zvukofon, Drivemusic, Muzofond, SoundPool) с fallback-поиском ссылок.
- **Удобство**: вкладки «Файл» / «Яндекс Музыка», выбор папки сохранения, прогресс, статусы, лог, копирование/вставка, кнопка Stop.
- **Надёжность**: URL-кодирование, `User-Agent`, таймауты, повторы, потоковая загрузка в `.part` + atomic replace, санитизация имён, пропуск уже скачанных.
- **Standalone EXE**: Qt/Chromium упакованы PyInstaller, без дополнительных runtime загрузок и без установленного Edge/WebView2. На время распаковки показывается splash-экран.

## Быстрый старт (Windows, готовый EXE)

1. Открой `DownloadSongForLazyPipl.exe`.
2. Импортируй треки:
   - **Файл**: выбери `.txt`/`.csv` и нажми «Загрузить»;
   - **Яндекс Музыка**: вставь ссылку или `<iframe ...>` и нажми «Импортировать».
3. Выбери папку сохранения.
4. Нажми **«Скачать все»**.

## Импорт Яндекс Музыки

Поддерживаются форматы:

- `https://music.yandex.ru/playlists/lk....`
- `https://music.yandex.ru/users/<user>/playlists/<id>`
- `https://music.yandex.ru/iframe/playlist/<user>/<id>`
- HTML с iframe:

```html
<iframe frameborder="0" allow="clipboard-write" style="border:none;width:614px;height:556px;" width="614" height="556" src="https://music.yandex.ru/iframe/playlist/Nelamu11/3"></iframe>
```

> Импорт работает для публичных плейлистов и зависит от доступности/структуры сервисов Яндекс Музыки.

## Запуск из исходников

### 1. Установка Python

- Python 3.10+ (рекомендуется 3.12): https://www.python.org/downloads/
- При установке на Windows отметь **Add Python to PATH**.

### 2. Установка зависимостей

```bat
python -m pip install -r requirements.txt
```

### 3. Запуск

```bat
python desktop_app.py
```

Старый CustomTkinter-интерфейс остался как legacy fallback:

```bat
python app.py
```

## Сборка в EXE

### Скриптом

```bat
build_exe.bat
```

### Вручную

```bat
python -m pip install -r requirements.txt
python -m PyInstaller --noconfirm --clean build.spec
```

Готовый файл: `dist\DownloadSongForLazyPipl.exe`, копируется также в корень как `DownloadSongForLazyPipl.exe`.

Сборка описана в `build.spec`: onefile, windowed, иконка, splash, встроенный `web/`, исключены неиспользуемые модули PySide6, лишние локали, QML-переводы и отладочные ресурсы Chromium. Фактический размер текущей сборки: **~135 МБ** (141 017 345 байт) вместо ~218 МБ — экономия около 38%. Нижнюю границу задаёт QtWebEngine/Chromium: ядро `Qt6WebEngineCore.dll`, `icudtl.dat`, `v8_context_snapshot.bin` и `QtWebEngineProcess.exe` удалять нельзя.

> Бинарник не хранится в git (лимит GitHub — 100 МБ на файл). Готовый `.exe` прикладывается к GitHub Release.

## Формат входного файла

### TXT (таб-разделённый)

```txt
Название	Исполнитель	Длительность
Numb	Linkin Park	3:07
Believer	Imagine Dragons	3:24
```

### CSV

Поддерживаются колонки:

- `Название, Исполнитель, Длительность`
- `title, artist, duration`

## Структура проекта

- `desktop_app.py` — основной entry point: PySide6, QtWebEngine, QWebChannel bridge.
- `core.py` — backend без GUI: парсеры, Yandex API, загрузчик, отмена, `.part`.
- `web/index.html`, `web/styles.css`, `web/app.js` — liquid glass UI.
- `web/assets/` — локальные ассеты, иконка, splash и MIT-лицензия `nikdelvin/liquid-glass`.
- `tools/make_splash.py` — генератор картинки splash-экрана.
- `app.py` — legacy CustomTkinter fallback.
- `DownloadSongForLazyPipl.exe` — готовый exe.
- `build.spec` — описание сборки PyInstaller.
- `build_exe.bat` — сборка exe.
- `requirements.txt` — зависимости.
- `muzik.sample.txt` — пример входного файла.
- `docs/specs/` — согласованный дизайн.
- `docs/plans/` — план внедрения.

## Тесты

Backend и синтаксис:

```bat
python -m pytest -q tests/test_core.py tests/test_api.py
python -m py_compile core.py desktop_app.py tools/make_splash.py
```

Интеграционные smoke-тесты открывают реальное окно QtWebEngine:

```bat
python tests/smoke_ui.py
python tests/smoke_yandex.py
python tests/smoke_download.py
python tests/smoke_exe.py
python tests/smoke_splash.py
```

- `smoke_ui.py` — bridge, liquid-glass слои, вкладки, загрузка файла, вставка из буфера, копирование лога, очистка.
- `smoke_yandex.py` — импорт тестового публичного плейлиста (нужна сеть).
- `smoke_download.py` — скачивание одного реального трека во временную папку и Stop (нужна сеть).
- `smoke_exe.py` — проверка собранного EXE через локальный Chromium DevTools: bridge, glass-слои, вкладки, загрузка файла, скриншоты.
- `smoke_splash.py` — splash-экран собранного EXE: появление, размер картинки, скрытие после старта окна.

Splash-картинку можно перегенерировать: `python tools/make_splash.py`.

## Ограничения

- Источники скачивания зависят от доступности и текущей HTML-разметки.
- Импорт Яндекс Музыки рассчитан на публичные плейлисты; при изменениях на стороне Яндекса может потребоваться обновление парсера.
- Некоторые треки могут не находиться на источниках скачивания.
- SVG `backdrop-filter: url(...)` может отличаться в разных версиях QtWebEngine; fallback на CSS blur включён.
- Используй приложение только для контента, на скачивание которого у тебя есть права.

## Лицензии и атрибуция

- Эффект и ассеты адаптированы из [`nikdelvin/liquid-glass`](https://github.com/nikdelvin/liquid-glass), MIT © 2025 Nikita Stadnik. Текст лицензии: `web/assets/LICENSE.md`.
- Код [`renzyxx/WacOS`](https://github.com/renzyxx/WacOS) не копировался; репозиторий использован только как визуальный ориентир.
