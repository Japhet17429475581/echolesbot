import subprocess
import os
import shutil

TOOL_TIMEOUT = 300  # 5 min — gitdorks_go makes one API call per dork

# High-value dorks only — things that actually pay in bug bounty
HIGH_VALUE_DORKS = [
    "AWS_ACCESS_KEY_ID=",
    "AWS_SECRET_ACCESS_KEY=",
    "GITHUB_TOKEN=",
    "api_key=",
    "secret_key=",
    "private_key=",
    "password=",
    "-----BEGIN RSA PRIVATE KEY-----",
    "-----BEGIN OPENSSH PRIVATE KEY-----",
    "client_secret=",
]


def scan(path, files=None):
    """
    GitDorks: search GitHub API for exposed secrets in the org's repos.
    path here is the org name, not a filesystem path.
    """
    tool = shutil.which("gitdorks_go") or "/root/go/bin/gitdorks_go"
    if not os.path.exists(tool):
        raise RuntimeError("gitdorks_go not found")

    token = os.getenv("GITHUB_TOKEN", "")
    if not token:
        return None

    # Write temp dorks file with high-value patterns only
    import tempfile, json
    tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False)
    tmp.write("\n".join(HIGH_VALUE_DORKS))
    tmp.close()

    # path is the org name when called from gitdorks mode
    org = os.path.basename(path.rstrip("/"))

    try:
        result = subprocess.run(
            [tool, "-target", org, "-gd", tmp.name, "-ew", "2", "-nws", "5", "-token", token],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, timeout=TOOL_TIMEOUT
        )
        findings = []
        for line in result.stdout.splitlines():
            line = line.strip()
            # Lines look like: "dell password=  |  (21312)  |  https://github.com/search?..."
            if "github.com/search" in line and "|" in line:
                parts = [p.strip() for p in line.split("|")]
                if len(parts) >= 3:
                    query = parts[0]
                    count = parts[1].strip("() ")
                    url = parts[2]
                    try:
                        hits = int(count.replace(",", "").replace("(", "").replace(")", ""))
                    except ValueError:
                        hits = 0
                    if hits > 0:
                        findings.append({
                            "query": query,
                            "count": count,
                            "url": url,
                            "type": "github_dork"
                        })
        return json.dumps(findings) if findings else None
    except Exception:
        return None
    finally:
        os.unlink(tmp.name)
