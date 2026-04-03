import os
import requests
import tempfile
import hashlib
import json


def _get_headers():
    token = os.getenv("GITHUB_TOKEN", "")
    h = {"Accept": "application/vnd.github+json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h

API_BASE = "https://api.github.com"
DEDUP_CACHE = "cache/seen_findings.json"


# ----------- DEDUPLICATION ----------- #

def _load_seen():
    if os.path.exists(DEDUP_CACHE):
        with open(DEDUP_CACHE) as f:
            return set(json.load(f))
    return set()


def _save_seen(seen: set):
    os.makedirs(os.path.dirname(DEDUP_CACHE), exist_ok=True)
    with open(DEDUP_CACHE, "w") as f:
        json.dump(list(seen), f)


def _finding_hash(org, repo, tool, item) -> str:
    raw = f"{org}:{repo}:{tool}:{json.dumps(item, sort_keys=True)}"
    return hashlib.sha256(raw.encode()).hexdigest()


def deduplicate_findings(org, repo, findings: dict) -> dict:
    """Remove findings we've already alerted on. Returns only new ones."""
    seen = _load_seen()
    new_findings = {}

    for tool, items in findings.items():
        new_items = []
        for item in items:
            h = _finding_hash(org, repo, tool, item)
            if h not in seen:
                new_items.append(item)
                seen.add(h)
        if new_items:
            new_findings[tool] = new_items

    _save_seen(seen)
    return new_findings


# ----------- FETCH FILES WITHOUT CLONING ----------- #

def fetch_files_to_tempdir(org, repo_name, file_paths: list) -> str:
    """
    Download specific files from GitHub API into a temp directory.
    No git clone needed — fetches only what's needed.
    Returns the temp dir path.
    """
    tmpdir = tempfile.mkdtemp(prefix=f"ghscan_{repo_name}_")

    for file_path in file_paths:
        url = f"{API_BASE}/repos/{org}/{repo_name}/contents/{file_path}"
        try:
            resp = requests.get(url, headers=_get_headers(), timeout=15)
            if resp.status_code != 200:
                continue

            data = resp.json()
            content = data.get("content", "")
            if not content:
                continue

            import base64
            decoded = base64.b64decode(content)

            # Recreate directory structure in tmpdir
            dest = os.path.join(tmpdir, file_path)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as f:
                f.write(decoded)

        except Exception:
            continue

    return tmpdir


def fetch_full_repo_to_tempdir(org, repo_name, clone_url: str) -> str:
    """
    For mode 1 (full scan): shallow clone into a temp dir.
    Shallow clone (depth=1) fetches only latest snapshot, not full history.
    Much faster and uses less disk.
    """
    import git
    tmpdir = tempfile.mkdtemp(prefix=f"ghscan_{repo_name}_")
    try:
        git.Repo.clone_from(clone_url, tmpdir, depth=1)
    except Exception as e:
        print(f"[!] Shallow clone failed for {repo_name}: {e}")
    return tmpdir


def cleanup_tempdir(path: str):
    """Remove temp dir after scan."""
    import shutil
    try:
        shutil.rmtree(path, ignore_errors=True)
    except Exception:
        pass
