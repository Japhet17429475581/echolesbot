"""Secret masking helpers shared by the repository scanner and alert formatters."""


def mask_secret(raw: object) -> str:
    """Return at most the first 8 characters and never disclose a short secret."""
    if not isinstance(raw, str):
        return "[redacted]"

    value = raw.strip()
    if len(value) <= 8:
        return "[redacted]"

    return f"{value[:8]}..."
