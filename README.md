# Moo-backup

Система резервного копирования сайта на Moodle: bash-скрипты на Linux-хосте и GUI под Windows.

**Версия 1.1.0** · [Изменения](CHANGELOG.md) · [Восстановление](restore/RESTORE.md) · [Координация](docs/site-lock.md)

## Обновление с 1.0.3

1. Сохраните действующие скрипты, настройки, ключи и проверенную копию сайта. Распакуйте GUI в отдельный каталог. Переносите профили и ключи только на доверенную машину. Проверьте пути и параметры Extra перед **Deploy scripts**.
2. Приостановите расписания бэкапа и обновления. Дождитесь окончания экзаменов и исключите новые запуски на время перехода. Старые скрипты могут не учитывать общую блокировку.
3. Разверните полный комплект скриптов. Подготовьте постоянные файлы блокировок в dataroot до обновления правила доступа. Проверьте права пользователя PHP, оператора бэкапа, Restore и, при наличии, Toolboard по [инструкции](docs/site-lock.md).
4. Установите или обновите оба плагина из одной поставки. Нужны local_backupnotice 1.0.3 (2026122400) и quizaccess_backupnotice 1.0.4 (2026122900). Завершите обновление Moodle, обновите OPcache и очистите кеши. На общем сайте согласуйте переход обоих клиентов на библиотеку 1.0.0, протокол 1. Клиент rc.4 отклонит новую версию правила.
5. После выхода из обслуживания выполните env-check от имени оператора. Проверьте код 0, поле ok=true, версии и dataroot. В согласованное окно проведите симуляцию, затем контрольный бэкап и восстановление на отдельной копии. Возобновите расписания после успешной проверки.

**Симуляция действительно переводит сайт в режим обслуживания.** Она пропускает создание архивов и не даёт пригодной для восстановления копии.

---

**Предупреждение**: проект разрабатывается с активным участием AI ассистентов. Код и функциональность проверяются разработчиком. Багрепорты приветствуются.

---

## Структура проекта

| Каталог / файл      | Назначение                                                                     |
| ------------------- | ------------------------------------------------------------------------------ |
| `coordination/` | Протокол 1, комплект для Toolboard и проверки совместимости |
| `remote/`           | Скрипты бэкапа на Linux-хосте                                                  |
| `restore/`          | Скрипт и инструкция восстановления                                             |
| `gui/`              | Windows GUI (Python + tkinter)                                                 |
| `moodle-plugin/`    | `local_backupnotice` (баннер) + `quizaccess_backupnotice` (блок новых попыток) |
| `gui/profiles.json` | Подключения и секреты (создаётся GUI)                                          |
| `gui/keys/`         | SSH-ключи (по одному на профиль)                                               |
| `run-gui.bat`       | Запуск GUI под Windows (с проверкой venv и зависимостей)                       |
| `build-gui.ps1`     | Сборка portable ZIP (`dist/Moo-backup-portable-<версия>.zip`)                  |
| `VERSION`           | Версия проекта (SemVer), показывается в заголовке окна GUI                     |
| `CHANGELOG.md`      | История изменений                                                              |

---

## Portable ZIP (Windows, без Python)

На машине **разработчика** (Python 3.10+), должен быть построен venv (через `run-gui.bat` или вручную):

```powershell
.\build-gui.ps1
```

Сборщик проверяет состав поставки по спискам в `portable_package.py`. При добавлении серверного модуля или файла плагина обновите соответствующий список. Для изменённых шаблонов конфигурации после проверки содержимого обновите SHA-256 в `SAMPLES` (переводы строк LF). Храните рабочие профили и ключи отдельно от каталога сборки. Если они обнаружены в `dist\Moo-backup`, сборка остановится до перезаписи каталога.

Результат:

- `dist\Moo-backup\` — распаковываемая папка (`Moo-backup.exe`, `_internal\`, `remote\`, `restore\`, `moodle-plugin\`, `gui\`)
- `dist\Moo-backup-portable-<версия>.zip` — архив для передачи на prod-рабочую станцию

На целевой Windows-машине: распаковать ZIP в любой каталог, запустить `Moo-backup.exe`. При **первом запуске** (нет `gui/profiles.json`) сразу открывается окно **Connections** — создайте профиль и нажмите **Save**. Плагины Moodle — из `moodle-plugin\dist\*.zip` (см. `moodle-plugin\README.md`).

Обновление только bash-скриптов: заменить папку `remote\` из новой сборки → **Deploy scripts** в GUI (замена exe не обязательна).

---

## Быстрый старт (Windows)

![Основной экран](docs/screenshots/Mainscreen.jpg)

1. Запустите **`run-gui.bat`** (двойной щелчок) или вручную:

```powershell
cd Moo-backup
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python gui/main.py
```

2. В окне **Connections…** создайте подключение: SSH host/login/password, пути Moodle и архива.  
   При первом запуске portable/exe окно **Connections** открывается автоматически. ![Connections](docs/screenshots/Connections.jpg)
3. **Connect** → **Deploy scripts**.
4. На хосте (один раз): права на dataroot и CLI bootstrap — см. [Настройка хоста](#настройка-хоста-linux) (`--check-only` или ACL).
5. Подготовьте файлы блокировок по [инструкции](docs/site-lock.md). Установите плагины `local_backupnotice` (баннер) и **`quizaccess_backupnotice`** (блок новых попыток quiz во время ожидания).
6. Проверьте env-check и запустите **Run Backup**. Для симуляции выберите **Simulate backup**.

---

## Настройка подключений (GUI)

Все параметры Windows-GUI хранятся в **`gui/profiles.json`**.

- Несколько подключений, переключение в **Connection**.
- Шаблон: `gui/profiles.json.example`.
- Если вы форкнули проект - **не коммитьте** `profiles.json` и `gui/keys/`.

| Поле                        | Описание                                            |
| --------------------------- | --------------------------------------------------- |
| Display name                | Имя в списке                                        |
| SSH host / login / password | Доступ к хосту бэкапа                               |
| Site URL (FQDN)             | URL Moodle (справочно)                              |
| Moodle path on host         | Каталог кода Moodle (`BACKUPER_LOCATION`)           |
| Remote storage path         | Каталог бэкапов на хосте                            |
| Local archive (Windows)     | Локальное хранилище скачанных бэкапов               |
| Remote scripts dir          | Каталог скриптов на хосте, обычно `~/moobackup/bin` |

Группа **Extra** (необязательно, соседнее приложение) - см. [Дополнительные данные](#дополнительные-данные-extra).

---

## SSH-ключи

В **Connections… → SSH key**: Generate / Delete / Copy public key / Activate / Deactivate on host. Логика работы: создается соединение с логином и паролем, генерируется ключ, активируется на хосте, после чего соединение становится возможно по ключу.

GUI подключается **сначала по ключу**, при неудаче — по паролю. В статусной строке внизу окна: `Connected ok (key)` или `(password)`; слева — профиль, host, пути storage/archive.

---

## GUI: основные действия

Перед бэкапом Moodle показывает баннер и блокирует начало новых экзаменационных попыток. Учащиеся могут завершить начатые попытки. Предпросмотр преподавателя не задерживает обслуживание. **Cancel backup** отменяет бэкап. **Force backup** может прервать экзамен.

При известном сроке бэкапер ждёт до максимального оставшегося времени плюс 120 секунд. При неизвестном сроке по умолчанию отводится 4 часа и 120 секунд. BACKUP_QUIZ_UNKNOWN_MAX задаёт полный срок в секундах. Если попытки остаются открытыми, бэкап завершается с кодом 6 до включения обслуживания.

| Элемент                               | Действие                                                                       |
| ------------------------------------- | ------------------------------------------------------------------------------ |
| Run Backup / Restore / Deploy scripts | Бэкап, восстановление, выкладка скриптов                                       |
| Force backup / Cancel backup          | Во время ожидания quiz: форсировать или отменить (файл `control` на хосте)     |
| Full moodledata                       | `--full` — dataroot без исключений                                             |
| Simulate backup                       | Quiz + maintenance без архивов; задержка в GUI (**Delay (s)**, по умолчанию 5) |
| Open quiz attempts                    | Таблица активных попыток; обновление из лога и poll 30 с в фазе ожидания       |
| Remote / Local lists                  | Списки бэкапов; Download / Upload / Delete / View log                          |

Прогресс и quiz-данные приходят из маркеров stdout: `@PROGRESS`, `@QUIZ_ATTEMPTS`, `@BACKUP_WAIT`, `@BACKUP_DIR`.

---

## Настройка хоста (Linux)

### 1. Права на dataroot и CLI bootstrap

Пользователь бэкапа: **read** на moodledata, **write** в корень dataroot (maintenance + баннер), **write** на каталоги CLI bootstrap Moodle (`temp`, `cache`, `localcache`, `muc` — пути из `config.php` или дефолты относительно dataroot).

**Проверка** (от пользователя бэкапа, ACL на ФС не требуется):

```bash
~/moobackup/bin/setup-moodledata-acl.sh --check-only --moodle-root /var/www/moodle
# --user необязателен: по умолчанию текущий пользователь
# или: --dataroot /data/moodata
```

`--check-only` проверяет **фактические права** (read/traverse dataroot, запись в корень, bootstrap-каталоги, `quiz_backup.php list`). Подходит для сетевого dataroot без POSIX ACL.

**Настройка через ACL** (один раз, root; локальный том с пакетом `acl`):

```bash
sudo ~/moobackup/bin/setup-moodledata-acl.sh --user scripter --web-user www-data --moodle-root /var/www/moodle
```

Просмотр списка bootstrap-каталогов:

```bash
php ~/moobackup/bin/lib/parse_config.php /var/www/moodle --bootstrap-dirs
```

### 2. Quiz: `quiz_backup.php`

После ACL из п.1 `quiz_backup.php` запускается **от пользователя бэкапа** (например `scripter`) без sudo.

**Проверка:**

```bash
php ~/moobackup/bin/lib/quiz_backup.php list --moodle-root=/var/www/moodle
```

Если `php` не `/usr/bin/php`, укажите в `moodle-backup.env`:

```bash
MOOBACKUP_QUIZ_PHP=/usr/bin/php8.2
```

**Ручной вызов (обёртка с загрузкой env):**

```bash
~/moobackup/bin/lib/run_quiz_php.sh /var/www/moodle list
```

### 3. `moodle-backup.env`

**Deploy scripts** передаёт `~/moobackup/bin/moodle-backup.env` по SFTP без локального временного файла. Если задан пароль Extra, он хранится в этом файле открытым текстом. GUI проверяет права `0600` на файл и публикует его атомарной заменой. Сервер должен поддерживать `posix-rename@openssh.com` и права Unix. При отказе в замене прежний файл остаётся на месте.

Пример содержимого

```bash
BACKUPER_LOCATION=/var/www/moodle
BACKUPER_STORAGE_PATH=/home/scripter/moobackup
# MOOBACKUP_QUIZ_PHP=/usr/bin/php
```

---

## Запуск на хосте без GUI

Явно заданные параметры командной строки имеют приоритет над `moodle-backup.env`. Например, `--storage "/mnt/backup copy"` меняет только хранилище для текущего запуска. Путь к Moodle выбирается в порядке `--moodle-root`, `MOODLE_ROOT`, `BACKUPER_LOCATION`. При повторении параметра используется последнее значение. Проверка путей выполняется после применения аргументов.

```bash
~/moobackup/bin/moodle-backup.sh
~/moobackup/bin/moodle-backup.sh --full
~/moobackup/bin/moodle-backup.sh --simulate --simulate-seconds 30
~/moobackup/bin/moodle-backup.sh --force       # не ждать quiz-попытки
~/moobackup/bin/moodle-backup.sh --no-quiz-prep # без quiz/banner, со сверкой версий
```

Cron:

```cron
0 2 * * * /home/scripter/moobackup/bin/moodle-backup.sh >> /home/scripter/moobackup/cron.log 2>&1
```

---

## Состав бэкапа

Каталог `<remote storage>/YYYY-MM-DD_HH-MM-SS/` (multi-file; отдельные компоненты, не один общий архив):

| Файл                              | Описание                                                             |
| --------------------------------- | -------------------------------------------------------------------- |
| `database.sql.gz`                 | Дамп MariaDB/MySQL                                                   |
| `moodlecode.tar.gz`               | Код Moodle                                                           |
| `moodledata.tar.gz`               | Dataroot (с исключениями или `--full`)                               |
| `extrabase.sql.gz`                | Дамп БД соседнего приложения (если настроено, см. [Extra](#дополнительные-данные-extra)) |
| `extracode.tar.gz`                | Код соседнего приложения (если настроено)                            |
| `extradata.tar.gz`                | Данные соседнего приложения (если настроено)                         |
| `contrib-plugins.txt`             | Список сторонних плагинов (может понадобиться при disaster recovery) |
| `manifest.json`                   | Метаданные (`moo_backup_version`, `simulated: true` при `--simulate`) |
| `RESTORE.md`                      | Краткая инструкция restore                                           |
| `backup.log` / `backup.error.log` | Журналы                                                              |
| `control`                         | Временно: `force` / `cancel` во время ожидания quiz                  |

### Порядок бэкапа (quiz-aware, по умолчанию)

1. Захват общей блокировки сайта и проверка обоих плагинов через `env-check`.
2. Список открытых попыток.
3. Записать `backup-notice.json` (`block_new_quiz_attempts: true`) — блокировка новых попыток на всех quiz.
4. Ждать попытки `inprogress`/`overdue` с `preview = 0` (опрос каждые 30 с). Активные попытки продолжаются, новые блокирует `quizaccess_backupnotice`. Для продолжения нужны две нулевые проверки с интервалом не менее двух секунд.
5. **Maintenance ON** → удалить `backup-notice.json` (страница maintenance — двуязычная EN+RU в `climaintenance.html`).
6. Архивация: БД → code → moodledata → extra (если настроено) → finalize (или пауза при `--simulate`, по умолчанию 5 с).
7. **Maintenance OFF**.

### Флаги CLI

| Флаг                   | Эффект                                                                 |
| ---------------------- | ---------------------------------------------------------------------- |
| `--full`               | Полный moodledata                                                      |
| `--simulate`           | Шаги 1–5 как обычно; вместо архивов — пауза (см. `--simulate-seconds`) |
| `--simulate-seconds N` | Длительность паузы в simulate (по умолчанию **5**)                     |
| `--force`              | Не ждать quiz-попытки (шаг 4)                                          |
| `--no-quiz-prep`       | Пропустить подготовку экзаменов и баннер, сохранив сверку версий Moodle                                           |

### Moodle-плагины (баннер + блок новых попыток quiz)

**`local_backupnotice`** — site-wide баннер, пока есть `backup-notice.json`.  
Текст по умолчанию (EN+RU, одна строка): `Backup soon / finish tests · Скоро бэкап / завершите тесты · MM:SS` (таймер без подписи).  
Установка: ZIP **`local_backupnotice_moodle40-2026122400.zip`** (v1.0.3) из `moodle-plugin/dist/` (см. [moodle-plugin/README.md](moodle-plugin/README.md)).

**`quizaccess_backupnotice`** версии 2026122900 блокирует обычные и заранее созданные попытки, сохраняя возможность сдачи начатых экзаменов. Для штатной подготовки установите local 2026122400 и quizaccess 2026122900 и включите уведомления. При установке из исходников соберите оба ZIP командой `python moodle-plugin/build-zip.py` из корня проекта. Проверка готовности требует кода 0 и `ok=true`. Подробнее в [контракте v1](docs/site-lock.md).

Перед обновлением прочитайте [протокол координации](docs/site-lock.md). Установите плагин, настройте права на оба файла блокировок и исключите двойной захват через старые обёртки. Обновите GUI и выполните Deploy scripts. Для Backup обязательны оба модуля `lib/site_fs.py` и `lib/backup_supervisor.py`. Сверьте настройки Extra в профиле перед развёртыванием.

После аварийного прерывания используйте **Check site markers…**. Проверьте, что обслуживание действительно закончено. GUI запрашивает подтверждение отдельно для каждого распознанного маркера. Чужие и изменённые файлы сохраняются. [Порядок восстановления и команды CLI](docs/site-lock.md#служебные-файлы-и-сбои).
ZIP: `moodle-plugin/dist/quizaccess_backupnotice_moodle40-*.zip`.  
Тип при установке: **Quiz access rule**, папка **`backupnotice`** → путь `mod/quiz/accessrule/backupnotice/`.

Проверка:

```bash
php ~/moobackup/bin/lib/quiz_backup.php env-check --moodle-root=/var/www/moodle
# "quizaccess_backupnotice_installed": true
```

Баннер и блок новых попыток снимаются при включении maintenance (шаг 5).

---

## Дополнительные данные (extra)

На том же хосте может быть соседнее приложение со своей БД, кодом и данными. Их можно бэкапить вместе с Moodle — **в отдельные файлы**, чтобы восстанавливать вместе или по отдельности.

Настройка: **Connections… → Extra (neighbor application, optional)**, затем **Deploy scripts** (значения попадут в `moodle-backup.env`). Все поля необязательные; пустое поле = компонент не бэкапится, допустимо любое подмножество.

| Поле                      | Env на хосте                                  | Описание                                                                   |
| ------------------------- | --------------------------------------------- | -------------------------------------------------------------------------- |
| Database name             | `BACKUPER_EXTRA_DB`                           | Имя БД                                                                     |
| DB host / user / password | `BACKUPER_EXTRA_DB_HOST` / `_USER` / `_PASS`  | Учётка extra-БД; **пустое поле берётся из `config.php` Moodle** (по каждому) |
| Code path                 | `BACKUPER_EXTRA_CODE`                         | Абсолютный путь к каталогу кода                                            |
| Data path                 | `BACKUPER_EXTRA_DATA`                         | Абсолютный путь к каталогу данных                                          |

Пароль extra-БД хранится открытым текстом в `gui/profiles.json` и в `moodle-backup.env` на хосте (права `600`) — как и остальные секреты профиля.

Учётке БД нужны права на дамп: `SELECT`, `LOCK TABLES`, `SHOW VIEW`, `TRIGGER` (и `EVENT`/`PROCESS` по необходимости). Доступ к БД проверяется до включения maintenance (exit 3 при отказе).

Артефакты в каталоге бэкапа: `extrabase.sql.gz`, `extracode.tar.gz`, `extradata.tar.gz`; в `manifest.json` — секция `extra`. В списках GUI такие бэкапы помечены **`[EXTRA]`**. `--full` на extra не влияет, исключений нет.

### Ограничения: maintenance mode

Maintenance включается **только для Moodle**. Сигнал — появление файла **`<dataroot>/climaintenance.html`** (в корне moodledata; пока он существует, Moodle показывает страницу обслуживания). Файл создаётся перед архивацией и удаляется после неё — extra архивируется внутри этого окна.

Соседнее приложение само по себе на этот файл не реагирует и во время бэкапа продолжает работать и писать в свою БД и файлы. Если его можно настроить, пусть проверяет `file_exists('<dataroot>/climaintenance.html')` на входе и отдаёт страницу обслуживания — тогда extra бэкапится в том же режиме, что и Moodle.

Для бэкапа нужны права записи в dataroot и поддержка `renameat2(RENAME_NOREPLACE)`. Если безопасно создать файл обслуживания нельзя, бэкап прерывается. При замене или изменении маркера скрипт оставляет его на месте и сообщает об ошибке.

Если Extra продолжает запись во время maintenance Moodle, учитывайте ограничения.

- дамп БД делается с `--single-transaction` — консистентно для InnoDB, но не для MyISAM;
- файлы архивирует `tar`: если они меняются во время чтения, tar завершается с кодом 1 — это допускается (предупреждение в логе, архив сохраняется), но состояние файлов может быть неконсистентным.

### Восстановление extra

Пути Extra по умолчанию берутся из манифеста. Изменить их можно в GUI или через опции `--extra-*`. Подробности — [restore/RESTORE.md](restore/RESTORE.md).

Матрица для live-теста на хосте: extra пуст / только БД / только код / три поля; restore всего / только Moodle / только extra / бэкап без extra.

---

## Восстановление

См. [restore/RESTORE.md](restore/RESTORE.md). Restore в GUI — под отдельными credentials с write в webroot/dataroot.

Перед первым запуском обновите серверные скрипты через **Deploy scripts**. Для Restore нужны Bash 4.4+ и Python 3.8+. Если подходящего Python нет, GUI предложит отменить восстановление или установить Python из системных репозиториев через root или sudo.

Все выбранные архивы распаковываются во временные каталоги до замены файлов. Для данных и при невозможности переименования используется rsync. GUI при необходимости предложит его установку. Для непустых целей потребуется подтверждение. **Keep previous state (files and databases)** сохраняет прежние каталоги и дампы заменяемых БД для [ручного отката](restore/RESTORE.md#сохранение-состояния-перед-восстановлением). При восстановлении в копию проверьте отдельно имена БД и пути данных.

Оставьте поля БД пустыми для автоматического выбора реквизитов из действующего `config.php` Moodle и `moodle-backup.env` для Extra. При отсутствии `config.php` используется архивная копия. Подключения проверяются до распаковки. После восстановления Extra проверьте настройки приложения вручную.

В Restore отдельно выбираются БД, код и данные каждого приложения. GUI до запуска сверяет файлы с `manifest.json`, блокирует компоненты с расхождениями и отмечает все доступные. Сервер повторяет проверку. В CLI можно указать группу через `--only all|moodle|extra` или отдельные компоненты, например `--components database,extracode`.

**Restore не ждёт экзамены и не включает обслуживание автоматически.** До запуска исключите новые обращения, завершите экзамены и остановите веб-запись и cron. Для Extra отдельно остановите запись в приложение. После восстановления любого компонента Moodle проверьте результат очистки кешей и сверки кода с БД. Автоматического отката нет.

---

## Коды завершения бэкапа

| Код | Значение                                                 |
| --- | -------------------------------------------------------- |
| 0   | Успех                                                    |
| 1   | Конфигурация                                             |
| 2   | Ошибка включения или снятия обслуживания |
| 3   | БД                                                       |
| 4   | Архивация                                                |
| 5   | Отмена оператором во время ожидания quiz                 |
| 6   | Ошибка проверки Moodle или истечение ожидания активных экзаменов |
| 75  | Сайт занят. Проверьте уведомление и режим обслуживания |
| 77  | Не удалось получить блокировку. Проверьте права и файловую систему |

---

## Troubleshooting

| Симптом                                     | Решение                                                                             |
| ------------------------------------------- | ----------------------------------------------------------------------------------- |
| Первый запуск GUI: нет окна / сразу выход   | Обновить exe из последней сборки; должно открыться **Connections**                  |
| Cannot publish maintenance marker           | Проверить запись в dataroot, поддержку renameat2 и принадлежность маркера обслуживания |
| Exit 77                                      | Проверить доступ к файлам блокировок, Python и наличие lib/site_fs.py |
| Site busy (75)                              | Проверить другие операции, старт экзамена и маркеры. Постоянные lock-файлы не удалять |
| `--check-only` падает на ACL                | Обновить `setup-moodledata-acl.sh` (Deploy); в check-only ACL не обязателен         |
| quiz_backup.php list failed                 | `--check-only --moodle-root …`; write на temp/cache/localcache/muc                  |
| Open quiz attempts: 0 (есть попытки)        | Deploy; смотреть лог на `[ERROR] quiz`                                              |
| Backup exit 5                               | Отменён в фазе ожидания quiz                                                        |
| Backup exit 6                               | Quiz runner: `setup-moodledata-acl.sh --moodle-root`; `quizaccess_backupnotice`     |
| Quiz list OK вручную, в бэкапе нет          | Deploy последней версии `quiz.sh` (capture stdout + `/usr/bin/php`)                 |
| Backup exit 6, quizaccess not installed     | Установить `quizaccess_backupnotice` (обязателен для quiz-prep)                     |
| Новые попытки quiz во время ожидания бэкапа | `quizaccess_backupnotice` + Deploy `backup_notice.sh`                               |
| Failed to list contrib plugins              | **Deploy scripts**; проверить `quiz_backup.php contrib-list` от пользователя бэкапа |
| Backup exit 4, `tar failed with exit code 2` | В moodledata есть файлы без ACL (скопированы извне): повторно `sudo setup-moodledata-acl.sh --user … --moodle-root …`; детали — в логе (`tar stderr`) |
| Backup exit 3, `Cannot access extra database` | Проверить имя БД и учётку в группе Extra; пустые host/user/password = учётка Moodle (ей нужны права на extra-БД) |
| Backup exit 1, `Extra ... path not found` / `must be an absolute path` | Путь абсолютный, существует на хосте и читается пользователем бэкапа |

---

## Сборка для Toolboard

В исходном дереве версия библиотеки хранится в coordination/VERSION отдельно от VERSION приложения. Инструкция перехода находится в coordination/TOOLBOARD.md. Используйте согласованный архив toolboard-coordination-1.0.0.zip. Для проверки полученного файла сверяйте независимые SHA-256 архива и delivery/DELIVERY.json.

Команда `python coordination/build-zip.py` предназначена для сборки из исходников. Манифест содержит идентификатор коммита. Пересборка из релизной ветки даст другие контрольные суммы, даже если модули совпадают. Не заменяйте поставку Toolboard без согласования.

## Зависимости

- **Windows GUI:** Python 3.10+, tkinter, paramiko
- **Linux host** — Bash 4.4+, Python 3.8+, util-linux (findmnt, flock), PHP CLI с exec для env-check, tar, gzip, mariadb-dump или mysqldump, mariadb или mysql. Для публикации маркеров нужна поддержка renameat2 в libc, ядре и файловой системе. Пакет **acl** нужен для настройки локальных POSIX ACL. На CIFS/SMB3 скрипт проверяет действующие права без chmod и setfacl. Для проверки чтения маркеров добавьте `--web-user www-data`, указав фактического пользователя PHP.
- **Quiz helper** требует доступ к Moodle CLI, `quizaccess_backupnotice` 2026122900 и `local_backupnotice` 2026122400. В исходном дереве порядок проверки описан в coordination/compatibility.md.
