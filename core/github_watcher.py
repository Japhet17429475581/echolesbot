import os
import json
import time
import requests

API_BASE = "https://api.github.com"
CACHE_FILE = "cache/events.json"
REQUEST_TIMEOUT = 20


def _get_headers():
    token = os.getenv("GITHUB_TOKEN")
    h = {"Accept": "application/vnd.github+json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


# ---------------- CACHE ---------------- #

def _load_cache():
    if os.path.exists(CACHE_FILE):
        with open(CACHE_FILE, "r") as f:
            return json.load(f)
    return {}


def _save_cache(data):
    os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
    with open(CACHE_FILE, "w") as f:
        json.dump(data, f, indent=2)


# ---------------- EVENTS ---------------- #

def get_org_push_events(org, limit=30):
    """
    Fetch recent push events for an organization.
    Returns (push_events, poll_interval_seconds) — caller should respect the interval.
    """
    url = f"{API_BASE}/orgs/{org}/events"
    resp = requests.get(url, headers=_get_headers(), timeout=REQUEST_TIMEOUT)

    if resp.status_code == 403:
        raise RuntimeError("GitHub rate limit exceeded (events API)")

    resp.raise_for_status()

    # GitHub tells us the minimum poll interval — respect it
    poll_interval = int(resp.headers.get("X-Poll-Interval", 60))
    events = resp.json()

    return [e for e in events if e["type"] == "PushEvent"][:limit], poll_interval


def get_new_commits_from_events(org):
    """
    Returns (new_commits, poll_interval_seconds).
    poll_interval is what GitHub tells us to wait before next call.
    """
    cache = _load_cache()
    last_event_id = cache.get(org)

    events, poll_interval = get_org_push_events(org)
    new_commits = []

    for event in events:
        if event["id"] == last_event_id:
            break

        repo_name = event["repo"]["name"].split("/")[-1]
        payload = event.get("payload", {})
        sha = payload.get("head")

        if not sha:
            continue

        new_commits.append({
            "repo": repo_name,
            "sha": sha,
            "author": event.get("actor", {}).get("login", "unknown"),
            "message": payload.get("ref", ""),
            "timestamp": event["created_at"]
        })

    if events:
        cache[org] = events[0]["id"]
        _save_cache(cache)

    return new_commits, poll_interval


def get_changed_files(org, repo_name, sha):
    """
    Returns list of file paths changed in a specific commit.
    """
    url = f"{API_BASE}/repos/{org}/{repo_name}/commits/{sha}"
    try:
        resp = requests.get(url, headers=_get_headers(), timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        return [f["filename"] for f in data.get("files", []) if f.get("status") != "removed"]
    except Exception:
        return []
