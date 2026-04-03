import subprocess
from utils.helpers import get_tool_path

TOOL_TIMEOUT = 90

def scan(path, files=None):
    tool = get_tool_path("grype")
    cmd = [tool, f"dir:{path}", "-o", "json", "--quiet"]
    try:
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, timeout=TOOL_TIMEOUT)
        import json
        data = json.loads(result.stdout)
        # Only CRITICAL and HIGH — medium/low CVEs are not actionable for bug bounty
        matches = [
            m for m in data.get("matches", [])
            if m.get("vulnerability", {}).get("severity", "").upper() in ("CRITICAL", "HIGH")
        ]
        return json.dumps(matches) if matches else None
    except Exception:
        return None
