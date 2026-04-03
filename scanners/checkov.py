import subprocess
from utils.helpers import get_tool_path

TOOL_TIMEOUT = 60

def scan(path, files=None):
    tool = get_tool_path("checkov")
    cmd = [tool, "-d", path, "-o", "json", "--quiet"]
    try:
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, timeout=TOOL_TIMEOUT)
        import json
        data = json.loads(result.stdout)
        if isinstance(data, list):
            data = data[0]
        failed = data.get("results", {}).get("failed_checks", [])
        # Normalize file paths — checkov gives leading slash or full abs path
        for r in failed:
            for key in ("file_path", "file_abs_path", "repo_file_path"):
                val = r.get(key, "")
                if val.startswith(path):
                    r[key] = val[len(path):].lstrip("/")
                elif val.startswith("/"):
                    r[key] = val.lstrip("/")
        return json.dumps(failed) if failed else None
    except Exception:
        return None
