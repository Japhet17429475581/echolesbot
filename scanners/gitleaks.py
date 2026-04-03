import subprocess
import tempfile
import os
from utils.helpers import get_tool_path

TOOL_TIMEOUT = 60

def scan(path, files=None):
    tool = get_tool_path("gitleaks")
    report = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
    report.close()
    cmd = [tool, "detect", f"--source={path}", "--report-format=json",
           f"--report-path={report.name}", "--log-level=error"]
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       text=True, timeout=TOOL_TIMEOUT)
        output = open(report.name).read().strip()
        return output if output and output != "[]" else None
    except subprocess.TimeoutExpired:
        return None
    except Exception:
        return None
    finally:
        os.unlink(report.name)
