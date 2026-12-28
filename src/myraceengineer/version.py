"""Version nach SemVer aus dem letzten Git-Tag.

Genau auf dem Tag 0.1.0 heißt sie "0.1.0", drei Commits danach "0.1.1-dev.3+a7e002b", mit nicht
committeten Änderungen endet sie auf "dirty". Im Projektordner wird Git gefragt; ein installiertes
Paket hat die Version beim Bauen bekommen (setuptools-scm, dort in der Schreibweise von Python).
"""

from __future__ import annotations

import re
import subprocess
from importlib import metadata
from pathlib import Path

UNKNOWN = "0.0.0-unknown"
_TAG = ("[0-9]*.[0-9]*.[0-9]*", "v[0-9]*.[0-9]*.[0-9]*")


def _semver(major: str, minor: str, patch: str, commits: int, commit: str, dirty: bool) -> str:
    """Zwischen zwei Tags zählt schon die nächste Version, als Vorabversion."""
    if not commits and not dirty:
        return f"{major}.{minor}.{patch}"
    return f"{major}.{minor}.{int(patch) + 1}-dev.{commits}+{commit}{'.dirty' if dirty else ''}"


def from_describe(text: str) -> str | None:
    """Ausgabe von git describe --long --dirty, z. B. "0.1.0-3-ga7e002b-dirty"."""
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)-(\d+)-g([0-9a-f]+)(-dirty)?", text.strip())
    return _semver(m[1], m[2], m[3], int(m[4]), m[5], bool(m[6])) if m else None


def from_package(text: str) -> str:
    """Python-Schreibweise des Pakets, z. B. "0.1.1.dev3+ga7e002b.d20261223"."""
    m = re.fullmatch(r"(\d+\.\d+\.\d+)\.dev(\d+)(?:\+g([0-9a-f]+)(\.d\d+)?)?", text)
    if m is None:
        return text
    build = f"+{m[3]}{'.dirty' if m[4] else ''}" if m[3] else ""
    return f"{m[1]}-dev.{m[2]}{build}"


def from_git(root: Path) -> str | None:
    if not (root / ".git").exists() or not (root / "pyproject.toml").is_file():
        return None
    try:
        out = subprocess.run(
            ["git", "describe", "--tags", "--long", "--dirty", *(f"--match={p}" for p in _TAG)],
            cwd=root, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):  # kein Git, kein Tag
        return None
    return from_describe(out)


def short(text: str) -> str:
    """Für die Kopfzeile: ohne Anzahl der Commits und Hash, z. B. "0.1.1-dev"."""
    return re.sub(r"-dev\..*", "-dev", text)


def version() -> str:
    found = from_git(Path(__file__).resolve().parents[2])
    if found:
        return found
    try:
        return from_package(metadata.version("myraceengineer"))
    except metadata.PackageNotFoundError:
        return UNKNOWN
