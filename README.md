# GitHawk Verified Scanner — Telegram-форк

Лёгкий Telegram-бот на Python 3.10+, который читает список GitHub-репозиториев из `repos.txt`, проверяет их через TruffleHog и присылает только подтверждённые (`verified`) находки. Бот работает через long polling и не требует публичного HTTPS-домена.

## Что изменено относительно GitHawk

- Список репозиториев формируется из `repos.txt` (`bot.py`, `core/repo_list.py`) вместо перечисления репозиториев GitHub-организации.
- Искусственного лимита на число репозиториев нет. Лимит `max_repos` в legacy-модуле `core/github_repos.py` отключён по умолчанию.
- TruffleHog запускается отдельно для каждого URL командой:

  ```bash
  trufflehog github --repo <URL> --results=verified --exclude-detectors=Lob --json
  ```

- `GITHUB_TOKEN` передаётся TruffleHog через переменную окружения, а не через аргументы командной строки. Telegram-токены в окружение дочернего процесса не передаются.
- Результаты сохраняются по одному JSON-файлу на репозиторий в `results/`. Сырой ключ удаляется сразу после вычисления маски и не попадает в JSON, логи или Telegram.
- Telegram-алерты содержат только тип детектора, файл со строкой, коммит и маску ключа: первые 8 символов для ключей длиннее 8 символов, иначе `[redacted]`.
- Legacy-модули `scanners/trufflehog.py` и `core/reporter.py` также обновлены: только verified-результаты, нужные флаги и маскировка секретов.

## Команды бота

- `/scan` — прочитать локальный `repos.txt` и запустить скан;
- `/status` — показать текущий прогресс;
- `/help` — справка;
- отправить документ с именем `repos.txt` — бот проверит ссылки, атомарно сохранит файл и сразу запустит скан.

Формат `repos.txt`: один HTTPS-URL вида `https://github.com/OWNER/REPOSITORY` на строку. Пустые строки, комментарии с `#` и дубликаты игнорируются. Ссылки с веткой, query-параметрами, логином/паролем или другим доменом отклоняются.

## Требования

- Python 3.10+;
- Git 2.20+;
- TruffleHog v3 в `PATH`;
- исходящий HTTPS с VPS к GitHub, Telegram API и сервисам, которые TruffleHog использует для проверки ключей;
- системное время, синхронизированное через NTP (нужно для HTTPS и Telegram).

## Быстрый старт

```bash
git clone <URL_ВАШЕГО_ФОРКА> githawk
cd githawk

python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt

cp .env.example .env
cp repos.txt.example repos.txt
chmod 600 .env repos.txt
```

Заполните `.env`:

```env
TELEGRAM_BOT_TOKEN=123456789:токен_от_BotFather
TELEGRAM_CHAT_ID=123456789
GITHUB_TOKEN=github_classic_pat
SCAN_TIMEOUT_SECONDS=1800
```

- `TELEGRAM_BOT_TOKEN` — токен бота от [@BotFather](https://t.me/BotFather).
- `TELEGRAM_CHAT_ID` — ваш числовой Telegram chat ID. Он одновременно является адресом для алертов и списком разрешённых чатов; сообщения из других чатов игнорируются. Для нескольких ID можно указать их через запятую. Узнать ID можно, например, через [@userinfobot](https://t.me/userinfobot).
- `GITHUB_TOKEN` — GitHub classic PAT. Для публичных репозиториев достаточно минимальных прав чтения (`public_repo`), для приватных нужен доступ на чтение (`repo`). Не выдавайте права записи и административные права. TruffleHog GitHub source использует этот токен через `GITHUB_TOKEN`.
- `SCAN_TIMEOUT_SECONDS` — таймаут одного репозитория, по умолчанию 1800 секунд.

Заполните `repos.txt`:

```text
https://github.com/owner/repository-one
https://github.com/owner/repository-two
```

Проверьте установку TruffleHog и запустите бота:

```bash
trufflehog --version
python bot.py
```

После запуска отправьте боту `/start` или `/scan`. Если хотите управлять списком прямо из Telegram, отправьте документ `repos.txt` — после загрузки скан стартует автоматически.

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

Поля `Raw`, `Redacted`, `Secret`, `ExtraData` и `StructuredData` не сохраняются. Префикс ключа тоже является чувствительной информацией, поэтому каталоги `results/`, `state/`, файлы `.env` и `repos.txt` должны быть доступны только пользователю сервиса (`chmod 700 results state`, `chmod 600 .env repos.txt`).

## Запуск через systemd на VPS

Пример unit-файла: `deploy/githawk-bot.service`. Он рассчитан на каталог `/opt/githawk/app` и пользователя `githawk`.

```bash
sudo apt update
sudo apt install -y git python3 python3-venv python3-pip curl

# Официальный установщик TruffleHog
curl -sSfL https://raw.githubusercontent.com/trufflesecurity/trufflehog/main/scripts/install.sh \
  | sudo sh -s -- -b /usr/local/bin
trufflehog --version

sudo useradd --system --create-home --shell /usr/sbin/nologin githawk
sudo mkdir -p /opt/githawk/app
sudo chown -R githawk:githawk /opt/githawk

sudo -u githawk git clone <URL_ВАШЕГО_ФОРКА> /opt/githawk/app
cd /opt/githawk/app
sudo -u githawk python3 -m venv .venv
sudo -u githawk .venv/bin/pip install -r requirements.txt

sudo -u githawk cp .env.example .env
sudo -u githawk cp repos.txt.example repos.txt
sudo -u githawk chmod 600 .env repos.txt
sudo -u githawk nano .env
sudo -u githawk nano repos.txt

sudo cp deploy/githawk-bot.service /etc/systemd/system/githawk-bot.service
sudo systemctl daemon-reload
sudo systemctl enable --now githawk-bot
sudo systemctl status githawk-bot --no-pager
sudo journalctl -u githawk-bot -f
```

Логи содержат только имена репозиториев, статусы и типы ошибок. Токены и сырые ключи туда не записываются.

## Проверка

```bash
python -m unittest discover -s tests -v
```

Тесты используют подменённый запуск TruffleHog и проверяют флаги команды, фильтрацию `Verified`, исключение `Lob`, маскировку и отсутствие сырых ключей в JSON и сообщениях.
