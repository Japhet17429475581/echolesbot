#!/usr/bin/env bash
set -euo pipefail

if ! command -v python3 >/dev/null 2>&1; then
    echo "Python 3.10+ is required" >&2
    exit 1
fi

if ! command -v trufflehog >/dev/null 2>&1; then
    echo "TruffleHog is required: https://github.com/trufflesecurity/trufflehog#installation" >&2
    exit 1
fi

if command -v git >/dev/null 2>&1; then
    echo "git: $(git --version)"
else
    echo "git is required by TruffleHog" >&2
    exit 1
fi

python3 -m pip install -r requirements.txt

if [ ! -f .env ]; then
    cp .env.example .env
    chmod 600 .env
    echo "Created .env; fill in TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID and GITHUB_TOKEN"
fi

if [ ! -f repos.txt ]; then
    cp repos.txt.example repos.txt
    chmod 600 repos.txt
    echo "Created repos.txt"
fi

echo "Setup complete. Start with: python3 bot.py"
