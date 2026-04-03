import subprocess
from utils.helpers import get_tool_path

TOOL_TIMEOUT = 60

def scan(path, files=None):
    tool = get_tool_path("bandit")
    # Use relative paths from cwd=path so bandit resolves them correctly
    targets = files if files else ["."]
    cmd = [tool, "-r"] + targets + ["-f", "json", "-q", "--severity-level", "medium"]
    try:
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, timeout=TOOL_TIMEOUT, cwd=path)
        import json
        data = json.loads(result.stdout)
        results = [
            r for r in data.get("results", [])
            # Skip test files — they are noise, not real security issues
            if not any(p in r.get("filename", "") for p in ["/test", "/tests", "_test.py", "test_"])
        ]
        for r in results:
            if r.get("filename", "").startswith(path):
                r["filename"] = r["filename"][len(path):].lstrip("/")
        return json.dumps(results) if results else None
    except Exception:
        return None
