"""Offline drill for stopped exports. No discovery, network, service startup or volume writes."""

import argparse
import hashlib
import json
import re
import secrets
import shutil
import sqlite3
import tempfile
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from dataforge.platform import migrate


def require(ok):
    if not ok:
        raise ValueError('备份集缺失、已过期、未冻结或与凭据批次不符。请在独立目录重新核对。')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def inventory(root):
    result = {}
    for path in sorted(root.rglob('*')):
        require(not path.is_symlink() and not path.is_junction())
        key = path.relative_to(root).as_posix()
        if path.is_dir():
            result[key] = None
        else:
            require(path.is_file() and path.stat().st_nlink == 1)
            require(
                path.name not in ('models.key', 'setup-code.txt', '.env')
                and not path.name.endswith(('-wal', '-shm', '-journal'))
            )
            result[key] = digest(path)
    return result


def _paths(source, keys, target, vault):
    paths = [source, keys, target, vault]
    for path in paths:
        require(not path.is_symlink() and not path.is_junction())
    for i, path in enumerate(paths):
        for other in paths[i + 1 :]:
            require(
                not path.resolve().is_relative_to(other.resolve())
                and not other.resolve().is_relative_to(path.resolve())
            )
    require(source.is_dir() and keys.is_dir() and not target.exists() and not vault.exists())
    require(target.parent.is_dir() and vault.parent.is_dir())
    key = keys / 'models.key'
    require(key.is_file() and not key.is_symlink() and key.stat().st_size == 44)
    Fernet(key.read_bytes())
    return key


def _json(path):
    require(path.is_file() and path.stat().st_size <= 16 * 1024 * 1024)
    return json.loads(path.read_bytes())


def _copy(root, stage, items):
    for name, value in items.items():
        if value is None:
            (stage / name).mkdir(mode=0o700)
        else:
            shutil.copyfile(root / name, stage / name)
            (stage / name).chmod(0o600)
    require(inventory(stage) == items)


def _objects(root, db, tables, enabled):
    wanted = {}
    if 'asset_receipts' in tables:
        for (raw,) in db.execute('SELECT evidence FROM asset_receipts'):
            entry = json.loads(raw)
            if entry.get('kind') != 'gcs':
                continue
            items = entry['database']['objects']
            require(items)
            for item in items:
                key = item['name_hash'] + '/' + item['generation']
                require(re.fullmatch('[a-f0-9]{64}/[1-9][0-9]{0,19}', key))
                value = (item['sha256'], item['size'])
                require(wanted.setdefault(key, value) == value)
    if enabled:
        expiry = _json(root / 'expires.json')
        require(set(expiry) == set(wanted))
        for name, (sha, size) in wanted.items():
            file = root / name
            require(type(expiry[name]) is int and expiry[name] > time.time())
            require(file.is_file() and file.stat().st_size == size and digest(file) == sha)
    else:
        require(not wanted)
    return len(wanted)


def _etl(root, db, training, restoring):
    etl = root / 'etl'
    require(
        (etl / 'landing').is_dir()
        and (etl / 'metadata.dump').is_file()
        and (etl / 'metadata.dump').stat().st_size
    )
    flows = _json(etl / 'workflows.json')
    schedules = _json(etl / 'schedules.json')
    require(isinstance(flows, list) and isinstance(schedules, list))
    versions = {(f['code'], f['version']) for f in flows}
    require(all(s['state'] == 'OFFLINE' and s['code'] in {v[0] for v in versions} for s in schedules))
    bindings = list(db.execute('SELECT origin,code,ident,record FROM etl_bindings ORDER BY ident'))
    for _, code, _, record in bindings:
        item = json.loads(record)
        if 'version' in item:
            require((code, item['version']) in versions)
    if not restoring:
        (root / 'bindings.json').write_text(json.dumps(bindings), encoding='utf8')
    else:
        require(_json(root / 'bindings.json') == [list(row) for row in bindings])
    digests = set()
    for rowid, sha in db.execute('SELECT rowid,sha256 FROM etl_snapshots'):
        total = hashlib.sha256()
        with db.blobopen('etl_snapshots', 'data', rowid, readonly=True) as blob:
            while block := blob.read(1024 * 1024):
                total.update(block)
        require(total.hexdigest() == sha)
        digests.add(sha)
    links = Counter()
    suspended = missing = 0
    with (root / 'batches.jsonl').open('r' if restoring else 'x', encoding='utf8') as stream:
        for key, raw in db.execute('SELECT id,record FROM etl_runs ORDER BY id').fetchall():
            run = json.loads(raw)
            require(run['id'] == key)
            if restoring:
                require(json.loads(stream.readline()) == run)
            else:
                stream.write(json.dumps(run) + '\n')
            if run['state'] == 'ready':
                require(run['sha256'] in digests)
                links[run['sha256']] += 1
                if run.get('dataset_id'):
                    row = training.execute(
                        'SELECT sha256 FROM datasets WHERE id=?', (run['dataset_id'],)
                    ).fetchone()
                    missing += int(row is None)
                    if row:
                        require(row[0] == run['sha256'])
                if run.get('scenario_id'):
                    missing += int(
                        not db.execute(
                            "SELECT 1 FROM objects WHERE kind='scenarios' AND id=?", (run['scenario_id'],)
                        ).fetchone()
                    )
            elif run['state'] in ('pending', 'running', 'stopping', 'unknown', 'paused', 'invalid'):
                suspended += 1
                if restoring:
                    db.execute(
                        "UPDATE etl_runs SET record=json_set(record,'$.suspended',json('true')) WHERE id=?",
                        (key,),
                    )
        if restoring:
            require(not stream.read())
    return dict(shared=sum(v > 1 for v in links.values()), missing_links=missing, suspended=suspended)


def _check(root, restoring, key):
    cfg = _json(root / 'services.json')
    ports = cfg.pop('ports', {})
    require(isinstance(ports, dict) and set(ports) <= {'web', 'canvas', 'training'})
    require(all(type(p) is int and 1 <= p <= 65535 for p in ports.values()))
    require(
        set(cfg) == {'release', 'objects', 'etl'} and re.fullmatch('[a-zA-Z0-9._-]{1,100}', cfg['release'])
    )
    snapshots = root / 'snapshots'
    count = 0
    if snapshots.exists():
        require(snapshots.is_dir())
        for asset in snapshots.iterdir():
            require(asset.is_file() and asset.name == digest(asset))
            count += 1
    require(type(cfg['objects']) is bool and type(cfg['etl']) is bool)
    for k in ('objects', 'etl'):
        require((root / k).is_dir() == cfg[k])
    workspace = root / 'workspace' / 'state.sqlite'
    jobs = root / 'training' / 'jobs.sqlite'
    require(workspace.is_file() and jobs.is_file())
    with closing(sqlite3.connect(workspace)) as db, closing(sqlite3.connect(jobs)) as q, db, q:
        for conn in (db, q):
            conn.execute('PRAGMA trusted_schema=OFF')
            require(conn.execute('PRAGMA integrity_check').fetchall() == [('ok',)])
        marker = migrate._marker(db, workspace=True)
        require(marker and marker.phase == 'complete' and marker == migrate._marker(q))
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        cipher = Fernet(key.read_bytes())
        for (raw,) in db.execute("SELECT payload FROM objects WHERE kind='models'"):
            secret = json.loads(raw).get('secret')
            if secret:
                require(secret.startswith('fernet:v1:'))
                try:
                    cipher.decrypt(secret.removeprefix('fernet:v1:').encode())
                except InvalidToken:
                    raise ValueError('密钥卷不匹配。') from None
        report = dict(objects=_objects(root / 'objects', db, tables, cfg['objects']), snapshots=count)
        if cfg['etl']:
            report.update(_etl(root, db, q, restoring))
        elif 'etl_runs' in tables:
            require(not db.execute('SELECT 1 FROM etl_runs LIMIT 1').fetchone())
            require(not db.execute('SELECT 1 FROM etl_bindings LIMIT 1').fetchone())
        if restoring:
            actions = {
                'compute_nodes': 'UPDATE compute_nodes SET secret=NULL',
                'cpu_jobs': "UPDATE cpu_jobs SET status='cancelled' WHERE status IN ('running','queued')",
                'cpu_attempts': "UPDATE cpu_attempts SET status='cancelled' WHERE status='running'",
                'etl_releases': 'DELETE FROM etl_releases',
                'project_credentials': 'DELETE FROM project_credentials',
                'http_checkpoints': 'DELETE FROM http_checkpoints',
                'endpoint_probes': 'DELETE FROM endpoint_probes',
                'private_rollout': 'DELETE FROM private_rollout',
                'sft_runs': """UPDATE sft_runs SET
                    status=CASE WHEN status='completed' THEN status ELSE 'cancelled' END,
                    details=json_remove(details,'$.service'),token=NULL,revision=lower(hex(randomblob(16)))
                    WHERE status IN ('queued','running','cancelling') OR json_type(details,'$.service') IS NOT NULL""",
            }
            for table, sql in actions.items():
                if table in tables:
                    db.execute(sql)
            if q.execute("SELECT 1 FROM sqlite_schema WHERE name='project_endpoints'").fetchone():
                q.execute("UPDATE project_endpoints SET active=NULL,previous=NULL,generation=generation+1")
            q.execute('DELETE FROM worker')
            q.execute('DELETE FROM previews')
            if q.execute("SELECT 1 FROM sqlite_schema WHERE name='serving_receipts'").fetchone():
                q.execute('DELETE FROM serving_receipts')
            q.execute('UPDATE scheduler SET paused=1')
        return report


def _write(path, value):
    path.write_text(json.dumps(value, sort_keys=True), encoding='utf8')
    path.chmod(0o600)


def capture(source, keys, target, vault):
    key = _paths(source, keys, target, vault)
    before = inventory(source)
    allowed = {'workspace', 'training', 'services.json', 'objects', 'etl', 'snapshots'}
    require({p.name for p in source.iterdir()} <= allowed)
    ident = secrets.token_hex(16)
    start = int(time.time())
    with (
        tempfile.TemporaryDirectory(dir=target.parent) as tmp,
        tempfile.TemporaryDirectory(dir=vault.parent) as safe,
    ):
        stage = Path(tmp)
        _copy(source, stage, before)
        original = digest(key)
        report = _check(stage, False, key)
        require(inventory(source) == before)
        manifest = stage / 'manifest.json'
        _write(manifest, dict(id=ident, created=start, files=inventory(stage)))
        copied = Path(safe) / 'models.key'
        shutil.copyfile(key, copied)
        copied.chmod(0o600)
        require(original == digest(copied))
        _write(Path(safe) / 'receipt.json', dict(manifest=digest(manifest), key=original))
        Path(safe).rename(vault)
        stage.rename(target)
    return dict(id=ident, created=start, **report)


def restore(source, keys, target, vault, *, max_age):
    start = time.monotonic()
    key = _paths(source, keys, target, vault)
    items = inventory(source)
    require(not (keys / 'receipt.json').is_symlink())
    receipt = _json(keys / 'receipt.json')
    require(receipt == dict(manifest=items.pop('manifest.json', None), key=digest(key)))
    manifest = _json(source / 'manifest.json')
    age = time.time() - manifest['created']
    require(0 <= age <= max_age and manifest['files'] == items)
    with (
        tempfile.TemporaryDirectory(dir=target.parent) as tmp,
        tempfile.TemporaryDirectory(dir=vault.parent) as safe,
    ):
        stage = Path(tmp)
        _copy(source, stage, items)
        report = _check(stage, True, key)
        copied = Path(safe) / 'models.key'
        shutil.copyfile(key, copied)
        copied.chmod(0o600)
        require(digest(copied) == receipt['key'])
        Path(safe).rename(vault)
        stage.rename(target)
    return dict(id=manifest['id'], age=age, seconds=time.monotonic() - start, **report)


def main():
    parser = argparse.ArgumentParser(description='只处理已停机、分离密钥的离线导出副本')
    parser.add_argument('action', choices=['capture', 'restore'])
    for name in ('source', 'keys', 'target', 'vault'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--max-age', type=int, default=86400)
    args = parser.parse_args()
    try:
        paths = args.source, args.keys, args.target, args.vault
        result = capture(*paths) if args.action == 'capture' else restore(*paths, max_age=args.max_age)
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, migrate.Refused):
        raise SystemExit('未完成。请检查卷、冻结状态、备份时限、密钥及对象版本。') from None
    print(json.dumps(result))


if __name__ == '__main__':
    main()
