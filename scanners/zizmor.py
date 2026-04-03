import subprocess
import os
from utils.helpers import get_tool_path

TOOL_TIMEOUT = 90

def scan(path, files=None):
    """Zizmor: GitHub Actions security audit — finds injection, secret exposure, unsafe triggers."""
    tool = get_tool_path("zizmor")
    token = os.getenv("GITHUB_TOKEN", "")
    env = {**os.environ, "GH_TOKEN": token} if token else os.environ.copy()
    cmd = [tool, path, "--format", "json", "--no-progress"]
    try:
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, timeout=TOOL_TIMEOUT, env=env)
        import json
        findings = json.loads(result.stdout)
        # Only HIGH/CRITICAL confidence findings
        filtered = [
            f for f in findings
            if f.get("determinations", {}).get("severity", "").lower() in ("high", "critical")
        ]
        # Normalize to standard format
        normalized = []
        for f in filtered:
            for loc in f.get("locations", []):
                sym = loc.get("symbolic", {})
                local = sym.get("key", {}).get("Local", {})
                file_path = local.get("given_path", "")
                prefix = local.get("prefix", "")
                if file_path.startswith(prefix):
                    file_path = file_path[len(prefix):].lstrip("/")
                normalized.append({
                    "rule": f.get("ident", "issue"),
                    "description": f.get("desc", ""),
                    "severity": f.get("determinations", {}).get("severity", ""),
                    "confidence": f.get("determinations", {}).get("confidence", ""),
                    "url": f.get("url", ""),
                    "file": file_path,
                    "line": loc.get("location", {}).get("start_point", {}).get("row", ""),
                })
        return __import__("json").dumps(normalized) if normalized else None
    except Exception:
        return None
