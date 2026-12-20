import requests
import os
from datetime import datetime, timezone, timedelta

GITHUB_API = "https://api.github.com"


def get_org_repos(org, max_repos=None, active_days=90):
    """
    Fetch org repos sorted by most recently pushed.
    Skips repos with no activity in the last `active_days` days.
    If `max_repos` is set, caps the result; by default there is no repository limit.
    """
    headers = {}
    token = os.getenv("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"token {token}"

    cutoff = datetime.now(timezone.utc) - timedelta(days=active_days)
    repos = []
    page = 1

    while max_repos is None or len(repos) < max_repos:
        r = requests.get(
            f"{GITHUB_API}/orgs/{org}/repos",
            headers=headers,
            params={"per_page": 100, "page": page, "sort": "pushed", "direction": "desc"},
            timeout=10
        )
        if r.status_code != 200:
            raise RuntimeError(f"GitHub API error: {r.status_code}")

        data = r.json()
        if not data:
            break

        for repo in data:
            pushed = repo.get("pushed_at", "")
            if pushed:
                pushed_dt = datetime.fromisoformat(pushed.replace("Z", "+00:00"))
                if pushed_dt < cutoff:
                    # sorted by pushed desc — everything after this is older, stop
                    print(f"[+] {len(repos)} active repos found (last {active_days} days)")
                    return repos

            repos.append({
                "name": repo["name"],
                "clone_url": repo["clone_url"],
                "default_branch": repo["default_branch"],
                "pushed_at": pushed,
            })

            if max_repos is not None and len(repos) >= max_repos:
                break

        page += 1

    print(f"[+] {len(repos)} active repos found")
    return repos
