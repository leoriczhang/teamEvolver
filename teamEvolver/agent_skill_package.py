"""Locate the portable te-connect bundle for console downloads."""

from pathlib import Path


def find_skill_package() -> Path | None:
    package = Path(__file__).resolve().parent
    root = package.parent
    # Keep the deployment override so an operator can update only the client.
    for candidate in (root / "te-connect.zip", root / "dist/te-connect.zip", package / "te-connect.zip"):
        if candidate.is_file():
            return candidate
    return None
