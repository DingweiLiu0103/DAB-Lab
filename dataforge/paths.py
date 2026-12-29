"""Project paths. Importing this module does not open a database or read credentials."""

from pathlib import Path

from dataforge import env as runtime_env

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "static"
OFFICIAL = ROOT / "official"
RUNTIME = ROOT / ".runtime"
DEFAULT_RUNTIME = RUNTIME / "official-v6"


def runtime_dir():
    return Path(runtime_env.get("DATAFORGE_DATA_DIR", DEFAULT_RUNTIME)).resolve()
