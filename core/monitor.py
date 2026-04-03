from core.repo_manager import fetch_files_to_tempdir, fetch_full_repo_to_tempdir, cleanup_tempdir, deduplicate_findings
from core.scanner import scan_repo
from core.reporter import format_message, send_telegram, send_discord
from core.github_watcher import get_new_commits_from_events, get_changed_files
from scanners import ORG_SCANNERS
import json


def _run_org_scanners(org):
    """Run org-level scanners (e.g. gitdorks) that take an org name, not a file path."""
    findings = {}
    for tool_name, scanner_func in ORG_SCANNERS.items():
        try:
            raw = scanner_func(org)
            if not raw:
                continue
            try:
                data = json.loads(raw)
                if isinstance(data, list) and data:
                    findings[tool_name.upper()] = data
            except json.JSONDecodeError:
                pass
        except Exception:
            continue
    return findings


def monitor_org(org):
    """Real-time mode: fetch only changed files via API (no clone), deduplicate findings."""
    print(f"\n[*] Checking for new commits in {org}...")

    # Run org-level scanners (gitdorks) once per poll cycle
    org_findings = _run_org_scanners(org)
    if org_findings:
        org_findings = deduplicate_findings(org, "_org_level_", org_findings)
        if org_findings:
            print(f"[!] Org-level findings (gitdorks) — alerting...")
            message = format_message(org, "_org_level_", "HEAD", org_findings)
            send_telegram(message)
            send_discord(message)

    try:
        new_commits, poll_interval = get_new_commits_from_events(org)
    except Exception as e:
        print(f"[!] Failed to fetch events: {e}")
        return None

    if not new_commits:
        print("[✓] No new commits found.")
        return poll_interval

    print(f"[+] Found {len(new_commits)} new commit(s). Scanning changed files only...")

    scanned_repos = set()

    for commit in new_commits:
        repo_name = commit["repo"]

        if repo_name in scanned_repos:
            continue
        scanned_repos.add(repo_name)

        changed_files = get_changed_files(org, repo_name, commit["sha"])
        if not changed_files:
            print(f"[~] {repo_name}: No changed files, skipping.")
            continue

        print(f"[+] {repo_name}: Fetching {len(changed_files)} changed file(s)...")

        tmpdir = fetch_files_to_tempdir(org, repo_name, changed_files)

        try:
            findings = scan_repo(tmpdir, files=changed_files)
        finally:
            cleanup_tempdir(tmpdir)

        if not findings:
            print(f"[✓] {repo_name}: No findings.")
            continue

        findings = deduplicate_findings(org, repo_name, findings)
        if not findings:
            print(f"[~] {repo_name}: All findings already alerted, skipping.")
            continue

        print(f"[!] {repo_name}: New findings — alerting...")
        message = format_message(org, repo_name, commit["sha"], findings)
        send_telegram(message)
        send_discord(message)

    return poll_interval


def scan_existing_repos(org, repos):
    """Mode 1: shallow clone each repo into temp dir, scan fully, deduplicate, cleanup."""
    print(f"\n[*] Scanning all existing repos in {org} ({len(repos)} repos)...")

    # Run org-level scanners (gitdorks) once for the whole org
    print(f"\n[~] Running org-level scanners (gitdorks)...")
    org_findings = _run_org_scanners(org)
    if org_findings:
        org_findings = deduplicate_findings(org, "_org_level_", org_findings)
        if org_findings:
            print(f"[!] Org-level findings — alerting...")
            message = format_message(org, "_org_level_", "HEAD", org_findings)
            send_telegram(message)
            send_discord(message)
    else:
        print(f"[✓] No org-level findings.")

    for repo_info in repos:
        repo_name = repo_info["name"]
        default_branch = repo_info.get("default_branch", "main")
        print(f"\n[~] Scanning {repo_name}...")

        tmpdir = fetch_full_repo_to_tempdir(org, repo_name, repo_info["clone_url"])

        try:
            findings = scan_repo(tmpdir)
        finally:
            cleanup_tempdir(tmpdir)

        if not findings:
            print(f"[✓] {repo_name}: No findings.")
            continue

        findings = deduplicate_findings(org, repo_name, findings)
        if not findings:
            print(f"[~] {repo_name}: All findings already alerted, skipping.")
            continue

        # Get real latest commit SHA for a valid GitHub link
        import requests, os
        token = os.getenv("GITHUB_TOKEN", "")
        headers = {"Accept": "application/vnd.github+json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            r = requests.get(
                f"https://api.github.com/repos/{org}/{repo_name}/commits/{default_branch}",
                headers=headers, timeout=10
            )
            sha = r.json().get("sha", "HEAD") if r.status_code == 200 else "HEAD"
        except Exception:
            sha = "HEAD"

        print(f"[!] {repo_name}: New findings — alerting...")
        message = format_message(org, repo_name, sha, findings)
        send_telegram(message)
        send_discord(message)

    print("\n[✓] Existing repo scan complete.")
