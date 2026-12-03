# Download Song For Lazy Pipl

Десктоп-приложение для ленивого скачивания треков по списку или из плейлиста Яндекс Музыки.  
Проект вырос из простого CLI-скрипта в полноценный GUI с импортом, логами, прогрессом и сборкой в standalone `.exe`.

> **Новая версия:** современный liquid-glass интерфейс на PySide6 + QtWebEngine находится в [`Download-song-for-lazy-pipl-improved/`](Download-song-for-lazy-pipl-improved). Готовый `.exe` — в [Releases](https://github.com/Idkfa128/Download-song-for-lazy-pipl/releases).

## Возможности

- **Современный GUI** (CustomTkinter, тёмная тема, сплеш-экран, плавные элементы интерфейса).
- **Импорт треков** из:
  - файла `.txt` / `.csv`;
  - плейлиста **Яндекс Музыки** по ссылке или вставленному `<iframe ...>` HTML.
- **Полный импорт Yandex-плейлиста** через API Яндекс Музыки (включая большие плейлисты), с fallback на парсинг страницы.
- **Скачивание** через HitMotop и Zvukofon.
- **Удобство работы**: выбор папки сохранения, прогресс-бар, статусы по трекам, лог, копирование/вставка, кнопка Стоп.
- **Надёжность**: URL-кодирование, корректная сборка ссылок, `User-Agent`, таймауты, повторы, потоковая загрузка, санитизация имён файлов, пропуск уже скачанных.
- **Standalone EXE**: можно запускать без установленного Python (если используешь готовый exe).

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
Импорт работает для публичных плейлистов и зависит от доступности/структуры сервисов Яндекс Музыки.
Запуск из исходников
1. Установка Python
- Установи Python 3.10+ (рекомендуется 3.12): https://www.python.org/downloads/
- При установке на Windows отметь Add Python to PATH.
2. Установка зависимостей
python -m pip install -r requirements.txt
3. Запуск
python app.py
Сборка в EXE
Вариант 1 — скриптом
build_exe.bat
Вариант 2 — вручную
python -m pip install -r requirements.txt
python -m PyInstaller --noconfirm --clean --onefile --windowed --collect-all customtkinter --name "DownloadSongForLazyPipl" app.py
Готовый файл: dist\DownloadSongForLazyPipl.exe.
Формат входного файла
TXT (таб-разделённый)
Название	Исполнитель	Длительность
Numb	Linkin Park	3:07
Believer	Imagine Dragons	3:24
CSV
Поддерживаются колонки вроде:
- Название, Исполнитель, Длительность
- title, artist, duration
Структура проекта
- app.py — основной GUI + логика импорта/скачивания
- DownloadSongForLazyPipl.exe — готовый exe (если собран/добавлен)
- build_exe.bat — сборка exe
- requirements.txt — зависимости
- muzik.sample.txt — пример входного файла
- README.md — документация
Ограничения
- Источники скачивания (HitMotop, Zvukofon) зависят от их доступности и текущей HTML-разметки.
- Импорт Яндекс Музыки рассчитан на публичные плейлисты; при изменениях на стороне Яндекса может потребоваться обновление парсера/API-логики.
- Некоторые треки могут не находиться на источниках скачивания.
- Используй приложение только для контента, на скачивание которого у тебя есть права/разрешение.
Обратная связь
Если нашёл баг или есть идея для улучшения — открывай issue или присылай предложения.
