from __future__ import annotations

import os
from pathlib import Path

from .options import Options
from .output import status

DOTFILES_DIR = Path(
    os.environ.get("DOTFILES_DIR", Path(__file__).resolve().parents[2])
).resolve()
CURRENT_OPTIONS = Options()


def detail(stage: str, message: str) -> None:
    if CURRENT_OPTIONS.verbose:
        status("INFO", stage, message)
