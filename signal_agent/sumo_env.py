"""Locate SUMO binaries, whether from the eclipse-sumo wheel or a system install."""

from __future__ import annotations

import os
import shutil
from pathlib import Path


def sumo_home() -> Path:
    try:
        import sumo

        return Path(sumo.SUMO_HOME)
    except ImportError:
        pass
    env = os.environ.get("SUMO_HOME")
    if env:
        return Path(env)
    found = shutil.which("sumo")
    if found:
        return Path(found).resolve().parent.parent
    raise RuntimeError("SUMO not found. Run: pip install eclipse-sumo")


def binary(name: str) -> str:
    """Absolute path to a SUMO tool such as 'sumo' or 'netconvert'."""
    base = sumo_home() / "bin" / name
    for candidate in (base, base.with_suffix(".exe")):
        if candidate.exists():
            return str(candidate)
    raise RuntimeError(f"SUMO binary not found: {base}")
