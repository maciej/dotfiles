from __future__ import annotations

import os
import sys
from typing import TextIO

STATUS_COLORS = {
    "RUN": "36",
    "OK": "32",
    "SKIP": "33",
    "WARN": "33",
    "FAIL": "31",
}


def colorize(text: str, color: str | None, stream: TextIO) -> str:
    if (
        color
        and stream.isatty()
        and not os.environ.get("NO_COLOR")
        and os.environ.get("TERM") != "dumb"
    ):
        return f"\x1b[{color}m{text}\x1b[0m"
    return text


def heading(mode: str, platform: str, groups: list[str]) -> None:
    title = colorize("dotfiles", "1;36", sys.stdout)
    optional_groups = f" · {', '.join(groups)}" if groups else ""
    print(f"{title} · {mode} install · {platform}{optional_groups}\n", flush=True)


def status(label: str, stage: str, message: str) -> None:
    stream = sys.stderr if label in {"WARN", "FAIL"} else sys.stdout
    color_label = colorize(label, STATUS_COLORS.get(label), stream)
    text = message.replace("\n", "\n        ")
    padding = " " * (6 - len(label))
    print(f"  {color_label}{padding}{stage:<16}  {text}", file=stream, flush=True)


def finish(mode: str) -> None:
    label = colorize("Done", STATUS_COLORS["OK"], sys.stdout)
    print(f"\n{label}    {mode.capitalize()} install complete", flush=True)
