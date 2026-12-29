"""Create an isolated test cluster on loopback, never use an existing database."""

import os
import secrets
import socket
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg import sql


@contextmanager
def cluster():
    binary = Path(os.environ['DATAFORGE_TEST_PG_BIN']).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='dab-pg-') as folder:
        root = Path(folder)
        data = root / 'cluster'
        bootstrap = secrets.token_urlsafe(32)
        password = root / 'init'
        password.write_text(bootstrap + '\n', encoding='ascii')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        env = {k: v for k, v in os.environ.items() if not k.startswith(('PG', 'DATAFORGE_', 'DAB_'))}

        def run(program, *args):
            with (root / 'fixture.log').open('ab') as log:
                cmd = [str(binary / program), '-D', str(data), *args]
                proc = subprocess.run(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    cwd=folder,
                    env=env,
                    timeout=60,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )
            if proc.returncode:
                msg = (
                    (root / 'fixture.log')
                    .read_text(encoding='utf8', errors='replace')
                    .replace(bootstrap, '[redacted]')
                )
                raise RuntimeError(msg[-800:])

        run(
            'initdb',
            '-U',
            'fixture',
            '--pwfile=' + str(password),
            '--auth=scram-sha-256',
            '--no-locale',
            '-E',
            'UTF8',
            '-N',
        )
        password.unlink()
        with (data / 'postgresql.conf').open('a', encoding='ascii') as config:
            config.write(f"\nlisten_addresses='127.0.0.1'\nport={port}\nunix_socket_directories=''\n")
        run('pg_ctl', '-w', '-l', str(root / 'server.log'), 'start')
        try:
            endpoint = dict(host='127.0.0.1', port=port, dbname='postgres')
            with psycopg.connect(
                **endpoint, user='fixture', password=bootstrap, connect_timeout=3, autocommit=True
            ) as db:
                pairs = {}
                for name in ('first_reader', 'next_reader', 'writer'):
                    pairs[name] = secrets.token_urlsafe(32)
                    db.execute(
                        sql.SQL('CREATE ROLE {} LOGIN PASSWORD {}').format(
                            sql.Identifier(name), sql.Literal(pairs[name])
                        )
                    )
                db.execute('CREATE TABLE public.orders(buyer text, amount numeric(12,2), hidden text)')
                db.execute("INSERT INTO public.orders VALUES('A',12.50,'private sample')")
                db.execute('GRANT SELECT ON public.orders TO first_reader, next_reader, writer')
                db.execute('GRANT UPDATE ON public.orders TO writer')
                yield endpoint, pairs, db
        finally:
            run('pg_ctl', '-w', '-m', 'fast', 'stop')
