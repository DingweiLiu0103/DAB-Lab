"""One durable FIFO per workspace. The Web process needs only the standard library."""

import base64
import hashlib
import json
import os
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from .architecture import DEFAULTS, default_layers, plan

MAX_BYTES = 16 * 1024**2
LEASE = 20


def clean_name(name):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60 or not name.isprintable():
        raise ValueError('名称应为 1–60 个可打印字符')
    return name.strip()


def decode(encoded, kind):
    if not isinstance(encoded, str) or not encoded:
        raise ValueError('请上传非空文件')
    try:
        data = base64.b64decode(encoded, validate=True)
    except ValueError:
        raise ValueError('文件内容无效') from None
    if len(data) > MAX_BYTES:
        raise ValueError('文件不能超过 16 MiB')
    if kind == 'zip' and not data.startswith(b'PK\x03\x04'):
        raise ValueError('请上传按类别分目录的 ZIP')
    if kind == 'csv':
        try:
            data.decode('utf-8-sig')
        except UnicodeError:
            raise ValueError('表格须使用 UTF-8 编码') from None
    return data


def validate(body):
    if set(body) - {'name', 'algorithm', 'device', 'epochs', 'lr', 'source', 'data', 'dataset_id', 'layers'}:
        raise ValueError('未知训练参数')
    name = clean_name(body.get('name'))
    algorithm = body.get('algorithm')
    if not isinstance(algorithm, str) or algorithm not in DEFAULTS:
        raise ValueError('不支持的训练算法')
    if body.get('device') not in ('cpu', 'cuda'):
        raise ValueError('请选择 CPU 或 GPU')
    if type(body.get('epochs')) is not int or not 1 <= body['epochs'] <= 100:
        raise ValueError('训练轮数应为 1–100 的整数')
    if type(body.get('lr')) not in (float, int) or not 0.0001 <= body['lr'] <= 0.1:
        raise ValueError('学习率应在 0.0001–0.1 之间')
    config = dict(body, name=name)
    config.setdefault('layers', default_layers(algorithm))
    # Only the isolated trainer decodes files. Check the lower bound here, then the exact sizes there.
    plan(algorithm, config['layers'], 4 if body.get('source') == 'sample' else None, 2)
    encoded = config.pop('data', None)
    data = None
    if body.get('source') == 'dataset':
        if encoded is not None or not isinstance(body.get('dataset_id'), str):
            raise ValueError('请选择已保存的数据集')
    elif 'dataset_id' in body:
        raise ValueError('数据来源不匹配')
    elif body.get('source') == 'upload':
        data = decode(encoded, 'zip' if algorithm == 'cnn' else 'csv')
        config['sha256'] = hashlib.sha256(data).hexdigest()
    elif body.get('source') != 'sample' or encoded is not None:
        raise ValueError('请选择内置样例或上传非空文件')
    return config, data


class Queue:
    def __init__(self, root):
        root = Path(root)
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = root / 'jobs.sqlite'
        with self.open() as db:
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS worker (
                    id INTEGER PRIMARY KEY CHECK(id=1), token TEXT, seen REAL, info TEXT);
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, created REAL, started REAL, finished REAL,
                    config TEXT, status TEXT, message TEXT DEFAULT '', metrics TEXT DEFAULT '[]',
                    input BLOB, artifact BLOB);
                CREATE TABLE IF NOT EXISTS datasets (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL,
                    created REAL NOT NULL, sha256 TEXT NOT NULL, data BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS scheduler (
                    id INTEGER PRIMARY KEY CHECK(id=1), paused INTEGER NOT NULL DEFAULT 0);
                INSERT OR IGNORE INTO scheduler(id) VALUES(1);
            """)
            # Older preview jobs belong to the workspace administrator (empty owner).
            columns = {row['name'] for row in db.execute('PRAGMA table_info(jobs)')}
            if 'owner' not in columns:
                db.execute("ALTER TABLE jobs ADD COLUMN owner TEXT NOT NULL DEFAULT ''")
            if 'priority' not in columns:
                db.execute('ALTER TABLE jobs ADD COLUMN priority INTEGER NOT NULL DEFAULT 0')
            if 'validation' not in columns:
                db.execute('ALTER TABLE jobs ADD COLUMN validation TEXT')

    @contextmanager
    def open(self, write=False):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            if write:
                db.execute('BEGIN IMMEDIATE')
            yield db

    @staticmethod
    def online(db):
        row = db.execute('SELECT info FROM worker WHERE seen > ?', (time.time() - LEASE,)).fetchone()
        return json.loads(row[0]) if row else None

    def state(self, owner='', detail_id=None):
        # An empty scope is reserved for the administrator. Never take it from a request body.
        with self.open() as db:
            db.execute('BEGIN')
            waiting = [
                r[0]
                for r in db.execute("SELECT id FROM jobs WHERE status='queued' ORDER BY priority DESC, rowid")
            ]
            paused = bool(db.execute('SELECT paused FROM scheduler').fetchone()[0])
            jobs = [
                dict(
                    row,
                    config=json.loads(row['config']),
                    metrics=json.loads(row['metrics']),
                    position=waiting.index(row['id']) + 1 if row['status'] == 'queued' else None,
                    validation=json.loads(row['validation']) if row['validation'] else None,
                )
                for row in db.execute(
                    'SELECT id, owner, created, started, finished, config, status, message, metrics, '
                    'length(artifact) AS size, CASE WHEN id=? THEN validation END AS validation '
                    "FROM jobs WHERE (?='' OR owner=?) ORDER BY rowid DESC",
                    (detail_id, owner, owner),
                )
            ]
            datasets = [
                dict(row)
                for row in db.execute(
                    'SELECT id, owner, name, kind, created, sha256, length(data) AS size '
                    "FROM datasets WHERE (?='' OR owner=?) ORDER BY rowid DESC",
                    (owner, owner),
                )
            ]
            return dict(
                worker=self.online(db),
                jobs=jobs,
                datasets=datasets,
                paused=paused,
                waiting=len(waiting),
                running=bool(db.execute("SELECT 1 FROM jobs WHERE status='running'").fetchone()),
            )

    def save_dataset(self, body, owner=''):
        name = clean_name(body.get('name'))
        kind = body.get('kind')
        if kind not in ('csv', 'zip') or set(body) - {'name', 'kind', 'data'}:
            raise ValueError('请选择 CSV 或 ZIP 数据集')
        data = decode(body.get('data'), kind)
        digest = hashlib.sha256(data).hexdigest()
        ident = uuid.uuid4().hex
        with self.open(True) as db:
            if db.execute(
                "SELECT 1 FROM datasets WHERE owner=? AND (name=? OR sha256=?)", (owner, name, digest)
            ).fetchone():
                raise ValueError('已保存同名或相同内容的数据集，请检查数据集列表')
            if db.execute('SELECT count(*) FROM datasets').fetchone()[0] >= 20:
                raise ValueError('工作区最多保存 20 个训练数据集')
            db.execute(
                'INSERT INTO datasets VALUES(?,?,?,?,?,?,?)',
                (ident, owner, name, kind, time.time(), digest, data),
            )
        return {'id': ident}

    def submit(self, body, owner=''):
        config, data = validate(body)
        ident = uuid.uuid4().hex
        with self.open(True) as db:
            worker = self.online(db)
            if not worker:
                raise ValueError('训练服务离线，请检查 trainer 容器')
            if config['layers'] != DEFAULTS[config['algorithm']] and not worker.get('custom_layers'):
                raise ValueError('请先将训练服务升级到支持自定义网络结构的版本')
            if not worker.get('branches') and any(
                'source' in layer or layer['type'] == 'merge' for layer in config['layers']
            ):
                raise ValueError('请先将训练服务升级到支持分支连接的版本')
            if config['device'] == 'cuda' and not worker.get('gpu'):
                raise ValueError('当前训练服务没有可用的 CUDA 设备')
            if config['source'] == 'dataset':
                dataset = db.execute(
                    "SELECT * FROM datasets WHERE id=? AND (?='' OR owner=?)",
                    (config['dataset_id'], owner, owner),
                ).fetchone()
                if not dataset or (dataset['kind'] == 'zip') != (config['algorithm'] == 'cnn'):
                    raise ValueError('数据集不存在或与当前算法不匹配')
                data = dataset['data']
                config.update(dataset_name=dataset['name'], sha256=dataset['sha256'])
            if db.execute('SELECT count(*) FROM jobs').fetchone()[0] >= 50:
                raise ValueError('已达 50 条记录，请先下载模型并删除旧记录')
            if db.execute("SELECT count(*) FROM jobs WHERE finished IS NULL").fetchone()[0] >= 5:
                raise ValueError('最多同时保留 5 个待处理任务')
            db.execute(
                "INSERT INTO jobs(id,created,config,status,input,owner) VALUES(?,?,?,'queued',?,?)",
                (ident, time.time(), json.dumps(config), data, owner),
            )
        return {'id': ident}

    def schedule(self, body):
        with self.open(True) as db:
            if body.get('action') in ('pause', 'resume'):
                db.execute('UPDATE scheduler SET paused=?', (body['action'] == 'pause',))
            elif body.get('action') == 'first' and isinstance(body.get('id'), str):
                if not db.execute(
                    "UPDATE jobs SET priority=(SELECT MAX(priority)+1 FROM jobs) WHERE id=? AND status='queued'",
                    (body['id'],),
                ).rowcount:
                    raise ValueError('只能调整排队中的任务')
            else:
                raise ValueError('未知调度操作')
        return {'ok': True}

    def change(self, ident, action, owner=''):
        if not isinstance(ident, str):
            raise ValueError('请选择训练任务')
        with self.open(True) as db:
            if action == 'cancel':
                changed = db.execute(
                    "UPDATE jobs SET status='cancelled',finished=?,input=NULL "
                    "WHERE id=? AND status IN ('queued','running') AND (?='' OR owner=?)",
                    (time.time(), ident, owner, owner),
                )
            elif action == 'delete':
                changed = db.execute(
                    "DELETE FROM jobs WHERE id=? AND finished IS NOT NULL AND (?='' OR owner=?)",
                    (ident, owner, owner),
                )
            elif action == 'remove-dataset':
                changed = db.execute(
                    "DELETE FROM datasets WHERE id=? AND (?='' OR owner=?)", (ident, owner, owner)
                )
            else:
                raise ValueError('未知操作')
            if not changed.rowcount:
                raise ValueError('记录不存在或状态已改变，请刷新')
        return {'ok': True}

    def artifact(self, ident, owner=''):
        with self.open() as db:
            row = db.execute(
                "SELECT artifact FROM jobs WHERE id=? AND status='done' AND (?='' OR owner=?)",
                (ident, owner, owner),
            ).fetchone()
            if not row:
                raise ValueError('模型尚不可下载')
            return row[0]

    def heartbeat(self, token, info):
        with self.open(True) as db:
            row = db.execute('SELECT token FROM worker').fetchone()
            if not row or row[0] != token:
                if self.online(db):
                    raise RuntimeError('此工作区已有训练进程')
                db.execute(
                    "UPDATE jobs SET status='failed',finished=?,message='训练服务中断，请重新提交',"
                    "input=NULL WHERE status='running'",
                    (time.time(),),
                )
            db.execute(
                'INSERT OR REPLACE INTO worker VALUES(1,?,?,?)', (token, time.time(), json.dumps(info))
            )

    def claim(self, token):
        with self.open(True) as db:
            if not db.execute(
                'SELECT 1 FROM worker WHERE token=? AND seen>?', (token, time.time() - LEASE)
            ).fetchone():
                raise RuntimeError('训练进程已失去队列所有权')
            if db.execute('SELECT paused FROM scheduler').fetchone()[0]:
                return
            row = db.execute(
                "SELECT id FROM jobs WHERE status='queued' ORDER BY priority DESC,rowid LIMIT 1"
            ).fetchone()
            if row:
                db.execute("UPDATE jobs SET status='running',started=? WHERE id=?", (time.time(), row[0]))
                return row[0]

    def inputs(self, ident):
        with self.open() as db:
            row = db.execute(
                "SELECT config,input FROM jobs WHERE id=? AND status='running'", (ident,)
            ).fetchone()
            if row:
                return json.loads(row[0]), row[1]

    def running(self, ident):
        with self.open() as db:
            return bool(db.execute("SELECT 1 FROM jobs WHERE id=? AND status='running'", (ident,)).fetchone())

    def progress(self, ident, metrics):
        with self.open(True) as db:
            db.execute(
                "UPDATE jobs SET metrics=? WHERE id=? AND status='running'",
                (json.dumps(metrics, allow_nan=False), ident),
            )

    def finish(self, ident, message, artifact=None, validation=None):
        with self.open(True) as db:
            db.execute(
                "UPDATE jobs SET status=?,finished=?,message=?,input=NULL,artifact=?,validation=? "
                "WHERE id=? AND status='running'",
                (
                    'done' if artifact else 'failed',
                    time.time(),
                    message,
                    artifact,
                    json.dumps(validation) if validation else None,
                    ident,
                ),
            )


def configured():
    return Queue(os.environ['DAB_TRAINING_DIR']) if os.getenv('DAB_TRAINING_DIR') else None
