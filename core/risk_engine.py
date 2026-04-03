HIGH_TOOLS = {"TRUFFLEHOG", "GITLEAKS", "DETECT_SECRETS", "GITDORKS"}
MEDIUM_TOOLS = {"BANDIT", "SEMGREP", "GRYPE", "OSV-SCANNER", "ZIZMOR", "CHECKOV"}


def classify(findings: dict) -> str:
    if not findings:
        return "LOW"

    for tool in findings:
        if tool.upper() in HIGH_TOOLS and findings[tool]:
            return "HIGH"

    for tool in findings:
        if tool.upper() in MEDIUM_TOOLS and findings[tool]:
            return "MEDIUM"

    return "LOW"
