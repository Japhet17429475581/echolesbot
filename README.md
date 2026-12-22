# GitHawk Verified Scanner — Telegram-форк

Лёгкий Telegram-бот на Python 3.10+, который принимает ссылки на GitHub-репозитории обычным текстовым сообщением, ищет секреты через TruffleHog и умеет работать в двух режимах: только `verified` и без live-проверки ключей. Бот работает через long polling и не требует публичного HTTPS-домена.

Приложение не читает `.env` и другие файлы конфигурации. Все параметры берутся из переменных окружения процесса, которые задаются на хосте.

## Что изменено относительно GitHawk

- Вместо списка репозиториев GitHub-организации пользователь отправляет боту ссылки вручную: по одной HTTPS-ссылке на строку.
- Загрузка документов и файл `repos.txt` не используются.
- Искусственного лимита на число репозиториев нет. Ограничение задаёт только максимальный размер одного сообщения Telegram.
- TruffleHog запускается отдельно для каждого URL. Режим `verified`:

  ```bash
  trufflehog github --repo <URL> --results=verified --exclude-detectors=Lob --json
  ```

  Режим без проверки ключей:

  ```bash
  trufflehog github --repo <URL> \
    --no-verification --results=verified,unverified,unknown \
    --exclude-detectors=Lob --json
  ```

- Если задан `GITHUB_TOKEN`, он передаётся TruffleHog через переменную окружения, а не через аргументы командной строки. Без токена публичные репозитории сканируются без авторизации. Telegram-токены и остальные переменные хоста в дочерний процесс не передаются.
- После каждого полностью обработанного репозитория с хотя бы одной находкой бот отправляет в Telegram JSON-файл отчёта с именем `<owner>__<repo>_<номер>.json`. Внутри — репозиторий, режим, статус, номер отчёта и полные находки, включая ключи без маскировки. Если после фильтрации находок ноль, файл не отправляется.
- Локальный файл в `results/` и логи сырые ключи не содержат: в локальном JSON пишется только маска (первые 8 символов для ключей длиннее 8 символов, иначе `[redacted]`).
- Во время скана доступны reply-кнопки `⏹ Отменить скан` и `⏭ Пропустить репозиторий`: отмена завершает весь скан, пропуск завершает только текущий процесс TruffleHog и переходит к следующему репозиторию.
- Неиспользуемые upstream-сканеры и Discord-уведомления удалены; активная логика разделена на небольшие модули с явными обязанностями.

## Как отправить ссылки

После `/start` бот отправляет постоянную нижнюю reply-клавиатуру (`ReplyKeyboardMarkup`: `resize_keyboard=true`, `is_persistent=true`):

- `🔎 Автопоиск` — поиск репозиториев через GitHub Search API;
- `✅ Ссылки verified` — ввод списка с live-проверкой ключей через API сервисов;
- `📋 Ссылки без проверки` — ввод списка без проверки ключей через внешние API;
- `📊 Статус` — текущий прогресс;
- `🔁 Повторить скан` — повтор последнего ручного или автоматического скана в том же режиме;
- `🔄 Повторить поиск` — повтор последнего поискового запроса GitHub;
- `🏠 Меню` — открыть главное меню;
- `❓ Помощь` — инструкция.

Пока идёт сканирование, нижняя reply-клавиатура заменяется на:

```text
⏹ Отменить скан | ⏭ Пропустить репозиторий
📊 Статус        | 🏠 Меню
```

`⏭ Пропустить репозиторий` завершает процесс TruffleHog для текущего большого или зависшего репозитория и продолжает скан со следующего. Пропущенный репозиторий не считается ошибкой и не получает JSON-отчёт; его количество отображается в итоговой сводке.

При `SCAN_WORKERS > 1` одновременно работают несколько репозиториев. Сообщение `/status` показывает активные задания с номерами и отдельными inline-кнопками `⏭ Пропустить #N`; reply-кнопка `⏭ Пропустить репозиторий` завершает самое старое активное задание.

После завершения скана появляется reply-клавиатура:

```text
🔁 Повторить скан | 🔄 Повторить поиск
🏠 Меню           | ✖️ Отмена
```

`🏠 Меню` возвращает главную reply-клавиатуру, `✖️ Отмена` закрывает набор действий и также возвращает главное меню. Контекстные inline-кнопки используются внутри мастера автопоиска: выбор режима, пресета, фильтров и подтверждение выдачи.

### Режимы сканирования

- **Verified** — TruffleHog проверяет найденные ключи через API сервисов и возвращает только подтверждённые активные ключи.
- **Без проверки** — TruffleHog запускается с `--no-verification`, не обращается к внешним API для проверки ключей и выводит все найденные совпадения. В JSON-отчёте для каждой находки указывается статус `unverified` или `unknown`.

В обоих режимах детектор `Lob` исключается.

### Фильтрация тестового мусора

По умолчанию включён фильтр, который пропускает находки из тестовых и демонстрационных мест:

- каталоги `test`, `tests`, `testing`, `__tests__`, `spec`, `specs`, `mock`, `mocks`, `__mocks__`, `fixture`, `fixtures`, `testdata`, `test_data`, `example`, `examples`, `sample`, `samples`, `demo`, `demos`;
- файлы вида `test_*.py`, `*_test.py`, `*.test.js`, `*.spec.ts`, `mock_*.js`, `*.mock.ts`, `fixture*`, `sample*`, `example*`, `dummy*`, `.env.example`, `.env.test`;
- заглушки и явно фиктивные значения: `example`, `sample`, `dummy`, `fake`, `mock`, `notareal`, `changeme`, `replace_me`, `your_token`, `test_secret`, `password123`, `admin:admin@`, `localhost`, `127.0.0.1`, `<placeholder>` и т. п.;
- детекторы из списка исключений (по умолчанию `Lob`).

Дополнительная настройка через переменные окружения хоста:

- `FINDING_FILTER_ENABLED` — `true` по умолчанию; `false` полностью отключает фильтрацию;
- `FINDING_EXTRA_PATH_PATTERNS` — дополнительные regex путей через `;`, например `generated/;vendor/`;
- `FINDING_EXTRA_SECRET_PATTERNS` — дополнительные regex значений секретов через `;`, например `internal-only;dummy_prod`;
- `FINDING_EXTRA_EXCLUDE_DETECTORS` — дополнительные детекторы через `;` или `,`, например `URI;CustomDetector`.

Отфильтрованные записи не сохраняются в `findings`, не попадают в локальный JSON и не отправляются в Telegram.

### Параллельное сканирование

`ScanManager` использует ограниченный пул worker-потоков: каждый worker запускает отдельный процесс TruffleHog, а единый контроллер обновляет прогресс, отправляет JSON-отчёты и итоговую сводку. Это позволяет сканировать несколько репозиториев одновременно без параллельных запросов к Telegram API.

Рекомендации по `SCAN_WORKERS`:

- `1` — безопасный режим по умолчанию, подходит для Bothost с небольшим лимитом памяти;
- `2` — хороший баланс для VPS с 1–2 ГБ RAM;
- `3–4` — для более мощного VPS при наличии `GITHUB_TOKEN`.

`TRUFFLEHOG_CONCURRENCY` ограничивает внутреннюю параллельность каждого процесса TruffleHog. При нескольких worker-процессах не стоит оставлять её слишком высокой, иначе растёт нагрузка на GitHub и проверяемые API.

### Автопоиск репозиториев

Кнопка `🔎 Автопоиск репозиториев` запускает отдельный мастер:

1. Выбор режима сканирования: `verified` или без проверки.
2. Выбор пресета или собственных фильтров.
3. Ввод любого положительного количества репозиториев. GitHub Search API отдаёт максимум 1000 результатов на один запрос.
4. Предпросмотр выдачи GitHub с количеством звёзд, языком и датой обновления.
5. Подтверждение и последовательное сканирование через существующий `ScanManager`.

Пресеты: `📦 Малые (<50⭐)`, `🆕 Новые (30 дней)`, `🔥 Активные (7 дней)`, `⭐ Популярные (500+)`. Пресет «Малые» использует `stars:0..49`, исключает форки и архивы, ограничивает публичными репозиториями и ищет обновлявшиеся за последний год.

Собственные фильтры задаются одним сообщением:

```text
keywords: telegram bot
topics: telegram, bot
language: Python
stars: 0..49
forks: 0..
size_max_kb: 204800
pushed_days: 365
created_days:
license: mit
user:
org:
include_forks: false
include_archived: false
public_only: true
sort: updated
order: desc
limit: 10
```

Бот строит запрос к `GET https://api.github.com/search/repositories`; каждая страница GitHub Search API содержит до 100 результатов. При наличии `GITHUB_TOKEN` действует авторизованный лимит GitHub Search API (до 30 запросов в минуту), без токена — публичный (до 10 запросов в минуту). В предпросмотре доступны inline-кнопки `▶️ Сканировать N реп.`, `🔄 Повторить поиск`, `✏️ Изменить фильтры` и `✖️ Отмена`. После завершения скана нижняя reply-клавиатура содержит `🔄 Повторить поиск`, `🔁 Повторить скан`, `🏠 Меню` и `✖️ Отмена`. Последний поиск и последний скан запоминаются в памяти процесса бота.

Чтобы автопоиск не зацикливался на первой странице, GitHub возвращает страницы по 100 результатов, а бот переходит к следующим страницам, пока не наберёт `N` новых репозиториев. Если ввести больше 1000, бот просканирует все доступные результаты: GitHub Search API ограничивает один поисковый запрос максимумом в 1000 результатов. Уже показанные и просканированные репозитории сохраняются в `STATE_DIR/discovery_seen.json` и исключаются из будущих выдач. Дубли дополнительно отбрасываются по `owner/repo` без учёта регистра как в выдаче, так и в очереди сканирования. История хранит до 100 000 последних уникальных репозиториев.

Поддерживаются три варианта:

1. Отправить список одним сообщением, каждая ссылка с новой строки:

   ```text
   https://github.com/owner/repository-one
   https://github.com/owner/repository-two
   ```

2. Отправить `/scan`, а затем следующим сообщением прислать ссылки столбиком.
3. Отправить `/scan` и ссылки в одном сообщении:

   ```text
   /scan https://github.com/owner/repository-one
   https://github.com/owner/repository-two
   ```

После получения списка бот сразу запускает сканирование в выбранном режиме. Если режим не выбирался кнопкой, используется `verified`. Пустые строки, комментарии с `#` и дубликаты игнорируются. Некорректные строки пропускаются с указанием номера строки; валидные ссылки при этом сканируются.

Другие команды:

- `/status` — показать текущий прогресс;
- `/cancel` — закрыть ввод и вернуться в главное меню;
- `/help`, `/start` — справка и главное меню.

Бот отвечает в том же чате, из которого пришло сообщение или нажатие кнопки. Настраивать Telegram chat ID не нужно: доступ к боту определяется доступом к самому боту в Telegram.

## Переменные окружения

Обязательная переменная одна:

```bash
export TELEGRAM_BOT_TOKEN='123456789:токен_от_BotFather'
```

- `TELEGRAM_BOT_TOKEN` — токен бота от [@BotFather](https://t.me/BotFather). На Bothost можно не задавать его вручную: платформа сама передаёт `TELEGRAM_BOT_TOKEN` и `BOT_TOKEN`. В коде также поддерживаются алиасы `TELEGRAM_TOKEN` и `API_TOKEN`.

Необязательные:

- `GITHUB_TOKEN` — GitHub classic PAT с минимальными правами чтения: `public_repo` для публичных репозиториев или `repo` для приватных. Без него можно сканировать публичные репозитории, но лимиты GitHub API будут ниже, а приватные репозитории будут недоступны.
- `SCAN_TIMEOUT_SECONDS` — таймаут одного репозитория, по умолчанию `1800`;
- `SCAN_WORKERS` — число параллельных воркеров сканирования, по умолчанию `1`, допустимо `1–4`;
- `TRUFFLEHOG_CONCURRENCY` — внутренняя параллельность одного процесса TruffleHog, по умолчанию `4`, допустимо `1–32`;
- `TRUFFLEHOG_BIN` — путь или имя бинарника TruffleHog, по умолчанию `trufflehog`;
- `DATA_DIR` — базовый каталог для `results/` и `state/`; на Bothost платформа сама задаёт `/app/data`;
- `RESULTS_DIR` — каталог JSON-результатов, по умолчанию `$DATA_DIR/results`, а без `DATA_DIR` — `results` относительно каталога проекта;
- `STATE_DIR` — каталог состояния Telegram long polling, по умолчанию `$DATA_DIR/state`, а без `DATA_DIR` — `state`;
- `FINDING_FILTER_ENABLED`, `FINDING_EXTRA_PATH_PATTERNS`, `FINDING_EXTRA_SECRET_PATTERNS`, `FINDING_EXTRA_EXCLUDE_DETECTORS` — настройка фильтрации тестовых/mock-находок, описанная выше.

Бот не загружает `.env`, `config/secrets.env` и другие файлы. Значения читаются непосредственно из окружения процесса через `os.environ`.

## Требования

- Python 3.10+;
- Git 2.20+;
- TruffleHog v3 в `PATH`;
- исходящий HTTPS с VPS к GitHub, Telegram API и сервисам, которые TruffleHog использует для проверки ключей;
- системное время, синхронизированное через NTP.

## Структура проекта

```text
bot.py                      # точка входа и long polling
main.py                     # совместимый алиас для bot.py
entrypoint.py               # права на /app/data и сброс root для Docker/Bothost
core/
  config.py                 # переменные окружения и Config
  repo_list.py              # разбор и валидация ссылок GitHub
  github_discovery.py       # GitHub Search API, фильтры и пресеты
  discovery_flow.py         # мастер автопоиска и replay-сценарии
  discovery_ui.py           # тексты и кнопки автопоиска
  repo_scanner.py           # запуск TruffleHog и очистка результатов
  scan_manager.py           # пул воркеров, очередь заданий, прогресс и сводки
  bot_app.py                # команды, callback-кнопки и сценарии чата
  ui.py                     # тексты, клавиатуры и безопасное форматирование
  reply_keyboard.py         # постоянные ReplyKeyboardMarkup-клавиатуры
  telegram_api.py           # минимальный клиент Telegram Bot API
  storage.py                # атомарная запись JSON и offset polling
utils/
  secrets.py                # маскировка ключей
tests/                      # unit-тесты без реальных Telegram и TruffleHog
```

## Быстрый старт

```bash
git clone https://github.com/Japhet17429475581/echolesbot.git githawk
cd githawk

python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt

export TELEGRAM_BOT_TOKEN='123456789:токен_от_BotFather'

# Опционально: нужно для приватных репозиториев и повышенных лимитов GitHub
export GITHUB_TOKEN='github_classic_pat'

python bot.py
```

После запуска отправь боту `/start` или сразу пришли ссылки столбиком.

## Результаты

Для каждого репозитория создаётся файл `results/<owner>__<repo>.json`:

```json
{
  "repository": "https://github.com/owner/repo",
  "scanned_at": "2026-12-20T12:00:00Z",
  "mode": "verified",
  "status": "ok",
  "finding_count": 1,
  "verified_count": 1,
  "error": null,
  "findings": [
    {
      "detector": "AWS",
      "file": "config/prod.env",
      "line": 12,
      "commit": "0123456789abcdef0123456789abcdef01234567",
      "masked_secret": "AKIA1234...",
      "verification": "verified"
    }
  ]
}
```

Локальный файл `results/<owner>__<repo>.json` хранит только `masked_secret`: поля с сырым значением ключа в него не записываются, как и в логи. Отдельно для Telegram формируется отчёт `<owner>__<repo>_<номер>.json`, где номер — позиция репозитория в текущем запуске, а находки содержат полные ключи. Если после фильтрации `finding_count` равен нулю, Telegram-отчёт не формируется и не отправляется; локальный файл со статусом и пустым списком находок остаётся для диагностики. Каталоги `results/` и `state/` должны быть доступны только пользователю сервиса (`chmod 700 results state`). В Docker и на Bothost при заданном `DATA_DIR=/app/data` результаты лежат в `/app/data/results`, а состояние — в `/app/data/state`. Поскольку Telegram-отчёты содержат полные ключи, доступ к чату с ботом должен быть ограничен.

Структура Telegram-отчёта:

```json
{
  "repository": "https://github.com/owner/repo",
  "report_number": 1,
  "mode": "verified",
  "status": "ok",
  "finding_count": 1,
  "error": null,
  "findings": [
    {
      "detector": "AWS",
      "file": "config/prod.env",
      "line": 12,
      "commit": "0123456789abcdef0123456789abcdef01234567",
      "secret": "FULL-KEY-VALUE",
      "verification": "verified"
    }
  ]
}
```

## Запуск в Docker

`Dockerfile` собирает образ Python 3.12 с Git и готовым TruffleHog внутри контейнера. Это самый простой способ, если бот уже работает в Docker или на хостинге с перезапуском контейнера.

Версия TruffleHog закреплена (`3.100.2`) для воспроизводимости сборки. Обновить её можно через `TRUFFLEHOG_IMAGE=trufflesecurity/trufflehog:<версия> docker compose build --no-cache` или `docker build --build-arg TRUFFLEHOG_IMAGE=trufflesecurity/trufflehog:<версия> .`.

```bash
export TELEGRAM_BOT_TOKEN='123456789:токен_от_BotFather'

# Опционально
export GITHUB_TOKEN='github_classic_pat'

docker compose up -d --build
docker compose ps
docker compose logs -f
```

`docker-compose.yml` передаёт переменные из окружения хоста и не требует `.env`-файла. Каталоги `/app/data/results` и `/app/data/state` вынесены в volumes `results` и `state`, поэтому JSON-результаты и Telegram offset сохраняются между перезапусками контейнера.

Без Compose:

```bash
docker build -t echolesbot .
docker run -d \
  --name echolesbot \
  --restart unless-stopped \
  --init \
  -e TELEGRAM_BOT_TOKEN \
  -e GITHUB_TOKEN \
  -v echolesbot_results:/app/data/results \
  -v echolesbot_state:/app/data/state \
  echolesbot
```

## Деплой на Bothost

Bothost запускает проект в Docker и на части нод монтирует `/app` с исходниками при старте. Поэтому в `Dockerfile` код специально расположен в `/usr/src/app`, TruffleHog — в `/usr/local/bin/trufflehog`, а изменяемые данные — в `/app/data`. Это соответствует [рекомендациям Bothost для кастомного Dockerfile](https://bothost.ru/docs/custom-dockerfile) и [справочнику ошибок деплоя](https://bothost.ru/docs/common-errors).

Настройки бота в Bothost:

1. **Git URL:** `https://github.com/Japhet17429475581/echolesbot.git`
2. **Ветка:** `main`
3. В блоке «Дополнительные настройки» включи **«Использовать собственный Dockerfile»**.
4. Токен Telegram укажи в форме создания бота. Bothost сам передаст его как `TELEGRAM_BOT_TOKEN` / `BOT_TOKEN`.
5. `GITHUB_TOKEN` добавляй только при необходимости: для приватных репозиториев и повышенных лимитов GitHub.
6. После обновления кода нажимай **«Сохранить и пересобрать»** или запускай **новый деплой**. Обычный рестарт не пересобирает образ и не копирует новые файлы.

Если включён автоматически сгенерированный Dockerfile без нашего файла, TruffleHog в образ не попадёт. Для этого форка нужен собственный `Dockerfile` из корня репозитория.

## Запуск через systemd на VPS

Пример unit-файла: `deploy/githawk-bot.service`. Он рассчитан на каталог `/opt/githawk/app` и пользователя `githawk`.

```bash
sudo apt update
sudo apt install -y git python3 python3-venv python3-pip curl

# Официальный установщик TruffleHog
curl -sSfL https://raw.githubusercontent.com/trufflesecurity/trufflehog/main/scripts/install.sh \
  | sudo sh -s -- -b /usr/local/bin

trufflehog --version
git --version

sudo useradd --system --create-home --shell /usr/sbin/nologin githawk
sudo install -d -o githawk -g githawk /opt/githawk

sudo -u githawk git clone \
  https://github.com/Japhet17429475581/echolesbot.git \
  /opt/githawk/app

cd /opt/githawk/app
sudo -u githawk python3 -m venv .venv
sudo -u githawk .venv/bin/pip install -r requirements.txt
sudo -u githawk mkdir -p results state
sudo -u githawk chmod 700 results state

sudo cp deploy/githawk-bot.service /etc/systemd/system/githawk-bot.service
sudo systemctl daemon-reload
sudo systemctl enable --now githawk-bot

sudo systemctl status githawk-bot --no-pager
sudo journalctl -u githawk-bot -f
```

Сервис должен получить `TELEGRAM_BOT_TOKEN` из окружения, настроенного на хосте. `GITHUB_TOKEN` можно добавить при необходимости. Приложение не создаёт и не читает `.env`. Если systemd на хосте не передаёт эти переменные автоматически, добавь их штатным для твоего хоста способом, например через `Environment=` в drop-in `systemctl edit githawk-bot`; значения остаются в конфигурации хоста и не попадают в репозиторий.

Логи содержат только имена репозиториев, статусы и типы ошибок. Токены и сырые ключи туда не записываются.

## Ошибка «TruffleHog не найден в PATH»

Это означает, что процесс бота не видит бинарник `trufflehog`. `pip install -r requirements.txt` его не устанавливает. Если процесс падает сразу после старта и логи повторяются, процесс-менеджер просто перезапускает упавший бот.

Для запуска без Docker установи бинарник на хосте:

```bash
curl -sSfL https://raw.githubusercontent.com/trufflesecurity/trufflehog/main/scripts/install.sh \
  | sudo sh -s -- -b /usr/local/bin

command -v trufflehog
trufflehog --version
sudo systemctl restart githawk-bot
```

Если сервис всё ещё не видит бинарник, задай абсолютный путь в его окружении:

```bash
export TRUFFLEHOG_BIN=/usr/local/bin/trufflehog
```

Для Docker установка на хосте не поможет: бинарник должен быть внутри образа. В этом репозитории он уже копируется из официального образа TruffleHog в `/usr/local/bin/trufflehog`. Пересобери контейнер:

```bash
docker compose build --no-cache
docker compose up -d
docker compose logs -f
```

На Bothost после обновления репозитория включи «Использовать собственный Dockerfile» и запусти новый деплой. Если видишь `ModuleNotFoundError: No module named 'core.repo_list'`, проверь, что деплоится ветка `main` с файлами `core/__init__.py` и `core/repo_list.py`, и что используется именно свежий образ из нового деплоя.

## PermissionError при записи в `/app/data`

Bothost подменяет `/app/data` постоянным томом при запуске, поэтому права, выставленные в `Dockerfile`, могут не примениться. В этом проекте `entrypoint.py` при старте контейнера от root создаёт `/app/data/results` и `/app/data/state`, назначает их владельцем пользователя `githawk` (UID `10001`), выставляет режим `700` и только после этого сбрасывает root-права и запускает `bot.py`.

Если в логах есть `Could not persist Telegram offset (PermissionError)` или `Repository scan failed ... (PermissionError)`, нужен новый деплой с пересборкой образа из свежего `main`. Одного рестарта контейнера недостаточно.

## Проверка

```bash
python -m unittest discover -s tests -v
```

Тесты используют подменённые запуск TruffleHog и GitHub Search API и проверяют ручной ввод ссылок, автопоиск без лимита 100 с ограничением GitHub в 1000 результатов, параллельные worker-потоки, выборочный пропуск job, presets/фильтры, reply-кнопки, оба режима сканирования, отмену, фильтрацию test/mock/placeholder-находок, отсутствие Telegram-отчёта при нуле находок и отправку полных JSON-отчётов файлом при наличии находок.
