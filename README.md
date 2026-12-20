# GitHawk Verified Scanner — Telegram-форк

Лёгкий Telegram-бот на Python 3.10+, который принимает ссылки на GitHub-репозитории обычным текстовым сообщением, проверяет их через TruffleHog и присылает только подтверждённые (`verified`) находки. Бот работает через long polling и не требует публичного HTTPS-домена.

Приложение не читает `.env` и другие файлы конфигурации. Все параметры берутся из переменных окружения процесса, которые задаются на хосте.

## Что изменено относительно GitHawk

- Вместо списка репозиториев GitHub-организации пользователь отправляет боту ссылки вручную: по одной HTTPS-ссылке на строку.
- Загрузка документов и файл `repos.txt` не используются.
- Искусственного лимита на число репозиториев нет. Ограничение задаёт только максимальный размер одного сообщения Telegram.
- TruffleHog запускается отдельно для каждого URL командой:

  ```bash
  trufflehog github --repo <URL> --results=verified --exclude-detectors=Lob --json
  ```

- Если задан `GITHUB_TOKEN`, он передаётся TruffleHog через переменную окружения, а не через аргументы командной строки. Без токена публичные репозитории сканируются без авторизации. Telegram-токены и остальные переменные хоста в дочерний процесс не передаются.
- Результаты сохраняются по одному JSON-файлу на репозиторий в `results/`. Сырой ключ удаляется сразу после вычисления маски и не попадает в JSON, логи или Telegram.
- Telegram-алерты содержат только тип детектора, файл со строкой, коммит и маску ключа: первые 8 символов для ключей длиннее 8 символов, иначе `[redacted]`.

## Как отправить ссылки

После `/start` бот показывает inline-меню с кнопками:

- `📝 Ввести ссылки` — переводит сообщение в режим ожидания списка и добавляет кнопку `✖️ Отмена`;
- `📊 Статус` — показывает прогресс и кнопки `🔄 Обновить` / `🏠 Меню`;
- `🔁 Повторить` — повторно запускает последний список, отправленный в текущем процессе бота;
- `❓ Помощь` — краткая инструкция и кнопка возврата в меню.

Кнопки нативные, inline и редактируют текущее сообщение, а не засоряют чат новыми сообщениями. После завершения скана в сводке появляются кнопки `🔁 Повторить`, `📝 Новый список`, `📊 Статус` и `🏠 Меню`.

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

После получения списка бот сразу запускает сканирование. Пустые строки, комментарии с `#` и дубликаты игнорируются. Некорректные строки пропускаются с указанием номера строки; валидные ссылки при этом сканируются.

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

- `TELEGRAM_BOT_TOKEN` — токен бота от [@BotFather](https://t.me/BotFather). В коде также поддерживается старый алиас `TELEGRAM_TOKEN`.

Необязательные:

- `GITHUB_TOKEN` — GitHub classic PAT с минимальными правами чтения: `public_repo` для публичных репозиториев или `repo` для приватных. Без него можно сканировать публичные репозитории, но лимиты GitHub API будут ниже, а приватные репозитории будут недоступны.
- `SCAN_TIMEOUT_SECONDS` — таймаут одного репозитория, по умолчанию `1800`;
- `TRUFFLEHOG_BIN` — путь или имя бинарника TruffleHog, по умолчанию `trufflehog`;
- `RESULTS_DIR` — каталог JSON-результатов, по умолчанию `results` относительно каталога проекта;
- `STATE_DIR` — каталог состояния Telegram long polling, по умолчанию `state`.

Бот не загружает `.env`, `config/secrets.env` и другие файлы. Значения читаются непосредственно из окружения процесса через `os.environ`.

## Требования

- Python 3.10+;
- Git 2.20+;
- TruffleHog v3 в `PATH`;
- исходящий HTTPS с VPS к GitHub, Telegram API и сервисам, которые TruffleHog использует для проверки ключей;
- системное время, синхронизированное через NTP.

## Быстрый старт

```bash
git clone <URL_ВАШЕГО_ФОРКА> githawk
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
  "status": "ok",
  "verified_count": 1,
  "error": null,
  "findings": [
    {
      "detector": "AWS",
      "file": "config/prod.env",
      "line": 12,
      "commit": "0123456789abcdef0123456789abcdef01234567",
      "masked_secret": "AKIA1234..."
    }
  ]
}
```

Поля `Raw`, `Redacted`, `RawV2`, `Secret`, `ExtraData` и `StructuredData` не сохраняются. Префикс ключа тоже является чувствительной информацией, поэтому каталоги `results/` и `state/` должны быть доступны только пользователю сервиса (`chmod 700 results state`).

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
  --branch custom-telegram-scanner \
  https://github.com/<USER>/Githawk.git \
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

## Проверка

```bash
python -m unittest discover -s tests -v
```

Тесты используют подменённый запуск TruffleHog и проверяют ручной ввод ссылок, чтение переменных окружения, флаги команды, фильтрацию `Verified`, исключение `Lob`, маскировку и отсутствие сырых ключей в JSON и сообщениях.
