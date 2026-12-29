"""One durable FIFO per workspace. The Web process needs only the standard library."""

import base64
import hashlib
import json
import re
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from dataforge import env as runtime_env

from . import assessments, automl, checks, comparison, environments, project_jobs, recipes, resources
from .architecture import DEFAULTS, EXTRA_ACTIVATIONS, default_layers, plan
from .catalog import CATALOG, parameters, partition

MAX_BYTES = 16 * 1024**2
LEASE = 20
WORKSPACE = {'active': 5, 'jobs': 50, 'datasets': 20}
LIMIT_NAMES = {'active': '未结束任务', 'jobs': '训练记录', 'datasets': '训练数据集'}


def usage(db, owner):
    jobs, active = db.execute(
        "SELECT count(*), count(*)-count(finished) FROM jobs WHERE ?='' OR owner=?", (owner, owner)
    ).fetchone()
    datasets = db.execute("SELECT count(*) FROM datasets WHERE ?='' OR owner=?", (owner, owner)).fetchone()[0]
    return dict(active=active, jobs=jobs, datasets=datasets)


def member_limits(db):
    return dict(db.execute('SELECT active,jobs,datasets FROM member_limits WHERE id=1').fetchone())


def capacity(db, owner, *resources, count=1):
    def consumed(scope):
        used = usage(db, scope)
        jobs, active = db.execute(
            "SELECT count(*),count(*)-count(finished) FROM project_jobs WHERE status!='removed' AND (?='' OR owner=?)",
            (scope, scope),
        ).fetchone()
        used['jobs'] += jobs
        used['active'] += active
        return used

    if owner:
        used, limits = consumed(owner), member_limits(db)
        for key in resources:
            if used[key] + count > limits[key]:
                raise ValueError(f'已达成员{LIMIT_NAMES[key]}上限（{limits[key]}），请先释放容量或联系管理员')
    total = consumed('')
    for key in resources:
        if total[key] + count > WORKSPACE[key]:
            raise ValueError(f'已达工作区{LIMIT_NAMES[key]}上限（{WORKSPACE[key]}），请先释放容量')


def check_capabilities(worker, config):
    if not worker.get('extended_layers') and any(
        layer['type'] not in ('dense', 'conv', 'pool', 'merge')
        or layer.get('activation') in EXTRA_ACTIVATIONS
        for layer in config.get('layers', [])
    ):
        raise ValueError('请先升级训练服务以支持新增网络组件')
    if 'control' in config and not worker.get('epoch_control'):
        raise ValueError('请先升级训练服务以支持断点续训')
    if 'workbench' in config and not worker.get('workbench'):
        raise ValueError('请先升级训练服务以支持工作台处理方案')
    if 'preprocessing' in config and not worker.get('mixed_tables'):
        raise ValueError('请先升级训练服务以支持混合表格')
    if 'split' in config and not worker.get('custom_split'):
        raise ValueError('请先升级训练服务以支持自定义验证集划分')
    if config.get('split', {}).get('folds') and not worker.get('cross_validation'):
        raise ValueError('请先升级训练服务以支持交叉验证')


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
    algorithm = body.get('algorithm')
    if not isinstance(algorithm, str) or algorithm not in CATALOG:
        raise ValueError('不支持的训练算法')
    spec = CATALOG[algorithm]
    fields = {'name', 'algorithm', 'device', 'source', 'data', 'dataset_id', 'split', 'resources'}
    if spec['sample'] == spec['task'] and body.get('source') in ('upload', 'dataset'):
        fields.add('preprocessing')
    if 'preprocessing' in body and body['preprocessing'] != 'mixed':
        raise ValueError('不支持的特征处理方式')
    if spec['params']:
        fields.add('params')
    if algorithm in DEFAULTS:
        fields.add('layers')
    if spec['engine'] == 'torch':
        fields.update(('epochs', 'lr'))
        if spec['sample'] == spec['task'] and spec['task'] in recipes.SUPERVISED:
            fields.add('control')
    if set(body) - fields:
        raise ValueError('未知训练参数')
    config = dict(body, name=clean_name(body.get('name')))
    if 'split' in body:
        config['split'] = partition(algorithm, body['split'])
    if body.get('device') not in ('cpu', 'cuda'):
        raise ValueError('请选择 CPU 或 GPU')
    if 'resources' in config:
        resources.validate(config['resources'], resources.uses_gpu(config))
    if spec['engine'] == 'torch':
        if type(body.get('epochs')) is not int or not 1 <= body['epochs'] <= 100:
            raise ValueError('训练轮数应为 1–100 的整数')
        if type(body.get('lr')) not in (float, int) or not 0.0001 <= body['lr'] <= 0.1:
            raise ValueError('学习率应在 0.0001–0.1 之间')
        if 'control' in body:
            control = body['control']
            if (
                not isinstance(control, dict)
                or set(control) != {'patience', 'step'}
                or any(type(v) is not int or not 1 <= v <= 100 for v in control.values())
            ):
                raise ValueError('早停耐心和学习率减半间隔须为 1–100 的整数')
            if body.get('source') == 'upload' or config.get('split', {}).get('folds'):
                raise ValueError('断点训练限内置样例或已保存数据集，请关闭交叉验证')
    elif config['device'] != 'cpu':
        raise ValueError('此算法仅支持 CPU 训练')
    if algorithm in DEFAULTS:
        config.setdefault('layers', default_layers(algorithm))
        plan(algorithm, config['layers'], 4 if body.get('source') == 'sample' else None, 2)
    if spec['params']:
        config['params'] = parameters(algorithm, body.get('params', {}))
    encoded = config.pop('data', None)
    data = None
    if body.get('source') == 'dataset':
        if encoded is not None or not isinstance(body.get('dataset_id'), str):
            raise ValueError('请选择已保存的数据集')
    elif 'dataset_id' in body:
        raise ValueError('数据来源不匹配')
    elif body.get('source') == 'upload':
        data = decode(encoded, spec['kind'])
        config['sha256'] = hashlib.sha256(data).hexdigest()
    elif body.get('source') != 'sample' or encoded is not None:
        raise ValueError('请选择内置样例或上传非空文件')
    return config, data


def training_plan(body):
    """Create comparable jobs with shared inputs, while keeping algorithm-specific defaults."""
    if 'automl' in body:
        config, data = automl.request(body, validate)
        return [config], data
    payload = dict(body)
    alternatives = payload.pop('alternatives', [])
    if not isinstance(alternatives, list) or len(alternatives) > 2:
        raise ValueError('每批最多追加两个不同的候选算法')
    primary, data = validate(payload)
    if 'control' in primary and alternatives:
        raise ValueError('断点训练仅支持单个模型')
    plan = [primary]
    base = CATALOG[primary['algorithm']]
    for key in alternatives:
        if not isinstance(key, str) or key not in CATALOG or any(c['algorithm'] == key for c in plan):
            raise ValueError('候选算法不存在或重复')
        spec = CATALOG[key]
        if spec['task'] != base['task'] or spec['sample'] != base['sample']:
            raise ValueError('同批算法必须使用相同的任务与输入类型')
        suffix = ' · ' + spec['name']
        item = {
            k: v
            for k, v in payload.items()
            if k in ('device', 'source', 'data', 'dataset_id', 'split', 'preprocessing', 'resources')
        }
        item.update(name=primary['name'][: 60 - len(suffix)] + suffix, algorithm=key)
        if spec['engine'] == 'torch':
            item.update(epochs=primary.get('epochs', 10), lr=spec['lr'])
        if spec['task'] == 'reduction':
            params = primary['params']
            dimension = params.get('n_components') or params.get('latent')
            item['params'] = {'latent' if key == 'autoencoder' else 'n_components': dimension}
        candidate, _ = validate(item)
        plan.append(candidate)
    return plan, data


def submission_plan(payload):
    if 'retry_from' in payload:
        key = payload['retry_from']
        if (
            set(payload) != {'retry_from'}
            or not isinstance(key, str)
            or not re.fullmatch('[a-f0-9]{32}', key)
        ):
            raise ValueError('重新训练仅接受失败任务编号')
        return [payload], None
    if 'reproduce' in payload:
        key = payload['reproduce']
        if set(payload) != {'reproduce'} or not isinstance(key, str) or not re.fullmatch('[a-f0-9]{64}', key):
            raise ValueError('复现仅接受已保留的模型版本编号')
        return [payload], None
    if 'resume_from' in payload:
        key = payload['resume_from']
        if (
            set(payload) != {'resume_from'}
            or not isinstance(key, str)
            or not re.fullmatch('[a-f0-9]{32}', key)
        ):
            raise ValueError('续训仅接受原任务编号')
        return [payload], None
    return training_plan(payload)


def submission_digest(configs):
    # Uploads already include their content hash. Saved dataset IDs are immutable.
    snapshot = configs if len(configs) > 1 else configs[0]
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()


def check_worker(worker, config):
    automl.verify_worker(worker, config)
    resources.check(config, worker.get('resource_limits'))
    algorithm = config['algorithm']
    if algorithm not in DEFAULTS and algorithm not in worker.get('algorithms', []):
        raise ValueError('当前训练服务不支持此算法，请先升级训练镜像')
    check_capabilities(worker, config)
    if config.get('layers') != DEFAULTS.get(algorithm) and not worker.get('custom_layers'):
        raise ValueError('请先将训练服务升级到支持自定义网络结构的版本')
    if not worker.get('branches') and any(
        'source' in layer or layer['type'] == 'merge' for layer in config.get('layers', [])
    ):
        raise ValueError('请先将训练服务升级到支持分支连接的版本')
    if config['device'] == 'cuda' and not worker.get('gpu'):
        raise ValueError('当前训练服务没有可用的 CUDA 设备')


def public_dataset(row):
    result = dict(row)
    lineage = result.pop('lineage')
    if lineage:
        result['workbench'] = json.loads(lineage)
    return result


def inherit_dataset(config, primary):
    config.update(dataset_name=primary['dataset_name'], sha256=primary['sha256'])
    if 'workbench' not in primary:
        return
    lineage = primary['workbench']
    task = lineage['plan']['task']
    spec = CATALOG[config['algorithm']]
    if spec['sample'] != spec['task'] or task != (
        spec['task'] if spec['task'] in recipes.SUPERVISED else 'unsupervised'
    ):
        raise ValueError('处理后的目标列与任务类型不匹配，请在数据工作台重新配置')
    if lineage['plan'].get('group') and config.get('split', {}).get('method') == 'tail':
        raise ValueError('请使用分组随机划分，不能按行顺序拆开同组样本')
    config.update(workbench=lineage, preprocessing='mixed')


class Queue:
    def __init__(self, root):
        root = Path(root)
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = root / 'jobs.sqlite'
        with self.open() as db:
            db.executescript(
                """
                BEGIN IMMEDIATE;
                """
                + checks.SCHEMA
                + assessments.SCHEMA
                + project_jobs.SCHEMA
                + """
                CREATE TABLE IF NOT EXISTS retained_models (
                    id TEXT PRIMARY KEY,project TEXT NOT NULL,job TEXT NOT NULL,owner TEXT NOT NULL,
                    source TEXT,created REAL NOT NULL,config TEXT NOT NULL,proof TEXT NOT NULL,artifact BLOB NOT NULL,
                    UNIQUE(project,job));
                CREATE INDEX IF NOT EXISTS retained_job ON retained_models(job);
                CREATE TABLE IF NOT EXISTS training_usage (
                    job TEXT NOT NULL,started REAL NOT NULL,cpu_seconds REAL,gpu_seconds REAL,
                    PRIMARY KEY(job,started));
                CREATE TABLE IF NOT EXISTS training_checkpoints (
                    job TEXT PRIMARY KEY, epoch INTEGER NOT NULL, state BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS member_limits (
                    id INTEGER PRIMARY KEY CHECK(id=1), active INTEGER, jobs INTEGER, datasets INTEGER);
                INSERT OR IGNORE INTO member_limits VALUES(1,3,20,8);
                CREATE TABLE IF NOT EXISTS worker (
                    id INTEGER PRIMARY KEY CHECK(id=1), token TEXT, seen REAL, info TEXT);
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, created REAL, started REAL, finished REAL,
                    config TEXT, status TEXT, message TEXT DEFAULT '', metrics TEXT DEFAULT '[]',
                    input BLOB, artifact BLOB);
                CREATE TABLE IF NOT EXISTS submissions (
                    owner TEXT NOT NULL, submission_id TEXT NOT NULL, digest TEXT NOT NULL,
                    job_id TEXT NOT NULL, PRIMARY KEY(owner, submission_id));
                CREATE TABLE IF NOT EXISTS dataset_receipts(
                    owner TEXT NOT NULL, submission TEXT NOT NULL, digest TEXT NOT NULL, dataset TEXT NOT NULL,
                    PRIMARY KEY(owner,submission));
                CREATE TABLE IF NOT EXISTS datasets (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL,
                    created REAL NOT NULL, sha256 TEXT NOT NULL, data BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS dataset_plans (
                    dataset_id TEXT PRIMARY KEY, lineage TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS scheduler (
                    id INTEGER PRIMARY KEY CHECK(id=1), paused INTEGER NOT NULL DEFAULT 0);
                INSERT OR IGNORE INTO scheduler(id) VALUES(1);
            """
            )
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
                    'EXISTS(SELECT 1 FROM retained_models WHERE job=jobs.id) AS retained, '
                    "CASE WHEN status='failed' THEN (SELECT epoch FROM training_checkpoints WHERE job=jobs.id) END AS checkpoint, "
                    'length(artifact) AS size, CASE WHEN id=? THEN validation END AS validation '
                    "FROM jobs WHERE (?='' OR owner=?) ORDER BY rowid DESC",
                    (detail_id, owner, owner),
                )
            ]
            datasets = [
                public_dataset(row)
                for row in db.execute(
                    'SELECT id, owner, name, kind, created, sha256, length(data) AS size, lineage '
                    "FROM datasets d LEFT JOIN dataset_plans p ON p.dataset_id=d.id "
                    "WHERE (?='' OR owner=?) ORDER BY d.rowid DESC",
                    (owner, owner),
                )
            ]
            worker = self.online(db)
            if worker and owner:
                worker.pop('host', None)
            return dict(
                threshold=assessments.locked(db, detail_id, owner) if detail_id else None,
                worker=worker,
                capacity=dict(used=usage(db, owner), limits=member_limits(db), workspace=WORKSPACE),
                jobs=jobs,
                datasets=datasets,
                paused=paused,
                waiting=len(waiting),
                running=bool(db.execute("SELECT 1 FROM jobs WHERE status='running'").fetchone()),
            )

    def save_dataset(self, body, owner='', *, reuse=False, submission=None):
        name = clean_name(body.get('name'))
        kind = body.get('kind')
        if kind not in ('csv', 'zip') or set(body) - {'name', 'kind', 'data'}:
            raise ValueError('请选择 CSV 或 ZIP 数据集')
        data = decode(body.get('data'), kind)
        digest = hashlib.sha256(data).hexdigest()
        ident = uuid.uuid4().hex
        with self.open(True) as db:
            if submission:
                token, fingerprint = submission
                prior = db.execute(
                    "SELECT digest,dataset FROM dataset_receipts WHERE owner=? AND submission=?",
                    (owner, token),
                ).fetchone()
                if prior:
                    if prior[0] != fingerprint:
                        raise ValueError('导入提交编号已用于其他内容')
                    if not db.execute(
                        'SELECT 1 FROM datasets WHERE owner=? AND id=?', (owner, prior[1])
                    ).fetchone():
                        raise ValueError('已导入的训练集已删除')
                    return {'id': prior[1]}
                db.execute('INSERT INTO dataset_receipts VALUES(?,?,?,?)', (owner, token, fingerprint, ident))
            if reuse:
                # ETL may resume between committing this database and recording its receipt.
                existing = db.execute(
                    'SELECT id FROM datasets WHERE owner=? AND kind=? AND sha256=?', (owner, kind, digest)
                ).fetchone()
                if existing:
                    return {'id': existing['id']}
            if db.execute(
                "SELECT 1 FROM datasets WHERE owner=? AND (name=? OR sha256=?)", (owner, name, digest)
            ).fetchone():
                raise ValueError('已保存同名或相同内容的数据集，请检查数据集列表')
            capacity(db, owner, 'datasets')
            db.execute(
                'INSERT INTO datasets VALUES(?,?,?,?,?,?,?)',
                (ident, owner, name, kind, time.time(), digest, data),
            )
        return {'id': ident}

    def workbench(self, body, owner=''):
        source = body.get('source')
        if source not in ('sample', 'upload', 'dataset'):
            raise ValueError('请选择工作台数据源')
        config = dict(source=source, workbench_check=True)
        fields = {'source', 'plan', 'sha256'}
        if 'plan' in body:
            config['plan'] = recipes.recipe(body['plan'])
            digest = body.get('sha256')
            if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
                raise ValueError('请先分析原表并核对数据指纹')
            config['sha256'] = digest
        elif 'sha256' in body:
            raise ValueError('请重新分析原表')
        data = None
        if source == 'sample':
            fields.add('sample')
            if body.get('sample') not in recipes.SUPERVISED:
                raise ValueError('未知示例表格')
            config['sample'] = body['sample']
        elif source == 'upload':
            fields.update(('data', 'format'))
            fmt = body.get('format', 'csv')
            if fmt == 'xlsx':
                data = recipes.spreadsheet_csv(body.get('data'))
            elif fmt == 'csv':
                data = decode(body.get('data'), 'csv')
            else:
                raise ValueError('请使用 UTF-8 CSV 或 Excel 工作簿')
        else:
            fields.add('dataset_id')
            if not isinstance(body.get('dataset_id'), str):
                raise ValueError('请指定已保存的数据集')
        if set(body) - fields:
            raise ValueError('数据来源或参数不一致')
        with self.open(True) as db:
            worker = self.online(db) or {}
            if not worker.get('workbench'):
                raise ValueError('请先启用支持数据处理工作台的训练服务')
            if source == 'dataset':
                row = db.execute(
                    "SELECT id,name,data FROM datasets WHERE id=? AND kind='csv' AND (?='' OR owner=?)",
                    (body['dataset_id'], owner, owner),
                ).fetchone()
                if not row:
                    raise ValueError('找不到可访问的表格数据集')
                data = row['data']
                config.update(dataset_id=row['id'], dataset_name=row['name'])
            environments.pin(config, worker)
            return checks.enqueue(db, owner, config, data)

    def save_prepared(self, body, owner=''):
        name = clean_name(body.get('name'))
        key = body.get('check_id')
        if set(body) != {'check_id', 'name', 'version'} or not isinstance(key, str):
            raise ValueError('请核对已预览的版本')
        with self.open(True) as db:
            row = db.execute(
                "SELECT config,input,result FROM previews WHERE id=? AND owner=? AND status='done' AND created>?",
                (key, owner, time.time() - checks.RETENTION),
            ).fetchone()
            if not row or not json.loads(row['config']).get('workbench_check'):
                raise ValueError('数据预览不存在或已过期，请重新生成')
            report = json.loads(row['result'])
            lineage = report.get('lineage')
            if not lineage or body['version'] != lineage['version']:
                raise ValueError('处理配置与预览不一致，请重新生成')
            if 'saved_id' in report:
                previous = db.execute(
                    'SELECT name FROM datasets WHERE id=? AND owner=?', (report['saved_id'], owner)
                ).fetchone()
                if not previous or previous['name'] != name:
                    raise ValueError('原预览已保存或已删除，请核对数据集列表')
                return {'id': report['saved_id']}
            data = row['input']
            if not data or hashlib.sha256(data).hexdigest() != lineage['sha256']:
                raise ValueError('处理结果已失效，请重新生成预览')
            if (
                lineage['source_id']
                and not db.execute(
                    "SELECT 1 FROM datasets WHERE id=? AND sha256=? AND (?='' OR owner=?)",
                    (lineage['source_id'], lineage['source_sha256'], owner, owner),
                ).fetchone()
            ):
                raise ValueError('原数据集已删除，请重新选择')
            if db.execute('SELECT 1 FROM datasets WHERE owner=? AND name=?', (owner, name)).fetchone():
                raise ValueError('已有同名数据集，请使用新名称')
            capacity(db, owner, 'datasets')
            ident = uuid.uuid4().hex
            db.execute(
                "INSERT INTO datasets VALUES(?,?,?,'csv',?,?,?)",
                (ident, owner, name, time.time(), lineage['sha256'], data),
            )
            db.execute('INSERT INTO dataset_plans VALUES(?,?)', (ident, json.dumps(lineage)))
            report['saved_id'] = ident
            db.execute('UPDATE previews SET input=NULL,result=? WHERE id=?', (json.dumps(report), key))
        return {'id': ident}

    def prepared_csv(self, ident, owner=''):
        with self.open() as db:
            row = db.execute(
                "SELECT data,lineage FROM datasets d JOIN dataset_plans p ON p.dataset_id=d.id "
                "WHERE d.id=? AND (?='' OR d.owner=?)",
                (ident, owner, owner),
            ).fetchone()
        if not row:
            raise ValueError('处理版本不存在或无权下载')
        if not json.loads(row['lineage']).get('csv_export'):
            raise ValueError('表格含公式前缀的文本，请仅在工作台内训练')
        return b'\xef\xbb\xbf' + row['data']

    @staticmethod
    def _receipt(db, owner, key):
        # Retain the receipt after deletion so a late replay cannot start another job.
        return db.execute(
            """SELECT (SELECT j.id FROM jobs j WHERE j.owner=s.owner
               AND (j.id=s.job_id OR json_extract(j.config,'$.batch_id')=s.job_id)
               ORDER BY j.rowid LIMIT 1) AS id, s.digest
               FROM submissions s WHERE s.owner=? AND s.submission_id=?""",
            (owner, key),
        ).fetchone()

    def submission(self, key, owner=''):
        with self.open() as db:
            row = self._receipt(db, owner, key)
            return {'id': row['id']} if row else {}

    def submit(self, body, owner='', *, before_commit=None):
        payload = dict(body)
        key = payload.pop('submission_id', None)
        if 'submission_id' in body and (not isinstance(key, str) or not re.fullmatch('[a-f0-9]{32}', key)):
            raise ValueError('训练提交编号无效')
        configs, data = submission_plan(payload)
        ident = uuid.uuid4().hex
        with self.open(True) as db:
            if key:
                digest = submission_digest(configs)
                previous = self._receipt(db, owner, key)
                if previous:
                    if previous['digest'] != digest:
                        raise ValueError('同一提交编号的训练参数或数据不一致')
                    if not previous['id']:
                        raise ValueError('原训练任务已删除')
                    return {'id': previous['id']}
            worker = self.online(db)
            if not worker:
                raise ValueError('训练服务离线，请检查 trainer 容器')
            if len(configs) > 1 and not worker.get('batches'):
                raise ValueError('同批训练需要新版训练服务')
            capacity(db, owner, 'jobs', 'active', count=len(configs))
            retry = payload.get('retry_from')
            if retry:
                if not key:
                    raise ValueError('重新训练需要独立提交编号')
                row = db.execute(
                    "SELECT config FROM jobs WHERE id=? AND owner=? AND status='failed'", (retry, owner)
                ).fetchone()
                if not row:
                    raise ValueError('请核对失败任务归属和状态')
                old = json.loads(row[0])
                if old.get('source') not in ('sample', 'dataset'):
                    raise ValueError('临时文件请重新上传后再训练')
                configs = [
                    {
                        k: v
                        for k, v in old.items()
                        if k not in ('batch_id', 'batch_position', 'resume_from', 'reproduced_from')
                    }
                ]
                configs[0]['retry_from'] = retry
            version = payload.get('reproduce')
            if version:
                from .provenance import digest as recipe_hash
                from .provenance import source_hash

                record = db.execute(
                    "SELECT config,proof FROM retained_models WHERE id=? AND owner=? AND source IS NULL",
                    (version, owner),
                ).fetchone()
                if not record:
                    raise ValueError('模型版本不可用')
                original = json.loads(record[0])
                proof = json.loads(record[1])
                if (
                    original['source'] == 'upload'
                    or recipe_hash(original) != proof['recipe']
                    or proof['code'] != source_hash()
                    or worker.get('training_code') != proof['code']
                ):
                    raise ValueError('缺少原始数据或训练代码版本不同，无法原样复现')
                configs = [
                    {
                        k: v
                        for k, v in original.items()
                        if k not in ('batch_id', 'batch_position', 'resume_from', 'automl', 'best_trial')
                    }
                ]
                if 'resources' in configs[0] and configs[0]['device'] == 'cpu':
                    configs[0]['resources']['vram_mib'] = 0
                configs[0]['reproduced_from'] = version
            parent = payload.get('resume_from')
            if parent:
                source = db.execute(
                    "SELECT config FROM jobs WHERE id=? AND status='failed' AND owner=?", (parent, owner)
                ).fetchone()
                if (
                    not source
                    or not db.execute(
                        "UPDATE training_checkpoints SET job=? WHERE job=?", (ident, parent)
                    ).rowcount
                ):
                    raise ValueError('原任务没有可用断点')
                configs = [dict(json.loads(source[0]), resume_from=parent)]
            for index, config in enumerate(configs):
                if (parent or version or retry) and config['source'] == 'dataset':
                    current = {
                        k: v for k, v in config.items() if k not in ('sha256', 'workbench', 'dataset_name')
                    }
                    data = self._resolve(db, current, None, owner)
                    if current != config or hashlib.sha256(data).hexdigest() != config['sha256']:
                        raise ValueError('数据版本已改变，不能复现或续训')
                elif not index:
                    data = self._resolve(db, config, data, owner)
                elif config['source'] == 'dataset':
                    inherit_dataset(config, configs[0])
                if not (version or parent):
                    environments.pin(config, worker)
                if worker.get('resource_limits') and not (parent or version or retry):
                    config.setdefault('resources', resources.defaults(config, worker['resource_limits']))
                check_worker(worker, config)
                if len(configs) > 1:
                    config.update(batch_id=ident, batch_position=index)
                db.execute(
                    "INSERT INTO jobs(id,created,config,status,input,owner) VALUES(?,?,?,'queued',?,?)",
                    (uuid.uuid4().hex if index else ident, time.time(), json.dumps(config), data, owner),
                )
            if key:
                db.execute('INSERT INTO submissions VALUES(?,?,?,?)', (owner, key, digest, ident))
            if before_commit is not None:
                before_commit(db)
        return {'id': ident}

    @staticmethod
    def _resolve(db, config, data, owner, *, evaluating=None):
        if config['source'] != 'dataset':
            return data
        dataset = db.execute(
            "SELECT * FROM datasets WHERE id=? AND (?='' OR owner=?)",
            (config['dataset_id'], owner, owner),
        ).fetchone()
        if dataset and dataset['kind'] == 'test_csv' and evaluating is not None:
            record = db.execute(
                'SELECT lineage FROM dataset_plans WHERE dataset_id=?', (dataset['id'],)
            ).fetchone()
            test = json.loads(record[0]) if record else {}
            train = evaluating.get('workbench', {})
            if (
                test.get('purpose') != 'test'
                or train.get('purpose') != 'train'
                or not test.get('project_id')
                or train.get('project_id') != test['project_id']
                or train.get('plan') != test.get('plan')
                or hashlib.sha256(dataset['data']).hexdigest() != test.get('sha256')
            ):
                raise ValueError('请使用同一项目且特征、实体、目标和任务一致的独立测试集')
            return dataset['data']
        if not dataset or dataset['kind'] != CATALOG[config['algorithm']]['kind']:
            raise ValueError('数据集不存在或与当前算法不匹配')
        config.update(dataset_name=dataset['name'], sha256=dataset['sha256'])
        if 'device' in config:
            row = db.execute(
                'SELECT lineage FROM dataset_plans WHERE dataset_id=?', (dataset['id'],)
            ).fetchone()
            if row:
                inherit_dataset(config, dict(config, workbench=json.loads(row[0])))
        return dataset['data']

    def evaluate(self, body, owner='', *, preview_id=None, before_commit=None):
        ident = body.get('id')
        if set(body) - {'confirm_overlap'} not in ({'id', 'data'}, {'id', 'dataset_id'}) or not isinstance(
            ident, str
        ):
            raise ValueError('请选择已完成的模型和一份测试集')
        with self.open(True) as db:
            worker = self.online(db) or {}
            if not worker.get('evaluation'):
                raise ValueError('独立测试需要新版训练服务在线')
            row = db.execute(
                "SELECT config,validation FROM jobs WHERE id=? AND status='done' AND (?='' OR owner=?)",
                (ident, owner, owner),
            ).fetchone()
            if not row:
                raise ValueError('找不到可用的已训练模型')
            original = json.loads(row[0])
            check_capabilities(worker, original)
            algorithm = original['algorithm']
            validation = json.loads(row[1] or 'null') or {}
            if not validation.get('data_sha256'):
                raise ValueError('旧模型未记录训练数据指纹，无法核对测试集')
            if 'data' in body:
                data = decode(body['data'], CATALOG[algorithm]['kind'])
            else:
                if not isinstance(body['dataset_id'], str):
                    raise ValueError('无效的测试集')
                config = dict(source='dataset', algorithm=algorithm, dataset_id=body['dataset_id'])
                data = self._resolve(db, config, None, owner, evaluating=original)
            if hashlib.sha256(data).hexdigest() in (
                validation['data_sha256'],
                original.get('workbench', {}).get('source_sha256'),
            ):
                raise ValueError('测试文件与训练文件完全相同，请使用独立测试集')
            # The worker looks up a server-generated artifact again under this
            # identity. Neither the request nor the preview row contains model bytes.
            config = dict(evaluate=ident, algorithm=algorithm, dataset_id=body.get('dataset_id'))
            if 'environment' in original:
                config['environment'] = original['environment']
            threshold = assessments.locked(db, ident, owner)
            if threshold:
                if not worker.get('assessment'):
                    raise ValueError('应用锁定阈值需要新版训练服务')
                config['threshold'] = threshold
            if 'confirm_overlap' in body:
                token = body['confirm_overlap']
                prior = (
                    db.execute(
                        "SELECT result FROM previews WHERE id=? AND owner=? AND status='done' AND created>?",
                        (token, owner, time.time() - checks.RETENTION),
                    ).fetchone()
                    if isinstance(token, str)
                    else None
                )
                review = json.loads(prior[0]) if prior else {}
                if (
                    not review.get('warning')
                    or review.get('job_id') != ident
                    or review.get('data_sha256') != hashlib.sha256(data).hexdigest()
                ):
                    raise ValueError('重叠确认已失效，请重新检查模型与测试文件')
                config['confirmed_model'] = review['model_sha256']
                db.execute('DELETE FROM previews WHERE id=?', (token,))
            result = checks.enqueue(db, owner, config, data, ident=preview_id)
            if before_commit is not None:
                before_commit(db)
            return result

    def preview(self, body, owner=''):
        # Previews run on the isolated CPU checker with its own limits.
        payload = dict(body, name='数据检查', device='cpu')
        payload.pop('resources', None)
        configs, data = training_plan(payload)
        config = configs[0]
        with self.open(True) as db:
            worker = self.online(db) or {}
            data = self._resolve(db, config, data, owner)
            check_capabilities(worker, config)
            if 'automl' in config:
                check_worker(worker, config)
            if len(configs) > 1:
                if not worker.get('batches'):
                    raise ValueError('同批预检需要新版训练服务')
                for candidate in configs:
                    if candidate is not config and config['source'] == 'dataset':
                        inherit_dataset(candidate, config)
                    check_worker(worker, candidate)
                config['alternatives'] = configs[1:]
            environments.pin(config, worker)
            if not worker.get('previews'):
                raise ValueError('数据检查需要新版训练服务在线')
            return checks.enqueue(db, owner, config, data)

    def schedule(self, body):
        with self.open(True) as db:
            if body.get('action') == 'limits':
                limits = body.get('limits')
                if not isinstance(limits, dict) or set(limits) != set(WORKSPACE):
                    raise ValueError('请设置每位成员的三项配额')
                for key, limit in limits.items():
                    if type(limit) is not int or not 1 <= limit <= WORKSPACE[key]:
                        raise ValueError(f'{LIMIT_NAMES[key]}配额须为 1–{WORKSPACE[key]} 的整数')
                if limits['active'] > limits['jobs']:
                    raise ValueError('未结束任务配额不能超过训练记录配额')
                db.execute(
                    'UPDATE member_limits SET active=:active, jobs=:jobs, datasets=:datasets WHERE id=1',
                    limits,
                )
            elif body.get('action') in ('pause', 'resume'):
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
                if changed.rowcount:
                    db.execute('DELETE FROM thresholds WHERE job=?', (ident,))
            elif action == 'remove-dataset':
                changed = db.execute(
                    "DELETE FROM datasets WHERE id=? AND (?='' OR owner=?)", (ident, owner, owner)
                )
                if changed.rowcount:
                    project_jobs.stop(db, dataset=ident)
                    db.execute('DELETE FROM dataset_plans WHERE dataset_id=?', (ident,))
            else:
                raise ValueError('未知操作')
            if not changed.rowcount:
                raise ValueError('记录不存在或状态已改变，请刷新')
            if action in ('delete', 'cancel'):
                db.execute('DELETE FROM training_checkpoints WHERE job=?', (ident,))
        return {'ok': True}

    def compare(self, left, right, owner=''):
        if left == right:
            raise ValueError('请选择两个不同的已训练模型')
        with self.open() as db:
            jobs = {
                row['id']: dict(
                    row,
                    config=json.loads(row['config']),
                    metrics=json.loads(row['metrics']),
                    validation=json.loads(row['validation'] or 'null'),
                )
                for row in db.execute(
                    "SELECT id,config,metrics,validation,started,finished FROM jobs "
                    "WHERE id IN (?,?) AND status='done' AND (?='' OR owner=?)",
                    (left, right, owner, owner),
                )
            }
        if len(jobs) != 2:
            raise ValueError('找不到两份可访问的已完成记录')
        return comparison.compare(jobs[left], jobs[right])

    def artifact(self, ident, owner='', *, download=False):
        with self.open() as db:
            row = db.execute(
                "SELECT artifact,config FROM jobs WHERE id=? AND status='done' AND (?='' OR owner=?)",
                (ident, owner, owner),
            ).fetchone()
            if not row:
                raise ValueError('模型尚不可下载')
            if download:
                algorithm = json.loads(row[1]).get('algorithm')
                extension = 'pt' if CATALOG.get(algorithm, {}).get('engine', 'torch') == 'torch' else 'zip'
                return row[0], f'dab-{ident}.{extension}'
            return row[0]

    def heartbeat(self, token, info):
        with self.open(True) as db:
            row = db.execute('SELECT token FROM worker').fetchone()
            if not row or row[0] != token:
                if self.online(db):
                    raise RuntimeError('此工作区已有训练进程')
                db.execute("DELETE FROM previews WHERE status='running'")
                db.execute(
                    "UPDATE jobs SET status='failed',finished=?,message='训练服务中断，请重新提交',"
                    "input=NULL WHERE status='running'",
                    (time.time(),),
                )
                db.execute(
                    "UPDATE project_jobs SET status='failed',finished=?,input=NULL WHERE status='running'",
                    (time.time(),),
                )
            db.execute(
                'INSERT OR REPLACE INTO worker VALUES(1,?,?,?)', (token, time.time(), json.dumps(info))
            )

    @staticmethod
    def owns_lease(db, token):
        return (
            db.execute(
                'SELECT 1 FROM worker WHERE token=? AND seen>?', (token, time.time() - LEASE)
            ).fetchone()
            is not None
        )

    def claim(self, token, *, device=None, free_vram=None):
        with self.open(True) as db:
            if not self.owns_lease(db, token):
                raise RuntimeError('训练进程已失去队列所有权')
            if db.execute('SELECT paused FROM scheduler').fetchone()[0]:
                return
            rows = db.execute(
                """SELECT id,config,message FROM jobs WHERE status='queued' AND
                   (? IS NULL OR coalesce(json_extract(config,'$.automl.neural_device'),
                       json_extract(config,'$.device'),'cpu')=?)
                   ORDER BY priority DESC,rowid""",
                (device, device),
            ).fetchall()
            if device != 'cuda':
                rows.extend(
                    db.execute(
                        "SELECT id,config,message FROM project_jobs WHERE status='queued' ORDER BY rowid"
                    )
                )
            info = self.online(db) if rows else None
            if rows and not info:
                raise RuntimeError('训练进程已失去队列所有权')
            for ident, encoded, previous in rows:
                table = project_jobs.table(ident)
                config = json.loads(encoded)
                if 'resources' in config:
                    try:
                        resources.check(config, info.get('resource_limits'))
                    except ValueError as error:
                        db.execute(
                            f"UPDATE {table} SET status='failed',finished=?,message=?,input=NULL WHERE id=?",
                            (time.time(), str(error), ident),
                        )
                        continue
                    reason = resources.waiting(config['resources'], info, free_vram)
                    if reason:
                        if reason != previous:
                            db.execute(f"UPDATE {table} SET message=? WHERE id=?", (reason, ident))
                        continue
                db.execute(
                    f"UPDATE {table} SET status='running',started=?,message='' WHERE id=?",
                    (time.time(), ident),
                )
                return ident

    def inputs(self, ident):
        with self.open() as db:
            row = db.execute(
                f"SELECT config,input FROM {project_jobs.table(ident)} WHERE id=? AND status='running'",
                (ident,),
            ).fetchone()
            if row:
                return json.loads(row[0]), row[1]

    def save_epoch(self, ident, epoch, state):
        if len(state) > 64 * 1024**2:
            raise ValueError('断点超过 64 MiB，请减小网络')
        with self.open(True) as db:
            current = db.execute(
                "SELECT config FROM jobs WHERE id=? AND status='running'", (ident,)
            ).fetchone()
            if not current or 'control' not in json.loads(current[0]):
                raise ValueError('训练已停止，断点未写入')
            db.execute('INSERT OR REPLACE INTO training_checkpoints VALUES(?,?,?)', (ident, epoch, state))

    def epoch(self, ident):
        with self.open() as db:
            row = db.execute('SELECT state FROM training_checkpoints WHERE job=?', (ident,)).fetchone()
            return row[0] if row else None

    def running(self, ident):
        with self.open() as db:
            return bool(
                db.execute(
                    f"SELECT 1 FROM {project_jobs.table(ident)} WHERE id=? AND status='running'", (ident,)
                ).fetchone()
            )

    def stage(self, ident, message):
        with self.open(True) as db:
            db.execute(
                f"UPDATE {project_jobs.table(ident)} SET message=? WHERE id=? AND status='running'",
                (message, ident),
            )

    def progress(self, ident, metrics):
        with self.open(True) as db:
            db.execute(
                f"UPDATE {project_jobs.table(ident)} SET metrics=? WHERE id=? AND status='running'",
                (json.dumps(metrics, allow_nan=False), ident),
            )

    def search_results(self, ident, board):
        with self.open(True) as db:
            db.execute(
                "UPDATE jobs SET validation=? WHERE id=? AND status='running'",
                (json.dumps(dict(automl=board), allow_nan=False), ident),
            )

    def finish(self, ident, message, artifact=None, validation=None, *, cpu_seconds=None, gpu_seconds=None):
        for seconds in (cpu_seconds, gpu_seconds):
            if seconds is not None and (type(seconds) not in (int, float) or not 0 <= seconds <= 1e9):
                raise ValueError('训练计时无效')
        with self.open(True) as db:
            config = None
            if artifact and validation and 'automl' in validation:
                row = db.execute(
                    "SELECT config FROM jobs WHERE id=? AND status='running'", (ident,)
                ).fetchone()
                if not row:
                    return
                config = json.dumps(
                    automl.winner_config(json.loads(row[0]), validation['automl']), allow_nan=False
                )
            changed = db.execute(
                f"UPDATE {project_jobs.table(ident)} SET status=?,finished=?,message=?,input=NULL,artifact=?,"
                "validation=coalesce(?,validation), config=coalesce(?,config) "
                "WHERE id=? AND status='running'",
                (
                    'done' if artifact else 'failed',
                    time.time(),
                    message,
                    artifact,
                    json.dumps(validation, allow_nan=False) if validation else None,
                    config,
                    ident,
                ),
            )
            if changed.rowcount and (cpu_seconds is not None or gpu_seconds is not None):
                db.execute(
                    f"""INSERT OR IGNORE INTO training_usage
                    SELECT id,started,?,? FROM {project_jobs.table(ident)}
                    WHERE id=? AND started IS NOT NULL""",
                    (cpu_seconds, gpu_seconds, ident),
                )
            if artifact:
                db.execute(
                    "DELETE FROM training_checkpoints WHERE job=? AND EXISTS(SELECT 1 FROM jobs WHERE id=? AND status='done')",
                    (ident, ident),
                )


def configured():
    return (
        Queue(runtime_env.required('DATAFORGE_TRAINING_DIR'))
        if runtime_env.get('DATAFORGE_TRAINING_DIR')
        else None
    )
