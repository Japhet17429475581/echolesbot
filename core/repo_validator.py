# core/repo_validator.py
import os
import requests

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")

def validate_org(org):
    headers = {}
    if GITHUB_TOKEN:
        headers["Authorization"] = f"token {GITHUB_TOKEN}"
    url = f"https://api.github.com/orgs/{org}"
    resp = requests.get(url, headers=headers)
    if resp.status_code == 200:
        return True, "Organization exists"
    elif resp.status_code == 404:
        return False, "Organization not found"
    else:
        return False, f"GitHub API error: {resp.status_code} {resp.text}"
