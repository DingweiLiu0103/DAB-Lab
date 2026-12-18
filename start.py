"""Start the local workbench after configuring the selected runtime."""

import os
import sys

from dab.paths import RUNTIME, runtime_dir
from provision import managed


def main():
    runtime = runtime_dir()
    options = managed.configure(runtime, sys.argv)
    legacy = RUNTIME / "official-v2" / "official-data"
    if runtime.resolve() == RUNTIME / "official-v3" and legacy.is_dir():
        os.environ.setdefault("DAB_OFFICIAL_DATA_DIR", str(legacy))

    # Storage and dataset modules read the configured paths when first imported.
    from dab.web import server

    server.main(lambda: managed.begin(options))


if __name__ == "__main__":
    main()
