"""The settings a command runs with: the environment, plus the options every command shares."""

from __future__ import annotations

import argparse
from pathlib import Path

from computeruse.config import Settings, get_settings


def settings_from(args: argparse.Namespace) -> Settings:
    s = get_settings()
    if getattr(args, "data_dir", None):
        s.data_dir = Path(args.data_dir)
    return s
