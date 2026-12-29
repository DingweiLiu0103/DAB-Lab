"""Local persistence. Credentials use Windows DPAPI or a local application key."""

import base64
import ctypes
import hashlib
import json
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from dataforge import env as runtime_env
from dataforge.paths import runtime_dir

DATA = runtime_dir()
LOCK = threading.RLock()


def now():
    return datetime.now(timezone.utc).isoformat()


def uid():
    return uuid.uuid4().hex[:16]


def digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()
    ).hexdigest()


@contextmanager
def connect():
    db = sqlite3.connect(DATA / 'state.sqlite', timeout=30)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


def init():
    DATA.mkdir(parents=True, exist_ok=True)
    with connect() as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute(
            'CREATE TABLE IF NOT EXISTS objects (kind TEXT, id TEXT, payload TEXT, PRIMARY KEY(kind,id))'
        )
        db.execute('''CREATE TABLE IF NOT EXISTS call_budgets (
            batch TEXT PRIMARY KEY, calls INTEGER NOT NULL, cap INTEGER NOT NULL
        )''')
        db.execute('''CREATE TABLE IF NOT EXISTS trials (
            experiment TEXT, dataset TEXT, task TEXT, model TEXT, iteration INTEGER,
            payload TEXT NOT NULL, PRIMARY KEY(experiment,dataset,task,model,iteration))''')
        # Within one experiment SQLite keeps equal index keys in rowid order.
        # Avoid sorting every large trace into a temporary file during export.
        db.execute('CREATE INDEX IF NOT EXISTS trials_by_experiment ON trials(experiment)')


def save_trials_batch(experiments, *, submission=None, before_commit=None):
    """Commit the optional browser receipt, budget and all snapshots together."""
    with LOCK, connect() as db:
        if submission:
            token, fingerprint = submission
            db.execute('BEGIN IMMEDIATE')
            row = db.execute(
                "SELECT payload FROM objects WHERE kind='submissions' AND id=?", (token,)
            ).fetchone()
            if row:
                saved = json.loads(row[0])
                if saved['fingerprint'] != fingerprint:
                    raise ValueError('提交编号已用于其他配置，请重新核对')
                # Keep the receipt after deletion so a late duplicate can never recreate a run.
                return [get('experiments', ident, detail=False) for ident in saved['experiment_ids']]
            receipt = {
                'fingerprint': fingerprint,
                'id': experiments[0].get('batch_id') or experiments[0]['id'],
                'experiment_ids': [e['id'] for e in experiments],
            }
            db.execute("INSERT INTO objects VALUES ('submissions',?,?)", (token, json.dumps(receipt)))
        budgets = {
            (e.get('batch_id') or e['id'], e['config']['max_batch_calls'])
            for e in experiments
            if e.get('config', {}).get('max_batch_calls')
        }
        db.executemany('INSERT INTO call_budgets VALUES (?,0,?)', budgets)
        db.executemany(
            'INSERT INTO objects VALUES (?,?,?)',
            [
                ('experiments', exp['id'], json.dumps(exp, ensure_ascii=False, allow_nan=False))
                for exp in experiments
            ],
        )
        if before_commit is not None:
            before_commit(db)
    return experiments


def reserve_call(exp):
    """Commit the reservation before the request, even if the process exits mid-call."""
    with LOCK, connect() as db:
        key = exp.get('batch_id') or exp['id']
        return (
            db.execute(
                'UPDATE call_budgets SET calls=calls+1 WHERE batch=? AND cap=? AND calls<cap',
                (key, exp['config']['max_batch_calls']),
            ).rowcount
            == 1
        )


def batch_calls(exp):
    with connect() as db:
        row = db.execute(
            'SELECT calls FROM call_budgets WHERE batch=? AND cap=?',
            (exp.get('batch_id') or exp['id'], exp['config']['max_batch_calls']),
        ).fetchone()
        return row[0] if row else None


def save_trial(ident, trial, stats):
    """Append the trace once, atomically with the new progress counter."""
    with LOCK, connect() as db:
        db.execute(
            'INSERT INTO trials VALUES (?,?,?,?,?,?)',
            (
                ident,
                trial['dataset_id'],
                trial['task_id'],
                trial['model_id'],
                trial['repeat'],
                json.dumps(trial, ensure_ascii=False, allow_nan=False),
            ),
        )
        db.execute(
            """UPDATE objects SET payload=json_set(payload,'$.stats',json(?),'$.live_trace',json('[]'))
                      WHERE kind='experiments' AND id=?""",
            (json.dumps(stats, allow_nan=False), ident),
        )


def put(kind, obj):
    with LOCK, connect() as db:
        db.execute(
            'INSERT OR REPLACE INTO objects VALUES (?,?,?)',
            (kind, obj['id'], json.dumps(obj, ensure_ascii=False)),
        )
    return obj


def get(kind, ident, *, detail=True, missing_ok=False):
    with connect() as db:
        if kind == 'experiments' and detail:
            db.execute('BEGIN')
        row = db.execute('SELECT payload FROM objects WHERE kind=? AND id=?', (kind, ident)).fetchone()
        if not row:
            if missing_ok:
                return None
            raise ValueError('记录不存在')
        obj = json.loads(row[0])
        if kind == 'experiments' and detail:
            obj.setdefault('results', []).extend(
                json.loads(r[0])
                for r in db.execute('SELECT payload FROM trials WHERE experiment=? ORDER BY rowid', (ident,))
            )
        return obj


def history():
    with connect() as db:
        return [
            json.loads(r[0])
            for r in db.execute("""
            SELECT json_remove(payload,'$.manifest','$.results','$.live_trace')
            FROM objects WHERE kind='experiments' AND json_type(payload,'$.models')='array'
            ORDER BY json_extract(payload,'$.created_at') DESC,rowid DESC""")
        ]


def recent_dataset_ids(experiments, datasets):
    """Match recent batch snapshots to the current catalog without reading trial results."""
    revisions = {d['id']: d.get('revision') for d in datasets}
    if not revisions:
        return []
    recent, seen = [], set()
    for run in experiments:  # history() is newest first
        batch = run.get('batch_id') or run['id']
        if batch in seen or run.get('grading_kind') == 'benchmark':
            continue
        seen.add(batch)
        recent.append(run['id'])
        if len(recent) == 12:
            break
    if not recent:
        return []
    # Only read selected experiments by their indexed keys. Do not project
    # manifests, prompts, reference answers or private database configuration.
    with connect() as db:
        rows = db.execute(
            f"""SELECT e.id, json_extract(d.value, '$.id'), json_extract(d.value, '$.revision')
                FROM objects AS e, json_each(e.payload, '$.manifest.datasets') AS d
                WHERE e.kind='experiments' AND e.id IN ({','.join('?' for _ in recent)})
                ORDER BY d.key""",
            recent,
        )
        grouped = {run_id: [] for run_id in recent}
        for run_id, dataset_id, revision in rows:
            if dataset_id in revisions and revisions[dataset_id] == revision:
                grouped[run_id].append(dataset_id)
    return list(dict.fromkeys(dataset_id for ids in grouped.values() for dataset_id in ids))


def scenario_summaries():
    """Project only the fields used by draft pickers, without decoding full tables into Python."""
    with connect() as db:
        return [
            dict(row)
            for row in db.execute("""
                SELECT id, json_extract(payload,'$.title') AS title,
                    json_extract(payload,'$.kind') AS kind,
                    json_extract(payload,'$.updated_at') AS updated_at,
                    json_extract(payload,'$.version') AS version,
                    json_array_length(payload,'$.tasks') AS task_count,
                    json_extract(payload,'$.published') AS published
                FROM objects WHERE kind='scenarios'
                ORDER BY updated_at DESC, rowid DESC""")
        ]


def cancel_requested(ident):
    with connect() as db:
        row = db.execute(
            "SELECT json_extract(payload,'$.cancel_requested') FROM objects WHERE kind='experiments' AND id=?",
            (ident,),
        ).fetchone()
        return not row or bool(row[0])


def all_of(kind):
    with connect() as db:
        return [
            json.loads(r[0])
            for r in db.execute('SELECT payload FROM objects WHERE kind=? ORDER BY rowid DESC', (kind,))
        ]


def patch(kind, ident, changes):
    with LOCK:
        obj = get(kind, ident, detail=False)
        obj.update(changes)
        return put(kind, obj)


class Blob(ctypes.Structure):
    _fields_ = [('size', ctypes.c_ulong), ('data', ctypes.POINTER(ctypes.c_ubyte))]


def protect(text, decrypt=False):
    if os.name != 'nt':
        from dataforge import credentials

        return credentials.protect(text, decrypt, runtime_env.get('DATAFORGE_KEY_DIR') or DATA / 'keys')
    if decrypt and text.startswith('fernet:'):
        raise ValueError('此凭据来自其他系统，请在模型连接中重新配置密钥。')
    raw = base64.b64decode(text) if decrypt else text.encode()
    buf = ctypes.create_string_buffer(raw)
    source = Blob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    fn = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ValueError('Windows 密钥加密/解密失败')
    try:
        result = ctypes.string_at(target.data, target.size)
        return result.decode() if decrypt else base64.b64encode(result).decode()
    finally:
        ctypes.windll.kernel32.LocalFree(target.data)


def model_key(model):
    if model.get('secret'):
        return protect(model['secret'], True)
    return runtime_env.get('DATAFORGE_API_KEY', '') if model.get('provider', 'custom') == 'custom' else ''


def public_model(model):
    return {
        'version': '',
        **{k: v for k, v in model.items() if k != 'secret'},
        'has_key': bool(
            model.get('secret')
            or (model.get('provider', 'custom') == 'custom' and runtime_env.get('DATAFORGE_API_KEY'))
        ),
    }


def fixed_invoice_warning(registered=None):
    from dataforge.datasets import invoice

    if not invoice.root().exists():
        if registered is None:
            registered = (DATA / 'state.sqlite').is_file() and any(
                d['id'] == invoice.DATASET for d in all_of('datasets')
            )
        if not registered:
            return ''
    try:
        invoice.verify_package()
    except (OSError, ValueError):
        return '固定票据包缺失或校验失败，该题集已暂停使用。可恢复原文件，或通过「导入票据」单独添加。'
    return ''


def seed():
    init()
    from dataforge.datasets import invoice

    try:
        catalog = invoice.dataset() if invoice.root().exists() and not fixed_invoice_warning() else None
    except (OSError, ValueError):
        catalog = None
    if catalog:
        with LOCK, connect() as db:
            db.execute(
                "DELETE FROM objects WHERE kind='datasets' AND id='invoice-zh-v1' AND json_extract(payload,'$.source')='invoice'"
            )
            db.execute(
                "INSERT OR IGNORE INTO objects VALUES ('datasets',?,?)",
                (invoice.DATASET, json.dumps({**catalog, 'created_at': now()}, ensure_ascii=False)),
            )
    if not all_of('models'):
        put(
            'models',
            {
                'id': 'default',
                'name': 'Qwen4 本地示例',
                'model': 'Qwen4-35B-A3B',
                'base_url': 'http://127.0.0.1:8000/v1',
                'secret': '',
                'input_price': 0,
                'output_price': 0,
                'price_configured': False,
            },
        )
    if any(d['id'] == 'demo-retail' for d in all_of('datasets')):
        return
    path = DATA / 'retail.sqlite'
    with sqlite3.connect(path) as db:
        db.executescript('''
          CREATE TABLE IF NOT EXISTS customers(id TEXT PRIMARY KEY, region TEXT);
          CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, customer_id TEXT, amount REAL, status TEXT, note TEXT);
          DELETE FROM customers; DELETE FROM orders;
          INSERT INTO customers VALUES ('c_01','华东'),('c_02','华北'),('c_03','华东'),('c_04','华南');
          INSERT INTO orders VALUES (1,'ref_01',120,'paid','配送耗时 2 天'),(2,'ref_02',80,'paid','配送耗时 5 天'),(3,'ref_01',200,'refunded','配送耗时 3 天'),(4,'ref_03',150,'paid','配送耗时 1 天'),(5,'ref_04',90,'paid','配送耗时 4 天'),(6,'ref_03',30,'paid','配送耗时 2 天');
        ''')
    db.close()
    tasks = [
        {
            'id': 'revenue',
            'question': '所有 paid 订单的 amount 总和是多少？返回一个数字。',
            'expected': 470,
            'tags': ['SQL'],
        },
        {
            'id': 'dirty-join',
            'question': '华东客户的 paid 订单总金额是多少？customers.id 以 c_ 开头，orders.customer_id 以 ref_ 开头，它们的数字部分对应。返回一个数字。',
            'expected': 300,
            'tags': ['脏连接键', 'SQL'],
        },
        {
            'id': 'text',
            'question': 'paid 订单中 note 的配送耗时不超过 2 天的订单有多少个？返回一个整数。',
            'expected': 3,
            'tags': ['文本解析'],
        },
        {
            'id': 'region',
            'question': 'paid 订单总金额最高的客户地区是哪里？只返回地区名称。',
            'expected': '华东',
            'tags': ['脏连接键', '聚合'],
        },
    ]
    put(
        'datasets',
        {
            'id': 'demo-retail',
            'name': 'Retail · 管线自测',
            'source': 'demo',
            'description': '仅用于功能验证，不属于正式 DAB。订单与客户 ID 前缀不同；note 包含配送天数。',
            'revision': 'demo-v1',
            'databases': {'retail': {'type': 'sqlite', 'path': str(path)}},
            'tasks': tasks,
            'created_at': now(),
        },
    )
