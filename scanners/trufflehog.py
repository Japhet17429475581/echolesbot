"""Legacy filesystem TruffleHog scanner used by the upstream multi-scanner flow."""

import json
import subprocess

from utils.helpers import get_tool_path
from utils.secrets import mask_secret


TOOL_TIMEOUT = 900


def scan(path, files=None):
    tool = get_tool_path("trufflehog")
    cmd = [
        tool,
        "filesystem",
        path,
        "--results=verified",
        "--exclude-detectors=Lob",
        "--json",
    ]
    try:
        result = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=TOOL_TIMEOUT,
            check=False,
        )
        if result.returncode != 0:
            return None
        findings = []
        for line in result.stdout.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(item, dict) or item.get("Verified") is not True:
                continue

            raw = item.pop("Raw", None)
            if raw is None:
                raw = item.pop("RawV2", None)
            if raw is None:
                raw = item.pop("Secret", None)
            for secret_field in ("Redacted", "ExtraData", "StructuredData"):
                item.pop(secret_field, None)
            item["_label"] = "VERIFIED"
            item["_masked_secret"] = mask_secret(raw)

            fs = item.get("SourceMetadata", {}).get("Data", {}).get("Filesystem", {})
            if isinstance(fs, dict) and fs.get("file", "").startswith(path):
                fs["file"] = fs["file"][len(path):].lstrip("/")

            findings.append(item)
        return json.dumps(findings, ensure_ascii=False) if findings else None
    except subprocess.TimeoutExpired:
        return None
    except Exception:
        return None
