#!/usr/bin/env bash
set -euo pipefail

if ! command -v python3 >/dev/null 2>&1; then
    echo "Python 3.10+ is required" >&2
    exit 1
fi

if ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)'; then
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

if [ -z "${TELEGRAM_BOT_TOKEN:-}" ] \
    && [ -z "${BOT_TOKEN:-}" ] \
    && [ -z "${TELEGRAM_TOKEN:-}" ] \
    && [ -z "${API_TOKEN:-}" ]; then
    echo "Environment variable is not set: TELEGRAM_BOT_TOKEN" >&2
    exit 1
fi

python3 -m pip install -r requirements.txt

if [ -z "${GITHUB_TOKEN:-}" ]; then
    echo "GITHUB_TOKEN is not set: public repositories will be scanned without authentication."
fi

echo "Setup complete. Start with: python3 bot.py"
