"""Project paths. Importing this module does not open a database or read credentials."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "static"
OFFICIAL = ROOT / "official"
RUNTIME = ROOT / ".runtime"
DEFAULT_RUNTIME = RUNTIME / "official-v6"


def runtime_dir():
    return Path(os.environ.get("DAB_DATA_DIR", DEFAULT_RUNTIME)).resolve()
