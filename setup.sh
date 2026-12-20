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

if ! command -v git >/dev/null 2>&1; then
    echo "git is required by TruffleHog" >&2
    exit 1
fi

missing=0
for name in TELEGRAM_BOT_TOKEN TELEGRAM_CHAT_ID GITHUB_TOKEN; do
    if [ -z "${!name:-}" ]; then
        echo "Environment variable is not set: $name" >&2
        missing=1
    fi
done

if [ "$missing" -ne 0 ]; then
    echo "Export the required host environment variables and run setup again." >&2
    exit 1
fi

python3 -m pip install -r requirements.txt

echo "Setup complete. Start with: python3 bot.py"
