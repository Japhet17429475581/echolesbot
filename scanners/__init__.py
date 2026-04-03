from .trufflehog import scan as trufflehog_scan
from .gitleaks import scan as gitleaks_scan
from .detect_secrets import scan as detect_secrets_scan
from .bandit import scan as bandit_scan
from .semgrep import scan as semgrep_scan
from .checkov import scan as checkov_scan
from .grype import scan as grype_scan
from .osv_scanner import scan as osv_scan
from .zizmor import scan as zizmor_scan
from .gitdorks import scan as gitdorks_scan

SCANNERS = {
    "trufflehog": trufflehog_scan,
    "gitleaks": gitleaks_scan,
    "detect_secrets": detect_secrets_scan,
    "bandit": bandit_scan,
    "semgrep": semgrep_scan,
    "checkov": checkov_scan,
    "grype": grype_scan,
    "osv-scanner": osv_scan,
    "zizmor": zizmor_scan,
}

# Org-level scanners: take org name instead of a file path
ORG_SCANNERS = {
    "gitdorks": gitdorks_scan,
}
