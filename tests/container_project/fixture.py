"""Hold one synthetic queue lease until Docker stops this disposable fixture."""

import secrets
import signal
import tempfile
import threading
from pathlib import Path

from dataforge import env as runtime_env
from dataforge.training.queue import Queue
from tests.test_training import JOB


def main():
    done = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: done.set())
    token = secrets.token_hex(16)
    queue = Queue(runtime_env.required('DATAFORGE_TRAINING_DIR'))
    queue.heartbeat(token, dict(torch='test'))
    ident = queue.submit(JOB)['id']
    if queue.claim(token) != ident:
        raise RuntimeError('unexpected job')
    (Path(tempfile.gettempdir()) / 'dab-trainer.lease').write_text(token)
    print('RuntimeError: synthetic-private-detail', flush=True)
    while not done.wait(2):
        queue.heartbeat(token, dict(torch='test'))
    queue.finish(ident, 'fixture stopped')
    with queue.open(True) as db:
        db.execute('UPDATE worker SET seen=0 WHERE token=?', (token,))


if __name__ == '__main__':
    main()
