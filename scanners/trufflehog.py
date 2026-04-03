import subprocess
import re
from utils.helpers import get_tool_path

TOOL_TIMEOUT = 60

# Patterns that indicate test/example/fake credentials — skip these
_FAKE_PATTERNS = [
    re.compile(r'192\.168\.\d+\.\d+'),
    re.compile(r'^10\.\d+\.\d+\.\d+'),
    re.compile(r'172\.(1[6-9]|2\d|3[01])\.\d+\.\d+'),
    re.compile(r'localhost|127\.0\.0\.1'),
    re.compile(r'example\.com|test\.com|foo\.com|dummy\.'),
    re.compile(r'password123|pass123|test123|changeme|secret123|fakepass', re.IGNORECASE),
    re.compile(r'https?_user|test_user|dummy_user|fake_user|sample_', re.IGNORECASE),
    re.compile(r'<[^>]+>'),
    re.compile(r'YOUR_|MY_KEY|INSERT_|REPLACE_|ENTER_', re.IGNORECASE),
    re.compile(r'xxxx|1234567890|abcdefgh', re.IGNORECASE),
]

def _is_fake(raw: str) -> bool:
    return any(p.search(raw) for p in _FAKE_PATTERNS) if raw else False


def scan(path, files=None):
    tool = get_tool_path("trufflehog")
    cmd = [tool, "filesystem", path, "--json", "--no-update"]
    try:
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, timeout=TOOL_TIMEOUT)
        import json
        findings = []
        for line in result.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)

                # Skip test/example credentials entirely
                raw = item.get("Raw", "")
                verified = item.get("Verified", False)
                if not verified and _is_fake(raw):
                    continue
                item["_label"] = "VERIFIED" if verified else "❓ UNVERIFIED"

                # Strip tmpdir prefix from file path
                fs = item.get("SourceMetadata", {}).get("Data", {}).get("Filesystem", {})
                if fs.get("file", "").startswith(path):
                    fs["file"] = fs["file"][len(path):].lstrip("/")

                findings.append(item)
            except Exception:
                pass
        return json.dumps(findings) if findings else None
    except subprocess.TimeoutExpired:
        return None
    except Exception:
        return None
