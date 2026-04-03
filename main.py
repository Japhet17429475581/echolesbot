from core.cli import get_target_org
from core.repo_validator import validate_org
from core.github_repos import get_org_repos
from core.monitor import monitor_org, scan_existing_repos
from dotenv import load_dotenv
import os
import sys
import time

load_dotenv("config/secrets.env")


def main():
    github_token = os.getenv("GITHUB_TOKEN")
    if not github_token:
        print("❌ GITHUB_TOKEN not set in config/secrets.env")
        return

    manual_scan = "--scan" in sys.argv

    org = get_target_org()

    valid, info = validate_org(org)
    if not valid:
        print(f"❌ {info}")
        return

    if manual_scan:
        print(f"\n[*] Manual scan mode — fetching active repos for {org}...")
        repos = get_org_repos(org)
        if not repos:
            print("❌ No repositories found")
            return
        scan_existing_repos(org, repos)
    else:
        print(f"\n✅ Watching {org} in real-time (GitHub enforces minimum 60s poll interval)")
        print("   Tip: run with --scan for a one-time full scan\n")
        while True:
            poll_interval = monitor_org(org) or 60
            print(f"[~] Next check in {poll_interval}s...")
            time.sleep(poll_interval)


if __name__ == "__main__":
    main()
