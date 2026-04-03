# utils/helpers.py
import shutil

def get_tool_path(tool_name: str) -> str:
    """
    Returns the absolute path of a CLI tool using PATH resolution.

    This function ONLY checks for existence.
    Execution errors are handled at runtime by scanners.
    """
    path = shutil.which(tool_name)
    if not path:
        raise RuntimeError(f"[ERROR] Tool not found in PATH: {tool_name}")

    return path
