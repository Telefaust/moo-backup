# Changelog

Формат: [Keep a Changelog](https://keepachangelog.com/ru/1.1.0/), версионирование: [SemVer](https://semver.org/lang/ru/).

Версия проекта (GUI, скрипты `remote/` и `restore/`) хранится в файле [`VERSION`](VERSION).
Плагины Moodle версионируются отдельно (`moodle-plugin/*/version.php`):
`local_backupnotice` 1.0.2, `quizaccess_backupnotice` 1.0.2.

## [Unreleased]

### Added
- Координация операций и регистрации попыток через flock. GUI сообщает о занятом сайте при коде 75.
- Проверка обычных и заранее созданных попыток, инструкция по обновлению и тесты Linux.

### Changed
- Для quiz-prep требуется quizaccess_backupnotice 2026062203. До обновления см. [порядок перехода](docs/site-lock.md).
- Скрипт публикует уведомление атомарно и проверяет принадлежность перед удалением.

## [1.0.3] — 2026-11-09

### Fixed
- GUI: неудачное подключение (Connect, выбор другого connection, автоподключение) теперь пишется в окно лога: `Connecting to <host> ...` и `Connection to <host> failed: <причина>`.

### Added
- `build-gui.ps1 -Unreleased`: сборка `Moo-backup-portable-unreleased.zip` для локальных коммитов; правило сборки ZIP при commit/push зафиксировано в CLAUDE.md.

## [1.0.2] — 2026-11-09

### Fixed
- Архивация (`progress.sh`): stderr tar больше не теряется в ветке с `pv`; при фатальной ошибке tar (код 2+) в лог пишутся первые 20 строк stderr и подсказка про ACL, скрипт завершается с `EXIT_ARCHIVE` (4) вместо кода tar.

## [1.0.1] — 2026-11-09

### Added
- Версионирование проекта: файл `VERSION`, `CHANGELOG.md`, `gui/version.py`.
- Версия в заголовке окна GUI.
- Поле `moo_backup_version` в `manifest.json` и строка версии в логе бэкапа.
- Версия в имени portable-архива: `Moo-backup-portable-<версия>.zip`.

### Fixed
- `build-gui.ps1`: сборка падала, т.к. искала `moodle-plugin\LICENSE` вместо `LICENSE.txt`.

## [1.0.0] — 2026-06-28

### Added
- Первый публичный релиз.
- Bash-скрипты бэкапа на Linux-хосте: multi-file бэкап (БД, код, moodledata, manifest), maintenance-режим, POSIX ACL.
- Quiz-aware flow: ожидание открытых попыток, баннер, Force/Cancel.
- Windows GUI (tkinter/paramiko): профили подключений, таблица попыток, Simulate, индикатор прогресса, deploy скриптов.
- Скрипт восстановления `restore/moodle-restore.sh` (live-тест не проводился).
- Плагины Moodle `local_backupnotice` и `quizaccess_backupnotice`.
- Portable-сборка для Windows (PyInstaller).
