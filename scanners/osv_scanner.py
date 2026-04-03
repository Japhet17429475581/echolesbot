import subprocess
from utils.helpers import get_tool_path

TOOL_TIMEOUT = 90

def scan(path, files=None):
    """Scans for open source vulnerabilities using osv-scanner."""
    tool = get_tool_path("osv-scanner")
    cmd = [tool, "--recursive", path, "--format", "json"]
    try:
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, timeout=TOOL_TIMEOUT)
        import json
        data = json.loads(result.stdout)
        vulns = data.get("results", [])
        # Flatten: each result has a packages list with groups (vulns)
        findings = []
        for r in vulns:
            for pkg in r.get("packages", []):
                pkg_name = pkg.get("package", {}).get("name", "unknown")
                pkg_version = pkg.get("package", {}).get("version", "?")
                pkg_source = pkg.get("package", {}).get("ecosystem", "")
                # Find which file declared this package
                source_file = r.get("source", {}).get("path", "")
                for group in pkg.get("groups", []):
                    ids = group.get("ids", [])
                    aliases = group.get("aliases", [])
                    # max_severity is a CVSS float string e.g. "7.5" — keep >= 7.0 (HIGH/CRITICAL)
                    try:
                        score = float(group.get("max_severity", 0))
                    except (ValueError, TypeError):
                        score = 0
                    if score < 7.0:
                        continue
                    severity = "CRITICAL" if score >= 9.0 else "HIGH"
                    cve_ids = [a for a in aliases if a.startswith("CVE-")] or ids
                    src = source_file[len(path):].lstrip("/") if source_file.startswith(path) else source_file
                    findings.append({
                        "package": pkg_name,
                        "version": pkg_version,
                        "ids": cve_ids,
                        "severity": severity,
                        "cvss": score,
                        "source_file": src,
                    })
        return json.dumps(findings) if findings else None
    except Exception:
        return None
