"""Run the training browser suite against an isolated CPU worker without Compose."""

import os
import subprocess
import sys
import tempfile
import threading
import time


def main():
    for key in list(os.environ):
        if key.startswith(('DATAFORGE_', 'DAB_')):
            del os.environ[key]
    with tempfile.TemporaryDirectory() as folder:
        os.environ.update(
            DATAFORGE_DATA_DIR=folder,
            DATAFORGE_TRAINING_DIR=folder,
            CUDA_VISIBLE_DEVICES='',
            DATAFORGE_PLATFORM_ORIGIN=sys.argv[2],
            TMPDIR=folder,
            TEMP=folder,
            TMP=folder,
        )
        from dataforge import storage
        from dataforge.web.server import Handler, Server

        storage.seed()
        with Server(('127.0.0.1', int(sys.argv[1])), Handler) as server:
            with subprocess.Popen(
                [sys.executable, '-B', '-m', 'dataforge.training.worker'],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
            ) as worker:
                try:
                    for _ in range(240):
                        with server.training.open() as db:
                            if server.training.online(db):
                                break
                        if worker.poll() is not None:
                            raise RuntimeError('CPU worker exited')
                        time.sleep(0.25)
                    else:
                        raise TimeoutError('CPU worker not ready')
                    threading.Thread(target=server.serve_forever, daemon=True).start()
                    print(server.accounts.code.read_text(encoding='ascii'), flush=True)
                    sys.stdin.readline()
                    server.shutdown()
                finally:
                    worker.terminate()
                    worker.wait()


if __name__ == '__main__':
    main()
