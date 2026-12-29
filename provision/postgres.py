"""Portable, user-owned PostgreSQL for the pinned DAB release on Windows.

From dab-eval:
    python provision/postgres.py start
    python provision/postgres.py restore [bookreview ...]
    python provision/postgres.py verify [bookreview ...]
    python provision/postgres.py stop

The staging databases, private configuration and binaries live under HOME only.
No Windows service, system-wide environment variables or PATH changes are used.
"""

import argparse
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg import sql

if not __package__:  # Support python provision/<script>.py
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dataforge import env as runtime_env
from dataforge.datasets.validator_runner import PINNED_COMMIT

BASE = runtime_env.database_home()
HOME = BASE / 'postgres'
DATA = BASE / 'data' / PINNED_COMMIT
CLUSTER = HOME / 'cluster'
BIN = HOME / 'pgsql' / 'bin'
PRIVATE = HOME / 'cluster.dpapi'
READER = HOME / 'readonly.env'
HOST = '127.0.0.1'
PORT = 55473
ADMIN = 'dab_admin'
LOADER = 'postgres'  # Upstream dumps explicitly reference this owner.
USER = 'dab_reader'
PACKAGE = 'postgresql-17.12-4-windows-x64-binaries.zip'
EDB_URL = 'https://get.enterprisedb.com/postgresql/' + PACKAGE
# https://www.enterprisedb.com/download-postgresql-binaries (Windows x64 checksum)
SHA256 = 'a8cc32b7b87f849fe02f53a07a08f5f3fea1941bd607d347f1454e0502806a08'
PKG_BYTES = 386261230


def message(*items):
    print(*items, flush=True)


def executable(args, *, check=True):
    # Do not propagate application credentials or libpq connection settings.
    keys = (
        'SYSTEMROOT',
        'WINDIR',
        'SYSTEMDRIVE',
        'TMP',
        'TEMP',
        'USERPROFILE',
        'APPDATA',
        'LOCALAPPDATA',
        'COMSPEC',
        'USERNAME',
        'PROCESSOR_ARCHITECTURE',
    )
    env = {k: os.environ[k] for k in keys if k in os.environ}
    env['PATH'] = str(BIN) + os.pathsep + str(Path(env['SYSTEMROOT']) / 'System32')
    # pg_ctl starts a long-lived child. Inherited PIPE handles would keep its
    # parent waiting even after pg_ctl itself exits.
    output = subprocess.PIPE if Path(args[0]).name == 'whoami.exe' else subprocess.DEVNULL
    result = subprocess.run(
        args,
        cwd=HOME,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=output,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=180,
    )
    if check and result.returncode:
        raise RuntimeError(f'{Path(args[0]).name} failed ({result.returncode}), check {HOME / "server.log"}')
    return result


def private_folder():
    if os.name != 'nt' or not BASE.is_absolute() or BASE == Path(BASE.anchor):
        raise RuntimeError('DATAFORGE_HOME must be an absolute local Windows directory')
    if HOME.resolve() != HOME or BASE.drive.startswith('\\\\'):
        raise RuntimeError('Refusing redirected PostgreSQL directory')
    HOME.mkdir(parents=True, exist_ok=True)
    if not PRIVATE.exists():
        allowed = {PACKAGE, 'provision.lock', 'pgsql'}
        if any(item.name not in allowed or item.resolve() != item for item in HOME.iterdir()):
            raise RuntimeError('Unrecognized files in PostgreSQL directory, refusing initialization')
        if BIN.parent.exists() and not (BIN.parent / 'edb.sha256').is_file():
            raise RuntimeError('Existing PostgreSQL installation, refusing initialization')
        system = Path(os.environ['SYSTEMROOT']) / 'System32'
        identity = executable([system / 'whoami.exe', '/user', '/fo', 'csv', '/nh']).stdout
        sid = re.search(rb'S-1-\d+(?:-\d+)+', identity)
        if not sid:
            raise RuntimeError('Unable to identify Windows user')
        executable(
            [
                system / 'icacls.exe',
                str(HOME),
                '/inheritance:r',
                '/grant:r',
                '*' + sid[0].decode('ascii') + ':(OI)(CI)F',
                '*S-1-5-18:(OI)(CI)F',
            ]
        )


@contextmanager
def deployment_lock():
    import msvcrt

    with (HOME / 'provision.lock').open('a+b') as handle:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise RuntimeError('PostgreSQL provisioning is in progress') from None
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def install_package():
    if (BIN / 'pg_ctl.exe').exists():
        if (BIN.parent / 'edb.sha256').read_text(encoding='ascii').strip() != SHA256:
            raise RuntimeError('Unrecognized PostgreSQL binaries')
        return
    package = HOME / PACKAGE
    with tempfile.TemporaryDirectory(dir=HOME) as tmp:
        staging = Path(tmp)
        if not package.is_file():
            message('Downloading EDB PostgreSQL 17.12 x64')
            pending = staging / PACKAGE
            with urllib.request.urlopen(EDB_URL, timeout=90) as response, pending.open('xb') as output:
                for chunk in iter(lambda: response.read(1024 * 1024), b''):
                    if output.tell() + len(chunk) > PKG_BYTES:
                        raise RuntimeError('Unexpected package size')
                    output.write(chunk)
        else:
            pending = package
        with pending.open('rb') as stream:
            if (
                pending.stat().st_size != PKG_BYTES
                or hashlib.file_digest(stream, 'sha256').hexdigest() != SHA256
            ):
                raise RuntimeError('EDB package SHA-256 mismatch')
        if pending != package:
            pending.rename(package)
        with zipfile.ZipFile(package) as archive:
            for item in archive.infolist():
                if item.filename.startswith(
                    ('pgsql/bin/', 'pgsql/lib/', 'pgsql/share/', 'pgsql/doc/postgresql/COPYRIGHT')
                ):
                    archive.extract(item, staging)
        runtime = staging / 'pgsql'
        if not all((runtime / 'bin' / f'{name}.exe').is_file() for name in ('initdb', 'pg_ctl', 'postgres')):
            raise RuntimeError('Incomplete PostgreSQL archive')
        (runtime / 'edb.sha256').write_text(SHA256, encoding='ascii')
        runtime.rename(BIN.parent)
    message('Verified and extracted PostgreSQL 17.12 x64')


def credentials():
    from dataforge.storage import protect

    if not PRIVATE.exists():
        material = {
            'commit': PINNED_COMMIT,
            **{name: secrets.token_urlsafe(36) for name in (ADMIN, USER, LOADER)},
        }
        with PRIVATE.open('x', encoding='ascii') as dst:
            dst.write(protect(json.dumps(material)))
    material = json.loads(protect(PRIVATE.read_text(encoding='ascii'), decrypt=True))
    if material['commit'] != PINNED_COMMIT:
        raise RuntimeError('Cluster revision mismatch')
    return material


def initialize(material):
    if CLUSTER.exists():
        if (CLUSTER / 'PG_VERSION').read_text(encoding='ascii').strip() != '17':
            raise RuntimeError('Unexpected cluster version')
        return
    with tempfile.TemporaryDirectory(dir=HOME) as tmp:
        folder = Path(tmp)
        pw = folder / 'bootstrap'
        pw.write_text(material[ADMIN] + '\n', encoding='ascii')
        pending = folder / 'cluster'
        executable(
            [
                BIN / 'initdb.exe',
                '-D',
                pending,
                '--locale=C',
                '--encoding=UTF8',
                '--username=' + ADMIN,
                '--auth=scram-sha-256',
                '--pwfile=' + str(pw),
            ]
        )
        with (pending / 'postgresql.conf').open('a', encoding='ascii') as cfg:
            cfg.write(f"""
listen_addresses = '{HOST}'
port = {PORT}
password_encryption = 'scram-sha-256'
cluster_name = 'dab_{PINNED_COMMIT[:12]}'
shared_buffers = '128MB'
max_connections = 40
log_statement = 'none'
log_min_error_statement = 'panic'
""")
        (pending / 'pg_hba.conf').write_text(
            f'host all {ADMIN},{LOADER},{USER} 127.0.0.1/32 scram-sha-256\n', encoding='ascii'
        )
        pending.rename(CLUSTER)
    message('Initialized dedicated cluster')


def pg_ctl(command):
    args = [BIN / 'pg_ctl.exe', '-D', CLUSTER]
    if command == 'start':
        args.extend(['-l', HOME / 'server.log', '-w', '-t', '60'])
    elif command == 'stop':
        args.extend(['-m', 'smart', '-w', '-t', '60'])
    result = executable(args + [command], check=command != 'status')
    if command == 'status' and result.returncode not in (0, 3):
        raise RuntimeError('Unknown PostgreSQL service state')
    return result.returncode == 0


def connect(material, user=ADMIN, db='postgres', autocommit=True):
    return psycopg.connect(
        host=HOST,
        hostaddr=HOST,
        port=PORT,
        dbname=db,
        user=user,
        password=material[user],
        sslmode='disable',
        connect_timeout=5,
        autocommit=autocommit,
        application_name='dab_provision',
    )


def check_instance(admin):
    directory, listener, port, name = admin.execute(
        "SELECT current_setting('data_directory'), current_setting('listen_addresses'), "
        "current_setting('port'), current_setting('cluster_name')"
    ).fetchone()
    if (Path(directory).resolve(), listener, port, name) != (
        CLUSTER,
        HOST,
        str(PORT),
        'dab_' + PINNED_COMMIT[:12],
    ):
        raise RuntimeError('Unexpected PostgreSQL instance')


def create_roles(admin, material):
    with admin.transaction():
        for role in (LOADER, USER):
            if not admin.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', (role,)).fetchone():
                admin.execute(
                    sql.SQL(
                        'CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOCREATEROLE '
                        'NOCREATEDB NOREPLICATION NOBYPASSRLS PASSWORD {}'
                    ).format(sql.Identifier(role), sql.Literal(material[role]))
                )
        admin.execute('ALTER ROLE dab_reader SET default_transaction_read_only=on')
        admin.execute("ALTER ROLE dab_reader SET statement_timeout='10s'")
        admin.execute("ALTER ROLE dab_reader SET idle_in_transaction_session_timeout='30s'")
        admin.execute('REVOKE CREATE, TEMP ON DATABASE postgres FROM PUBLIC')
        admin.execute('REVOKE CREATE ON SCHEMA public FROM PUBLIC')
        admin.execute('REVOKE CONNECT ON DATABASE template1 FROM PUBLIC')


def configure_roles(admin, material):
    if not READER.exists():
        create_roles(admin, material)
    with connect(material, USER) as reader:
        row = reader.execute(
            "SELECT current_setting('transaction_read_only'), "
            "has_database_privilege(current_database(),'CREATE,TEMP')"
        ).fetchone()
        if row != ('on', False):
            raise RuntimeError('Read-only role check failed')
    dsn = psycopg.conninfo.make_conninfo(
        host=HOST,
        port=PORT,
        dbname='postgres',
        user=USER,
        password=material[USER],
        sslmode='disable',
        connect_timeout=5,
    )
    if READER.exists():
        if READER.read_text(encoding='ascii').strip() != dsn:
            raise RuntimeError('Unexpected readonly.env, refusing to overwrite')
    else:
        with READER.open('x', encoding='ascii') as file:
            file.write(dsn + '\n')


def start():
    install_package()
    material = credentials()
    initialize(material)
    if not pg_ctl('status'):
        pg_ctl('start')
    with connect(material) as admin:
        check_instance(admin)
        configure_roles(admin, material)
    message(f'PostgreSQL ready on {HOST}:{PORT}')
    return material


def dump_specs(names):
    from dataforge.datasets import official_dab as dab

    dab.verify_sources()
    specs = dab._index(dab.OFFICIAL_ROOT, dab.SOURCE_ROOT)
    candidates = {}
    for spec in specs.values():
        for client, cfg in spec['clients'].items():
            if dab._engine(cfg) == 'postgres':
                relative = f"query_{spec['name']}/{cfg['sql_file']}"
                entry = next(e for e in spec['entries'] if e['path'] == relative)
                candidates[spec['name'].casefold()] = (spec['name'], client, cfg['db_name'], entry)
    if names:
        selected = {name.casefold() for name in names}
        if selected - set(candidates):
            raise RuntimeError(
                'Unsupported dataset. Supported: ' + ', '.join(x[0] for x in candidates.values())
            )
        candidates = {key: item for key, item in candidates.items() if key in selected}
    return sorted(candidates.values(), key=lambda item: item[3]['size'])


def execute_dump(connection, stream):
    """Read official plain SQL directly. Never run psql shell commands from a dump."""
    batch = bytearray()
    cutoff = 1024 * 1024

    def flush():
        if batch.strip():
            connection.execute(bytes(batch), prepare=False)
        batch.clear()

    for line in stream:
        if line.startswith(b'COPY '):
            # imdb sends tab-delimited CSV, the other pg_dump files use text.
            # Never accumulate an unrecognized COPY data block as an SQL command.
            if not re.search(rb' FROM stdin(?: WITH \([^;]+\))?;\s*$', line, re.I):
                raise RuntimeError('Unexpected COPY format in official dump')
            flush()
            with connection.cursor() as cursor, cursor.copy(line.rstrip()) as copy:
                for payload in stream:
                    if payload.rstrip(b'\r\n') == b'\\.':
                        break
                    batch.extend(payload)
                    if len(batch) >= cutoff:
                        copy.write(bytes(batch))
                        batch.clear()
                else:
                    raise RuntimeError('Unterminated COPY block')
                if batch:
                    copy.write(bytes(batch))
                    batch.clear()
        elif line.startswith((b'\\restrict ', b'\\unrestrict ')):
            # These affect psql only. The Python driver never interprets meta-commands.
            continue
        else:
            if len(batch) >= cutoff and line.startswith(b'INSERT INTO ') and batch.rstrip().endswith(b';'):
                flush()
            batch.extend(line)
    flush()


def database_record(admin, name):
    return admin.execute(
        "SELECT shobj_description(oid,'pg_database') FROM pg_database WHERE datname=%s", (name,)
    ).fetchone()


def verify_access(name, client):
    from dataforge.datasets import databases

    config = {'type': 'postgres', 'db_name': name}
    os.environ['DATAFORGE_POSTGRES_DSN'] = READER.read_text(encoding='ascii').strip()
    with psycopg.connect(runtime_env.required('DATAFORGE_POSTGRES_DSN'), dbname=name) as reader:
        role = reader.execute("""SELECT current_user, current_setting('transaction_read_only'),
            has_database_privilege(current_database(), 'CREATE,TEMP'),has_schema_privilege('public','CREATE')
        """).fetchone()
        if role != (USER, 'on', False, False):
            raise RuntimeError('Unexpected database privileges')
        tables = reader.execute("""SELECT c.relname, has_table_privilege(c.oid, 'SELECT'),
            has_table_privilege(c.oid, 'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
            FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND c.relkind IN ('r','p') ORDER BY c.relname""").fetchall()
        if not tables or not all(select and not write for _, select, write in tables):
            raise RuntimeError('Unexpected table privileges or missing tables')
        nonempty = sum(
            reader.execute(
                sql.SQL('SELECT EXISTS (SELECT 1 FROM public.{} LIMIT 1)').format(sql.Identifier(table))
            ).fetchone()[0]
            for table, _, _ in tables
        )
        if not nonempty:
            raise RuntimeError('No restored records')
    columns = databases.schema({client: config})[client]
    if not columns.get('rows'):
        raise RuntimeError('No columns visible to the DAB database adapter')
    return len(tables)


def restore_new(admin, material, name, client, marker, path):
    # The final name never refers to a partially restored database, and never
    # replaces a database which was already present when restoration started.
    stage = 'dab_import_' + secrets.token_hex(9)
    ident = sql.Identifier(stage)
    admin.execute(
        sql.SQL('CREATE DATABASE {} OWNER postgres TEMPLATE template0 ENCODING {}').format(
            ident, sql.Literal('UTF8')
        )
    )
    try:
        admin.execute(sql.SQL('REVOKE ALL ON DATABASE {} FROM PUBLIC').format(ident))
        admin.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO dab_reader').format(ident))
        with connect(material, LOADER, stage, autocommit=False) as conn:
            with path.open('rb') as stream:
                execute_dump(conn, stream)
            conn.execute('REVOKE CREATE ON SCHEMA public FROM PUBLIC')
            conn.execute('GRANT USAGE ON SCHEMA public TO dab_reader')
            conn.execute('GRANT SELECT ON ALL TABLES IN SCHEMA public TO dab_reader')
            conn.execute('ANALYZE')
        verify_access(stage, client)
        admin.execute(sql.SQL('COMMENT ON DATABASE {} IS {}').format(ident, sql.Literal(marker)))
        admin.execute(sql.SQL('ALTER DATABASE {} RENAME TO {}').format(ident, sql.Identifier(name)))
    except Exception:
        # Only this invocation's newly created, random staging name is eligible.
        admin.execute(sql.SQL('DROP DATABASE IF EXISTS {}').format(ident))
        raise


def process_dumps(material, command, names):
    from dataforge.datasets import official_dab as dab

    errors = 0
    with connect(material) as admin:
        check_instance(admin)
        for dataset, client, name, entry in dump_specs(names):
            try:
                path = dab.data_path(entry)
                if path != DATA / entry['path'] or not path.resolve().is_relative_to(DATA):
                    raise RuntimeError('Unexpected data path')
                if not path.exists():
                    message(dataset, 'waiting for', path.name)
                    if names or command == 'verify':
                        errors += 1
                    continue
                if not dab._verify_file(path, entry):
                    raise RuntimeError('Dump verification failed')
                marker = f"DAB {PINNED_COMMIT} {entry['sha256']}"
                record = database_record(admin, name)
                if record is not None and record[0] != marker:
                    raise RuntimeError('Database already exists with different provenance; left unchanged')
                if record is None:
                    if command == 'verify':
                        raise RuntimeError('Database is not restored')
                    message(dataset, 'restoring', entry['size'], 'bytes')
                    restore_new(admin, material, name, client, marker, path)
                count = verify_access(name, client)
                message(dataset, 'verified', name, count, 'read-only tables')
            except psycopg.Error as exc:
                message(dataset, 'failed', type(exc).__name__, exc.sqlstate or 'connection')
                errors += 1
            except (OSError, RuntimeError, ValueError) as exc:
                message(dataset, 'failed', str(exc))
                errors += 1
    if errors:
        raise RuntimeError(f'{errors} dataset(s) need attention')


def main():
    parser = argparse.ArgumentParser(description='Local PostgreSQL for DataAgentBench')
    parser.add_argument('command', choices=['start', 'stop', 'status', 'restore', 'verify'])
    parser.add_argument('datasets', nargs='*')
    args = parser.parse_args()
    # This is a dedicated CLI process, not the web application's process.
    for key in list(os.environ):
        if key.startswith('PG'):
            del os.environ[key]
    os.environ['DATAFORGE_DATA_DIR'] = str(HOME)
    os.environ['DATAFORGE_OFFICIAL_DATA_DIR'] = str(DATA.parent)
    private_folder()
    with deployment_lock():
        if args.command in ('stop', 'status'):
            if not (CLUSTER / 'PG_VERSION').exists() or not pg_ctl('status'):
                message('PostgreSQL stopped')
                return
            with connect(credentials()) as admin:
                check_instance(admin)
            if args.command == 'stop':
                pg_ctl('stop')
                message('PostgreSQL stopped')
            else:
                message(f'PostgreSQL ready on {HOST}:{PORT}')
            return
        material = start()
        if args.command in ('restore', 'verify'):
            process_dumps(material, args.command, args.datasets)


if __name__ == '__main__':
    try:
        main()
    except psycopg.Error as exc:
        sys.exit(f'PostgreSQL error: {type(exc).__name__} ({exc.sqlstate or "connection"})')
    except (RuntimeError, OSError, ValueError) as exc:
        sys.exit(str(exc))
