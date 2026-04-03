# GitHawk

A real-time security monitoring tool for GitHub organizations. It watches for new commits, scans changed files using 10 security tools, and sends alerts to Discord and Telegram when secrets, vulnerabilities, or misconfigurations are found.

---

## What It Does

- **Default**: Polls for new commits every 60s (GitHub API minimum), downloads only changed files, scans them, and alerts instantly
- **`--scan` flag**: Shallow-clones repos in an org and runs all scanners as a one-time full scan

Alerts include the exact file, line number, CVE ID, and a direct GitHub link to the finding.

---

## Scanners Included

| Scanner | What It Finds |
|---|---|
| TruffleHog | Secrets & API keys in code |
| Gitleaks | Credentials in git history |
| detect-secrets | Hardcoded sensitive values |
| Bandit | Python insecure coding patterns |
| Semgrep | Security anti-patterns |
| Checkov | Cloud misconfigurations (Terraform, K8s) |
| Grype | Known CVEs in dependencies |
| osv-scanner | Vulnerable open source packages |
| Zizmor | GitHub Actions security issues |
| GitDorks | Secrets exposed via GitHub search API |

---

## Requirements

### Python
- Python 3.10+

### External Tools (must be installed and in PATH)

```bash
# TruffleHog
curl -sSfL https://raw.githubusercontent.com/trufflesecurity/trufflehog/main/scripts/install.sh | sh -s -- -b /usr/local/bin

# Gitleaks
wget https://github.com/gitleaks/gitleaks/releases/latest/download/gitleaks_linux_x64.tar.gz
tar -xzf gitleaks_linux_x64.tar.gz && mv gitleaks /usr/local/bin/

# detect-secrets
pip install detect-secrets

# Bandit
pip install bandit

# Semgrep
pip install semgrep

# Checkov
pip install checkov

# Grype
curl -sSfL https://raw.githubusercontent.com/anchore/grype/main/install.sh | sh -s -- -b /usr/local/bin

# osv-scanner
wget https://github.com/google/osv-scanner/releases/latest/download/osv-scanner_linux_amd64 -O /usr/local/bin/osv-scanner && chmod +x /usr/local/bin/osv-scanner

# Zizmor
cargo install zizmor   # requires Rust

# gitdorks_go
go install github.com/damit5/gitdorks_go@latest
```

---

## Setup

**1. Clone the repo**
```bash
git clone https://github.com/Priyansh-01/Githawk.git
cd githawk
```

**2. Install Python dependencies**
```bash
pip install -r requirements.txt
```

**3. Configure secrets**
```bash
cp config/secrets.env.example config/secrets.env
```

Edit `config/secrets.env` and fill in your tokens:

```env
export GITHUB_TOKEN=ghp_your_token_here
export TELEGRAM_TOKEN=your_bot_token          # optional
export TELEGRAM_CHAT_ID=your_chat_id          # optional
export DISCORD_WEBHOOK=https://discord.com/api/webhooks/...
```

> **GITHUB_TOKEN** — needs `read:org` and `repo` scopes. Create at https://github.com/settings/tokens
>
> **DISCORD_WEBHOOK** — create in Discord: Server Settings → Integrations → Webhooks
>
> **TELEGRAM_TOKEN** — create a bot via @BotFather, then get your chat ID via @userinfobot

---

## How to Run

```bash
python3 main.py
```

You will be prompted for the org name:

```
🦅 GitHawk — GitHub Organization Security Monitor
Enter GitHub organization name: OWASP
```

- Default mode → real-time watch, polls every 60s for new commits
- With `--scan` flag → one-time full scan of all repos

```bash
python3 main.py --scan
```

> **Note**: This tool works with GitHub **Organizations** only (e.g. `OWASP`, `Netflix`, `google`).
> Personal user accounts are not supported.

---

## Example Run

```bash
$ python3 main.py

🦅 GitHawk — GitHub Organization Security Monitor
Enter GitHub organization name: OWASP

✅ Watching OWASP in real-time (GitHub enforces minimum 60s poll interval)

[*] Checking for new commits in OWASP...
[+] Found 3 new commit(s). Scanning changed files only...
[+] wrongsecrets-ctf-party: Fetching 2 changed file(s)...
[!] wrongsecrets-ctf-party: New findings — alerting...
[~] Next check in 60s...
```

**Discord / Telegram alert received:**

```
━━━━━━━━━━━━━━━━━━━━━━━━
🚨 SECURITY ALERT — GitHawk
━━━━━━━━━━━━━━━━━━━━━━━━

📌 What happened?
A new code commit was scanned and security issues were found.

🏢 Organization : OWASP
📦 Repository   : wrongsecrets-ctf-party
🕒 Detected at  : 2026-04-01 07:00 UTC
⚠️  Risk Level   : 🟡 MEDIUM — Should be reviewed soon
🔢 Total Issues : 7
🛠 Tools Flagged: OSV-SCANNER

🔗 View Commit:
https://github.com/OWASP/wrongsecrets-ctf-party/commit/110f0781

━━━━━━━━━━━━━━━━━━━━━━━━
📋 WHAT WAS FOUND:
━━━━━━━━━━━━━━━━━━━━━━━━

📦 Open Source Vulnerabilities (outdated/risky libraries)
  7 unique issue(s) across 7 location(s):
  • [HIGH CVSS:7.5] CVE-2025-64756 in glob@10.4.5
    🔗 https://github.com/OWASP/wrongsecrets-ctf-party/blob/110f0781/package-lock.json
  • [HIGH CVSS:8.1] GHSA-5c6j-r48x-rmvq in serialize-javascript@4.0.0
    ...

💡 What should you do?
🟡 Review the findings and fix before next release.
━━━━━━━━━━━━━━━━━━━━━━━━
```

---

## Project Structure

```
githawk/
├── main.py                  # Entry point
├── requirements.txt
├── config/
│   ├── secrets.env          # Your tokens (gitignored)
│   └── secrets.env.example  # Template
├── core/
│   ├── cli.py               # User prompts
│   ├── repo_validator.py    # Validates org exists
│   ├── github_repos.py      # Fetches org repo list
│   ├── github_watcher.py    # Polls org events for new commits
│   ├── repo_manager.py      # Downloads files / clones repos
│   ├── scanner.py           # Runs all scanners
│   ├── monitor.py           # Orchestrates scan + alert flow
│   ├── reporter.py          # Formats and sends alerts
│   └── risk_engine.py       # Classifies HIGH/MEDIUM/LOW
├── scanners/
│   ├── __init__.py          # Scanner registry
│   ├── trufflehog.py
│   ├── gitleaks.py
│   ├── detect_secrets.py
│   ├── bandit.py
│   ├── semgrep.py
│   ├── checkov.py
│   ├── grype.py
│   ├── osv_scanner.py
│   ├── zizmor.py
│   └── gitdorks.py
├── utils/
│   └── helpers.py           # Tool path resolution
└── cache/
    ├── events.json          # Last seen event ID (dedup)
    └── seen_findings.json   # Already-alerted findings (dedup)
```

---

## How Deduplication Works

Every finding is hashed (`sha256(org + repo + tool + finding_data)`). Once alerted, it's stored in `cache/seen_findings.json`. The same finding will never alert twice — even across restarts.

To reset and re-alert everything:
```bash
rm cache/seen_findings.json cache/events.json
```

---

## Alert Channels

| Channel | Required Config |
|---|---|
| Discord | `DISCORD_WEBHOOK` in secrets.env |
| Telegram | `TELEGRAM_TOKEN` + `TELEGRAM_CHAT_ID` in secrets.env |

Both are optional — if not set, alerts are skipped silently. You can use one or both.

---

## Limitations

- Works with **GitHub Organizations** only (not personal accounts)
- `--scan` mode scans up to **50 repositories** per run *(limit will increase in future updates)*
- GitDorks scanner uses GitHub Search API — rate limited to ~10 searches/minute
- Real-time mode only sees events from the last ~300 events (GitHub API limit)
- Requires all external tools installed and in PATH — missing tools are silently skipped
