import os
import requests
from datetime import datetime
from urllib.parse import quote
from collections import defaultdict
from dotenv import load_dotenv
from discord_webhook import DiscordWebhook
from core.risk_engine import classify
from utils.secrets import mask_secret

load_dotenv("config/secrets.env")

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
DISCORD_WEBHOOK = os.getenv("DISCORD_WEBHOOK")

MAX_DISCORD_LEN = 1900
MAX_TELEGRAM_LEN = 4000

TOOL_DESCRIPTIONS = {
    "TRUFFLEHOG":     "🔑 Secret Leaks (API keys, passwords found in code)",
    "GITLEAKS":       "🔑 Secret Leaks (credentials exposed in git history)",
    "DETECT_SECRETS": "🔑 Secret Leaks (hardcoded sensitive values)",
    "BANDIT":         "🐍 Python Code Issues (insecure coding patterns)",
    "SEMGREP":        "🔍 Code Vulnerabilities (security anti-patterns)",
    "CHECKOV":        "☁️  Cloud Misconfigurations (insecure infra settings)",
    "GRYPE":          "📦 Vulnerable Dependencies (known CVEs in packages)",
    "OSV-SCANNER":    "📦 Open Source Vulnerabilities (outdated/risky libraries)",
    "ZIZMOR":         "⚡ GitHub Actions Security (injection, secret exposure, unsafe triggers)",
    "GITDORKS":       "🔎 GitHub Dorks (secrets exposed via GitHub search)",
}

SEVERITY_EMOJI = {
    "HIGH":   "🔴 HIGH — Immediate action required",
    "MEDIUM": "🟡 MEDIUM — Should be reviewed soon",
    "LOW":    "🟢 LOW — Minor issue, low risk",
}


def _truncate(msg: str, limit: int) -> str:
    if len(msg) <= limit:
        return msg
    return msg[:limit] + "\n\n[... output truncated]"


def _gh_link(org, repo, commit, file_path, line=""):
    """Build a direct GitHub link to file+line."""
    if not (org and repo and commit and file_path):
        return ""
    encoded = quote(file_path.lstrip("/"), safe="/")
    url = f"https://github.com/{org}/{repo}/blob/{commit}/{encoded}"
    if line and str(line) not in ("0", ""):
        url += f"#L{line}"
    return url


def _extract_finding_info(tool: str, item) -> str:
    if not isinstance(item, dict):
        return str(item).strip()[:120]
    tool = tool.upper()

    if tool == "BANDIT":
        rule = item.get("issue_text", item.get("test_name", "issue"))
        severity = item.get("issue_severity", "")
        return f"[{severity}] {rule}"

    if tool == "CHECKOV":
        return item.get("check_name", item.get("check_id", "issue"))

    if tool == "GRYPE":
        vuln = item.get("vulnerability", {})
        pkg = item.get("artifact", {})
        return f"[{vuln.get('severity','')}] {vuln.get('id','?')} in {pkg.get('name','?')}@{pkg.get('version','?')}"

    if tool == "OSV-SCANNER":
        ids = ", ".join(item.get("ids", ["?"]))
        sev = item.get("severity", "")
        score = item.get("cvss", "")
        sev_tag = f"[{sev} CVSS:{score}] " if sev else ""
        return f"{sev_tag}{ids} in {item.get('package','?')}@{item.get('version','?')}"

    if tool in ("TRUFFLEHOG", "GITLEAKS"):
        rule = item.get("DetectorName", item.get("RuleID", "secret"))
        masked = item.get("_masked_secret")
        credential = masked if masked is not None else mask_secret(item.get("Raw", item.get("Secret", "")))
        label = item.get("_label", "UNVERIFIED")
        label_icon = "✅ VERIFIED" if label == "VERIFIED" else "❓ UNVERIFIED"
        cred_line = f"\n    🔓 `{credential}`" if credential else ""
        return f"🔑 [{label_icon}] {rule}{cred_line}"

    if tool == "ZIZMOR":
        rule = item.get("rule", "issue")
        desc = item.get("description", "")
        sev = item.get("severity", "")
        return f"[{sev}] {rule}: {desc}"

    if tool == "GITDORKS":
        query = item.get("query", "?")
        count = item.get("count", "?")
        url = item.get("url", "")
        return f"🔎 `{query}` — {count} result(s)\n    🔗 {url}"

    if tool == "DETECT_SECRETS":
        raw_value = item.get("raw", "")
        raw_line = f"\n    🔓 `{mask_secret(raw_value)}`" if raw_value else ""
        return f"🔑 {item.get('type', 'secret')} (line {item.get('line', '?')}){raw_line}"

    if tool == "SEMGREP":
        msg = item.get("extra", {}).get("message", "")
        return f"{item.get('check_id','issue')}{': ' + msg[:80] if msg else ''}"

    return f"{item.get('rule') or item.get('type') or item.get('check_id') or 'issue'}"


def _group_findings(tool: str, items: list) -> list:
    """Group same-type findings (bandit/semgrep) into one entry with all locations."""
    t = tool.upper()
    if t not in ("BANDIT", "SEMGREP"):
        return items

    groups = defaultdict(list)
    for item in items:
        key = item.get("issue_text") or item.get("check_id") or item.get("test_name", "issue")
        if t == "BANDIT":
            groups[key].append({"file": item.get("filename", "?"), "line": item.get("line_number", "?"), "_orig": item})
        else:
            groups[key].append({"file": item.get("path", "?"), "line": item.get("start", {}).get("line", "?"), "_orig": item})

    grouped = []
    for key, locs in groups.items():
        entry = locs[0]["_orig"].copy()
        entry["_grouped_count"] = len(locs)
        entry["_grouped_locations"] = [{"file": l["file"], "line": l["line"]} for l in locs]
        grouped.append(entry)
    return grouped


def _format_findings(findings: dict, org: str = "", repo: str = "", commit: str = "") -> str:
    blocks = []

    for tool, items in findings.items():
        if not items:
            continue
        t = tool.upper()
        label = TOOL_DESCRIPTIONS.get(t, f"🛠 {tool}")
        grouped = _group_findings(tool, items)
        total_locs = sum(g.get("_grouped_count", 1) for g in grouped)
        blocks.append(f"\n{label}")
        blocks.append(f"  {len(grouped)} unique issue(s) across {total_locs} location(s):")

        for item in grouped[:10]:
            info = _extract_finding_info(tool, item)
            locs = item.get("_grouped_locations", [])
            count = item.get("_grouped_count", 1)

            if locs:
                # Grouped: show each location as a clickable link
                info += f" — {count} location(s):"
                for loc in locs[:5]:
                    link = _gh_link(org, repo, commit, loc["file"], loc["line"])
                    info += f"\n      🔗 {link}" if link else f"\n      📁 {loc['file']} (line {loc['line']})"
                if count > 5:
                    info += f"\n      ... and {count - 5} more"
            else:
                # Single finding — one link
                if t in ("TRUFFLEHOG", "GITLEAKS", "DETECT_SECRETS"):
                    fs = item.get("SourceMetadata", {}).get("Data", {}).get("Filesystem", {})
                    fp = fs.get("file") or item.get("File") or item.get("file", "")
                    ln = fs.get("line") or item.get("StartLine") or item.get("line", "")
                elif t == "CHECKOV":
                    fp = item.get("file_path", "")
                    line_range = item.get("file_line_range") or []
                    ln = line_range[0] if line_range else ""
                elif t == "BANDIT":
                    fp, ln = item.get("filename", ""), item.get("line_number", "")
                elif t == "SEMGREP":
                    fp, ln = item.get("path", ""), item.get("start", {}).get("line", "")
                elif t == "ZIZMOR":
                    fp, ln = item.get("file", ""), item.get("line", "")
                elif t == "OSV-SCANNER":
                    fp, ln = item.get("source_file", ""), ""
                else:
                    fp, ln = "", ""
                link = _gh_link(org, repo, commit, fp, ln)
                if link:
                    info += f"\n    🔗 {link}"

            blocks.append(f"  • {info}")

        if len(grouped) > 10:
            blocks.append(f"  • ... and {len(grouped) - 10} more issue types")

    return "\n".join(blocks)


def format_message(org, repo, commit, findings):
    timestamp = datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")
    severity = classify(findings)
    severity_label = SEVERITY_EMOJI.get(severity, severity)
    findings_text = _format_findings(findings, org, repo, commit)
    total_issues = sum(len(v) for v in findings.values())
    tools_triggered = ", ".join(findings.keys())

    message = f"""
━━━━━━━━━━━━━━━━━━━━━━━━
🚨 SECURITY ALERT — GitHawk
━━━━━━━━━━━━━━━━━━━━━━━━

📌 What happened?
A new code commit was scanned and security issues were found.

🏢 Organization : {org}
📦 Repository   : {repo}
🕒 Detected at  : {timestamp}
⚠️  Risk Level   : {severity_label}
🔢 Total Issues : {total_issues}
🛠 Tools Flagged: {tools_triggered}

🔗 View Commit:
https://github.com/{org}/{repo}/commit/{commit}

━━━━━━━━━━━━━━━━━━━━━━━━
📋 WHAT WAS FOUND:
━━━━━━━━━━━━━━━━━━━━━━━━
{findings_text}

━━━━━━━━━━━━━━━━━━━━━━━━
💡 What should you do?
{"🔴 Contact your security team immediately." if severity == "HIGH" else "🟡 Review the findings and fix before next release." if severity == "MEDIUM" else "🟢 Log this and review during your next sprint."}
━━━━━━━━━━━━━━━━━━━━━━━━
""".strip()

    return message


def send_telegram(message: str):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    message = _truncate(message, MAX_TELEGRAM_LEN)
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    for attempt in range(3):
        try:
            resp = requests.post(url, data={"chat_id": TELEGRAM_CHAT_ID, "text": message}, timeout=10)
            if resp.status_code == 200:
                return
        except Exception as e:
            print(f"[!] Telegram send failed (attempt {attempt+1}): {e}")
    print("[!] Telegram alert failed after 3 attempts.")


def send_discord(message: str):
    if not DISCORD_WEBHOOK:
        return
    message = _truncate(message, MAX_DISCORD_LEN)
    for attempt in range(3):
        try:
            webhook = DiscordWebhook(url=DISCORD_WEBHOOK, content=message)
            resp = webhook.execute()
            if resp.status_code in (200, 204):
                return
        except Exception as e:
            print(f"[!] Discord send failed (attempt {attempt+1}): {e}")
    print("[!] Discord alert failed after 3 attempts.")
