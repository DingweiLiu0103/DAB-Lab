"""DataForge configuration with read-only support for legacy deployment variables."""

import os
from pathlib import Path


def get(name, default=None):
    """An explicit new value (even empty) wins. Never copy secrets into the process environment."""
    if name.startswith('DAB_'):
        # Saved database configurations can specify the name of an old environment variable.
        name = 'DATAFORGE_' + name[4:]
    if name in os.environ or not name.startswith('DATAFORGE_'):
        return os.environ.get(name, default)
    suffix = name.removeprefix('DATAFORGE_')
    legacy = 'DAB_LAB_HOME' if suffix == 'HOME' else 'DAB_' + suffix
    if legacy in os.environ:
        return os.environ[legacy]
    if suffix in ('DATA_DIR', 'KEY_DIR', 'TRAINING_DIR', 'TRAINER_BUILD'):
        return os.environ.get('DATAFORGE_DEFAULT_' + suffix, default)
    return default


def required(name):
    value = get(name)
    if value is None:
        raise KeyError(name)
    return value


def database_home():
    """Keep an existing external benchmark store when upgrading without an explicit path."""
    configured = get('DATAFORGE_HOME')
    if configured:
        return Path(configured)
    legacy = Path(r'F:\DAB-Lab\bf0751f801da')
    return legacy if legacy.is_dir() else Path(r'F:\data-forge\bf0751f801da')
