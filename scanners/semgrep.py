import subprocess
from utils.helpers import get_tool_path

TOOL_TIMEOUT = 60

def scan(path, files=None):
    tool = get_tool_path("semgrep")
    cmd = [tool, "scan", path, "--json", "--quiet"]
    try:
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, timeout=TOOL_TIMEOUT)
        import json
        data = json.loads(result.stdout)
        # Only HIGH confidence — low/medium semgrep findings are mostly noise
        results = [
            r for r in data.get("results", [])
            if r.get("extra", {}).get("metadata", {}).get("confidence", "").upper() in ("HIGH", "")
            and r.get("extra", {}).get("severity", "").upper() in ("ERROR", "WARNING", "HIGH", "")
        ]
        return json.dumps(results) if results else None
    except Exception:
        return None
