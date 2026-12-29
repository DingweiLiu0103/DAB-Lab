"""Isolated MongoDB Community for the pinned DAB release on Windows.

Run python provision/mongo.py start, restore [dataset ...], verify [dataset ...],
status or stop. Only already downloaded and verified official BSON is restored.
"""

import argparse
import hashlib
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

import bson
import pymongo

if not __package__:  # Support python provision/<script>.py
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dataforge import env as runtime_env
from dataforge.datasets.validator_runner import PINNED_COMMIT

BASE = runtime_env.database_home()
HOME = BASE / 'mongo'
DATA = BASE / 'data' / PINNED_COMMIT
CLUSTER = HOME / 'db'
SERVER = HOME / 'server' / 'mongod.exe'
PRIVATE = HOME / 'instance.dpapi'
READER = HOME / 'readonly.env'
HOST, PORT = '127.0.0.1', 27867
ADMIN, USER = 'dab_admin', 'dab_reader'
PACKAGE = HOME / 'mongodb-7.0.50.zip'
URL = 'https://fastdl.mongodb.org/windows/mongodb-windows-x86_64-7.0.50.zip'
# SHA-256 of the Windows x64 Community package from https://downloads.mongodb.org/current.json.
ZIP_SHA = '7f38e36c17d83b3cdb41298c559c6cff5175ca2e984d3a6618ba4ff0262e9868'
EXE_SHA = '5c30caec2fa0ab9fe6750096da373d58f7a276353eead0440155b67d55182965'
ZIP_SIZE = 639190593


def private_folder():
    if os.name != 'nt' or not BASE.is_absolute() or BASE == Path(BASE.anchor):
        raise RuntimeError('Requires Windows and the pinned DAB revision')
    for item in (HOME, CLUSTER, SERVER, PRIVATE, READER):
        if item.resolve() != item:
            raise RuntimeError('Refusing redirected MongoDB paths')
    HOME.mkdir(parents=True, exist_ok=True)
    if not PRIVATE.exists():
        if CLUSTER.exists() or READER.exists():
            raise RuntimeError('Found existing MongoDB files, refusing initialization')
        system = Path(os.environ['SYSTEMROOT']) / 'System32'
        identity = subprocess.check_output([system / 'whoami.exe', '/user', '/fo', 'csv', '/nh'])
        sid = re.search(rb'S-1-\d+(?:-\d+)+', identity)
        if not sid:
            raise RuntimeError('Cannot determine Windows user')
        subprocess.run(
            [
                system / 'icacls.exe',
                HOME,
                '/inheritance:r',
                '/grant:r',
                '*' + sid[0].decode('ascii') + ':(OI)(CI)F',
                '*S-1-5-18:(OI)(CI)F',
            ],
            check=True,
            capture_output=True,
        )


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def install_package():
    marker = SERVER.parent / 'package.sha256'
    if SERVER.is_file() and marker.is_file():
        if digest(SERVER) != EXE_SHA or marker.read_text(encoding='ascii') != ZIP_SHA:
            raise RuntimeError('Unexpected MongoDB server binary or package marker')
        return
    if PACKAGE.with_suffix('.zip.part').exists() and not PACKAGE.exists():
        raise RuntimeError('The MongoDB package is still downloading')
    with tempfile.TemporaryDirectory(dir=HOME) as tmp:
        stage = Path(tmp)
        archive = PACKAGE if PACKAGE.exists() else stage / PACKAGE.name
        if not archive.exists():
            print('Downloading MongoDB Community 7.0.50 x64', flush=True)
            with urllib.request.urlopen(URL, timeout=120) as src, archive.open('xb') as out:
                for chunk in iter(lambda: src.read(1024 * 1024), b''):
                    if out.tell() + len(chunk) > ZIP_SIZE:
                        raise RuntimeError('Unexpected MongoDB package length')
                    out.write(chunk)
        if archive.stat().st_size != ZIP_SIZE or digest(archive) != ZIP_SHA:
            raise RuntimeError('MongoDB package SHA-256 mismatch')
        if archive != PACKAGE:
            archive.rename(PACKAGE)
        target = stage / 'server'
        target.mkdir()
        with zipfile.ZipFile(PACKAGE) as z:
            for name in ['bin/mongod.exe', 'LICENSE-Community.txt', 'MPL-2', 'README', 'THIRD-PARTY-NOTICES']:
                entry = 'mongodb-win32-x86_64-windows-7.0.50/' + name
                (target / Path(name).name).write_bytes(z.read(entry))
        if digest(target / SERVER.name) != EXE_SHA:
            raise RuntimeError('MongoDB executable SHA-256 mismatch')
        if SERVER.parent.exists():
            if not all(
                (SERVER.parent / f.name).is_file() and digest(SERVER.parent / f.name) == digest(f)
                for f in target.iterdir()
            ):
                raise RuntimeError('Unexpected pre-existing server files')
        else:
            target.rename(SERVER.parent)
        with marker.open('x', encoding='ascii') as out:
            out.write(ZIP_SHA)


def specs():
    from dataforge.datasets import official_dab as dab

    result = {}
    for spec in dab._index(dab.OFFICIAL_ROOT, dab.SOURCE_ROOT).values():
        for cfg in spec['clients'].values():
            if dab._engine(cfg) == 'mongodb':
                prefix = f"query_{spec['name']}/{cfg['dump_folder']}/{cfg['db_name']}/"
                files = [e for e in spec['entries'] if e['path'].startswith(prefix)]
                result[spec['name']] = cfg['db_name'], files
    return result


def credentials():
    from dataforge.storage import protect

    if not PRIVATE.exists():
        data = {'commit': PINNED_COMMIT, ADMIN: secrets.token_urlsafe(36), USER: secrets.token_urlsafe(36)}
        with PRIVATE.open('x', encoding='ascii') as dst:
            dst.write(protect(json.dumps(data)))
    data = json.loads(protect(PRIVATE.read_text(encoding='ascii'), decrypt=True))
    if data['commit'] != PINNED_COMMIT:
        raise RuntimeError('MongoDB cluster revision mismatch')
    return data


def listening():
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex((HOST, PORT)) == 0


def spawn():
    install_package()
    CLUSTER.mkdir(exist_ok=True)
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
    env['PATH'] = str(Path(env['SYSTEMROOT']) / 'System32')
    proc = subprocess.Popen(
        [
            SERVER,
            '--dbpath',
            CLUSTER,
            '--bind_ip',
            HOST,
            '--port',
            str(PORT),
            '--auth',
            '--noscripting',
            '--wiredTigerCacheSizeGB',
            '0.5',
            '--logpath',
            HOME / 'server.log',
            '--logappend',
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=HOME,
        env=env,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    for _ in range(300):
        if proc.poll() is not None:
            raise RuntimeError(f'MongoDB failed to start ({proc.returncode}). Check {HOME / "server.log"}')
        if listening() and (CLUSTER / 'mongod.lock').read_text().strip() == str(proc.pid):
            return
        time.sleep(0.2)
    raise RuntimeError('MongoDB startup timed out')


def client(**kwargs):
    return pymongo.MongoClient(
        HOST, PORT, authSource='admin', directConnection=True, serverSelectionTimeoutMS=5000, **kwargs
    )


def start(material, catalog):
    if not listening():
        spawn()
        if not READER.exists():
            with client() as local:
                try:
                    local.admin.command('createUser', ADMIN, pwd=material[ADMIN], roles=['root'])
                except pymongo.errors.OperationFailure as exc:
                    # A previous run may have been interrupted after the first user was created.
                    if exc.code not in (13, 51003):
                        raise
    admin = client(username=ADMIN, password=material[ADMIN])
    config = admin.admin.command('getCmdLineOpts')['parsed']
    if (
        Path(config['storage']['dbPath']).resolve() != CLUSTER
        or config['net']['bindIp'] != HOST
        or config['security']['authorization'] != 'enabled'
    ):
        raise RuntimeError('Unrecognized MongoDB instance')
    roles = [{'role': 'read', 'db': db} for db, entries in catalog.values()]
    if not admin.admin.command('usersInfo', USER)['users']:
        admin.admin.command('createUser', USER, pwd=material[USER], roles=roles)
    uri = f'mongodb://{USER}:{material[USER]}@{HOST}:{PORT}/?authSource=admin&directConnection=true'
    with pymongo.MongoClient(uri, serverSelectionTimeoutMS=5000) as reader:
        actual = reader.admin.command('connectionStatus')['authInfo']['authenticatedUserRoles']
        if sorted(actual, key=lambda r: r['db']) != sorted(roles, key=lambda r: r['db']):
            raise RuntimeError('Unexpected permissions on the DAB MongoDB reader')
    if not READER.exists():
        with READER.open('x', encoding='ascii') as out:
            out.write(uri + '\n')
    if READER.read_text(encoding='ascii').strip() != uri:
        raise RuntimeError('Unexpected readonly.env content, refusing to overwrite')
    os.environ['DATAFORGE_MONGO_URI'] = uri
    print(f'MongoDB ready on {HOST}:{PORT}', flush=True)
    return admin


def verify_collection(collection, receipt):
    if collection.count_documents({}) != receipt['count']:
        raise RuntimeError(f'Document count mismatch in {collection.full_name}')
    fingerprint = hashlib.sha256()
    for raw in collection.find_raw_batches(sort=[('$natural', 1)], batch_size=1000):
        fingerprint.update(raw)
    if fingerprint.hexdigest() != receipt['bson_sha256']:
        raise RuntimeError(f'BSON content mismatch in {collection.full_name}')
    if collection.index_information().keys() != set(receipt['indexes']):
        raise RuntimeError(f'Index mismatch in {collection.full_name}')


def load_collection(db, name, path, meta, source):
    # Only publish after the entire stream and its official indexes have been verified.
    staging = db.create_collection('_dab_' + secrets.token_hex(10))
    try:
        count = 0
        fingerprint = hashlib.sha256()
        with path.open('rb') as stream:
            batch, size = [], 0
            for doc in bson.decode_file_iter(stream):
                # Some upstream exports lack _id. MongoDB stores that key first.
                if '_id' not in doc:
                    doc['_id'] = bson.ObjectId()
                doc = {'_id': doc['_id'], **doc}
                encoded = bson.encode(doc)
                size += len(encoded)
                fingerprint.update(encoded)
                batch.append(doc)
                count += 1
                if len(batch) >= 1000 or size >= 4 * 1024**2:
                    staging.insert_many(batch)
                    batch, size = [], 0
            if batch:
                staging.insert_many(batch)
        if not count:
            raise RuntimeError(f'Empty dump: {path.name}')
        indexes = ['_id_']
        if meta:
            info = json.loads(meta.read_bytes())
            if info.get('options') or info['collectionName'] != name or info['type'] != 'collection':
                raise RuntimeError(f'Unexpected metadata: {meta.name}')
            for spec in info['indexes']:
                if spec['name'] != '_id_':
                    if set(spec) - {'v', 'key', 'name'}:
                        raise RuntimeError(f'Unexpected index options: {meta.name}')
                    staging.create_index(list(spec['key'].items()), name=spec['name'])
                    indexes.append(spec['name'])
        receipt = dict(source=source, count=count, bson_sha256=fingerprint.hexdigest(), indexes=indexes)
        verify_collection(staging, receipt)
        staging.rename(name, dropTarget=False)
        return receipt
    finally:
        # The private staging namespace belongs to this invocation only.
        if staging.name in db.list_collection_names():
            staging.drop()


def process_dumps(admin, catalog, action, requested):
    from dataforge.datasets import databases
    from dataforge.datasets import official_dab as dab

    names = list(dict.fromkeys(requested)) if requested else list(catalog)
    if set(names) - catalog.keys():
        raise RuntimeError('Expected MongoDB datasets: ' + ', '.join(catalog))
    missing = []
    for dataset in names:
        dbname, entries = catalog[dataset]
        files = {Path(e['path']).name: DATA / e['path'] for e in entries}
        dumps = [f for f in files.values() if f.suffix == '.bson']
        if not dumps:
            raise RuntimeError(f'Missing locked BSON entries for {dataset}')
        if not all(f.is_file() for f in files.values()):
            print(f'{dataset}: waiting for locked BSON files or metadata', flush=True)
            missing.append(dataset)
            continue
        for entry in entries:
            if not dab._verify_file(DATA / entry['path'], entry):
                raise RuntimeError(f"Official file verification failed: {entry['path']}")
        db = admin[dbname]
        cfg = {'type': 'mongodb', 'db_name': dbname}
        for path in dumps:
            name = path.stem
            source = [e for e in entries if Path(e['path']).name in {path.name, name + '.metadata.json'}]
            receipt = HOME / f'{dbname}.{name}.json'
            if name in db.list_collection_names():
                if not receipt.exists():
                    raise RuntimeError(f'No receipt for {dbname}.{name}, refusing to modify existing data')
                record = json.loads(receipt.read_bytes())
                if record['source'] != source:
                    raise RuntimeError(f'Wrong dataset revision for {dbname}.{name}')
                verify_collection(db[name], record)
            elif action == 'restore' and not receipt.exists():
                print(f'{dataset}: restoring {dbname}.{name}', flush=True)
                record = load_collection(db, name, path, files.get(name + '.metadata.json'), source)
                with receipt.open('x', encoding='utf8') as out:
                    json.dump(record, out, indent=2)
            else:
                raise RuntimeError(f'Missing collection {dbname}.{name}')
            visible = databases.schema({'mongo': cfg})['mongo']['collections']
            total = databases.mongo_query(cfg, name, [{'$count': 'n'}])['documents']
            if name not in visible or total != [{'n': record['count']}]:
                raise RuntimeError(f'Reader verification failed: {dbname}.{name}')
            print(f"{dataset}: verified {dbname}.{name} ({record['count']} documents)", flush=True)
    if missing and (requested or action == 'verify'):
        raise RuntimeError('Missing dumps: ' + ', '.join(missing))


def main():
    import msvcrt

    parser = argparse.ArgumentParser(description='Local MongoDB for DataAgentBench')
    parser.add_argument('command', choices=['start', 'stop', 'status', 'restore', 'verify'])
    parser.add_argument('datasets', nargs='*')
    args = parser.parse_args()
    os.environ['DATAFORGE_DATA_DIR'] = str(HOME)
    os.environ['DATAFORGE_OFFICIAL_DATA_DIR'] = str(DATA.parent)
    private_folder()
    with (HOME / 'provision.lock').open('a+b') as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise RuntimeError('MongoDB provisioning is already in progress') from None
        if args.command in ('status', 'stop') and not listening():
            print('MongoDB stopped')
            return
        catalog = specs()
        with start(credentials(), catalog) as admin:
            if args.command == 'stop':
                try:
                    admin.admin.command('shutdown', timeoutSecs=10)
                except pymongo.errors.AutoReconnect:
                    pass
                for _ in range(150):
                    if not listening() and (
                        not (CLUSTER / 'mongod.lock').exists()
                        or (CLUSTER / 'mongod.lock').stat().st_size == 0
                    ):
                        print('MongoDB stopped')
                        return
                    time.sleep(0.2)
                raise RuntimeError('MongoDB shutdown timeout')
            if args.command in ('verify', 'restore'):
                process_dumps(admin, catalog, args.command, args.datasets)


if __name__ == '__main__':
    try:
        main()
    except pymongo.errors.PyMongoError as exc:
        sys.exit(f'MongoDB error: {type(exc).__name__} (code {getattr(exc, "code", None)})')
    except (RuntimeError, OSError, ValueError) as exc:
        sys.exit(str(exc))
