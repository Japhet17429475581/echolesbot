#!/bin/bash
# GitHawk Setup — installs all required tools at exact tested versions
set -e

echo ""
echo "🦅 GitHawk — Setup"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

# Python packages
echo "[*] Installing Python packages..."
pip install -r requirements.txt -q
echo "[✓] Python packages done"

# Gitleaks v8.30.0
if ! command -v gitleaks &>/dev/null; then
    echo "[*] Installing Gitleaks v8.30.0..."
    wget -q https://github.com/gitleaks/gitleaks/releases/download/v8.30.0/gitleaks_8.30.0_linux_x64.tar.gz -O /tmp/gitleaks.tar.gz
    tar -xzf /tmp/gitleaks.tar.gz -C /tmp gitleaks
    mv /tmp/gitleaks /usr/local/bin/gitleaks && chmod +x /usr/local/bin/gitleaks
    rm /tmp/gitleaks.tar.gz
    echo "[✓] Gitleaks installed"
else
    echo "[✓] Gitleaks already installed"
fi

# TruffleHog (latest — filesystem mode output is stable)
if ! command -v trufflehog &>/dev/null; then
    echo "[*] Installing TruffleHog..."
    curl -sSfL https://raw.githubusercontent.com/trufflesecurity/trufflehog/main/scripts/install.sh | sh -s -- -b /usr/local/bin
    echo "[✓] TruffleHog installed"
else
    echo "[✓] TruffleHog already installed"
fi

# detect-secrets v1.5.45
if ! command -v detect-secrets &>/dev/null; then
    echo "[*] Installing detect-secrets v1.5.45..."
    pip install detect-secrets==1.5.45 -q
    echo "[✓] detect-secrets installed"
else
    echo "[✓] detect-secrets already installed"
fi

# Bandit v1.9.2
if ! command -v bandit &>/dev/null; then
    echo "[*] Installing Bandit v1.9.2..."
    pip install bandit==1.9.2 -q
    echo "[✓] Bandit installed"
else
    echo "[✓] Bandit already installed"
fi

# Semgrep v1.146.0
if ! command -v semgrep &>/dev/null; then
    echo "[*] Installing Semgrep v1.146.0..."
    pip install semgrep==1.146.0 -q
    echo "[✓] Semgrep installed"
else
    echo "[✓] Semgrep already installed"
fi

# Checkov v3.2.495
if ! command -v checkov &>/dev/null; then
    echo "[*] Installing Checkov v3.2.495..."
    pip install checkov==3.2.495 -q
    echo "[✓] Checkov installed"
else
    echo "[✓] Checkov already installed"
fi

# Grype v0.110.0
if ! command -v grype &>/dev/null; then
    echo "[*] Installing Grype v0.110.0..."
    curl -sSfL https://raw.githubusercontent.com/anchore/grype/main/install.sh | sh -s -- -b /usr/local/bin v0.110.0
    echo "[✓] Grype installed"
else
    echo "[✓] Grype already installed"
fi

# osv-scanner v2.3.5
if ! command -v osv-scanner &>/dev/null; then
    echo "[*] Installing osv-scanner v2.3.5..."
    wget -q https://github.com/google/osv-scanner/releases/download/v2.3.5/osv-scanner_linux_amd64 -O /usr/local/bin/osv-scanner
    chmod +x /usr/local/bin/osv-scanner
    echo "[✓] osv-scanner installed"
else
    echo "[✓] osv-scanner already installed"
fi

# Zizmor v1.23.1 (requires Rust)
if ! command -v zizmor &>/dev/null; then
    if command -v cargo &>/dev/null; then
        echo "[*] Installing Zizmor v1.23.1..."
        cargo install zizmor --version 1.23.1 --quiet
        echo "[✓] Zizmor installed"
    else
        echo "[!] Zizmor skipped — Rust not installed (optional, install from https://rustup.rs)"
    fi
else
    echo "[✓] Zizmor already installed"
fi

# gitdorks_go (requires Go)
if ! command -v gitdorks_go &>/dev/null && [ ! -f "$HOME/go/bin/gitdorks_go" ]; then
    if command -v go &>/dev/null; then
        echo "[*] Installing gitdorks_go..."
        go install github.com/damit5/gitdorks_go@latest
        echo "[✓] gitdorks_go installed"
    else
        echo "[!] gitdorks_go skipped — Go not installed (optional, install from https://go.dev)"
    fi
else
    echo "[✓] gitdorks_go already installed"
fi

# Config
if [ ! -f config/secrets.env ]; then
    cp config/secrets.env.example config/secrets.env
    echo ""
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    echo "⚙️  Add your tokens to config/secrets.env:"
    echo "   GITHUB_TOKEN    — required (needs read:org + repo scopes)"
    echo "   DISCORD_WEBHOOK — for Discord alerts"
    echo "   TELEGRAM_TOKEN + TELEGRAM_CHAT_ID — for Telegram alerts"
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
fi

echo ""
echo "✅ Setup complete. Run: python3 main.py"
echo ""
