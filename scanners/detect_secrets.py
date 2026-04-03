import subprocess
from utils.helpers import get_tool_path

TOOL_TIMEOUT = 60

def scan(path, files=None):
    tool = get_tool_path("detect-secrets")
    # run from repo dir with '.' — passing path as arg skips git-tracked files
    cmd = [tool, "scan", "--all-files",
           "--disable-filter", "detect_secrets.filters.common.is_ignored_due_to_verification_policies",
           "."]
    try:
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, timeout=TOOL_TIMEOUT, cwd=path)
        import json
        data = json.loads(result.stdout)
        findings = []
        for fname, secrets in data.get("results", {}).items():
            for s in secrets:
                findings.append({
                    "file": fname,
                    "type": s.get("type", "secret"),
                    "line": s.get("line_number", "?"),
                    "raw": s.get("secret_value") or s.get("hashed_secret", ""),
                })
        return json.dumps(findings) if findings else None
    except Exception:
        return None
