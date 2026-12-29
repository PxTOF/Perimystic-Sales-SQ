"""Where everything is. The program and your private data are in two different folders, so an update or a git commit never
touches your data."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def home() -> Path:
    """Your private folder. BRAIN_HOME changes it, for tests or a second brand."""
    return Path(os.environ.get("BRAIN_HOME") or Path.home() / "Perimystic-Sales-SQ-Data")


def database() -> Path:
    return home() / "brain.db"


def settings() -> Path:
    return home() / "settings.json"


def exclusions() -> Path:
    return home() / "exclusions.csv"


def knowledge() -> Path:
    return home() / "knowledge"


def logs() -> Path:
    return home() / "logs"


def starter() -> Path:
    return ROOT / "starter"


def prompts() -> Path:
    return ROOT / "prompts"
