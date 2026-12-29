"""Read-only database tools. No generated code is executed in the host Python."""

import json
import math
import re
import sqlite3
import threading
import time
from decimal import Decimal
from pathlib import Path

from dataforge import env as runtime_env

MAX_ROWS = 200


def json_value(v):
    if isinstance(v, Decimal):
        v = int(v) if v.is_finite() and v == v.to_integral_value() else float(v)
    if isinstance(v, float) and not math.isfinite(v):
        return str(v)
    if isinstance(v, (str, int, bool, float)) or v is None:
        return v
    if isinstance(v, (list, tuple)):
        return [json_value(i) for i in v]
    if isinstance(v, dict):
        return {str(k): json_value(i) for k, i in v.items()}
    return str(v)


def safe_sql(sql):
    if not isinstance(sql, str) or len(sql) > 40000:
        raise ValueError('SQL 过长或类型错误')
    # Defense in depth; each engine also enforces a read-only connection/transaction.
    # SQL literals and quoted column names may legitimately contain words like
    # "install" in package metadata; do not confuse data with SQL operations.
    code = re.sub(r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|--[^\n]*|/\*[\s\S]*?\*/", ' ', sql)
    if ';' in code.rstrip().removesuffix(';') or re.search(
        r'\b(attach|detach|copy|install|load|pragma|call|export|import)\b', code, re.I
    ):
        raise ValueError('仅允许只读 SELECT 查询')
    if not re.match(r'^\s*(select|with|explain)\b', code, re.I):
        raise ValueError('仅允许 SELECT / WITH / EXPLAIN')


def query(config, sql):
    safe_sql(sql)
    typ = config['type']
    timer = None
    if typ == 'sqlite':
        path = Path(config['path']).resolve()
        if not path.is_file():
            raise ValueError('数据库文件不存在：' + path.name)
        con = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
        deadline = time.monotonic() + 10
        con.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
        allowed = {
            sqlite3.SQLITE_SELECT,
            sqlite3.SQLITE_READ,
            sqlite3.SQLITE_FUNCTION,
            sqlite3.SQLITE_RECURSIVE,
        }
        con.set_authorizer(
            lambda action, a, b, c, d: sqlite3.SQLITE_OK
            if action in allowed and str(b).lower() != 'load_extension'
            else sqlite3.SQLITE_DENY
        )
    elif typ == 'duckdb':
        import duckdb

        con = duckdb.connect(
            config['path'],
            read_only=True,
            config={'enable_external_access': 'false', 'memory_limit': '256MB', 'threads': '1'},
        )
        timer = threading.Timer(10, con.interrupt)
        timer.daemon = True
        timer.start()
    elif typ == 'postgres':
        import psycopg

        dsn = runtime_env.get(config.get('dsn_env', 'DATAFORGE_POSTGRES_DSN'), '')
        if not dsn:
            raise ValueError('缺少数据库环境变量 ' + config.get('dsn_env', 'DATAFORGE_POSTGRES_DSN'))
        con = psycopg.connect(dsn, dbname=config.get('db_name'), connect_timeout=5)
        con.execute('SET TRANSACTION READ ONLY')
        con.execute("SET LOCAL statement_timeout = '10000'")
    else:
        raise ValueError('此数据库需要 query_mongo 工具')
    try:
        cur = con.execute(sql)
        rows = cur.fetchmany(MAX_ROWS + 1)
        columns = [d[0] for d in cur.description]
        return {'columns': columns, 'rows': json_value(rows[:MAX_ROWS]), 'truncated': len(rows) > MAX_ROWS}
    finally:
        if timer:
            timer.cancel()
        con.close()


def mongo_query(config, collection, pipeline):
    import pymongo

    if not isinstance(pipeline, list) or len(pipeline) > 30:
        raise ValueError('pipeline 必须是最多 30 个阶段的数组')
    allowed = {
        '$match',
        '$project',
        '$group',
        '$sort',
        '$limit',
        '$skip',
        '$unwind',
        '$count',
        '$addFields',
        '$set',
        '$unset',
        '$replaceRoot',
        '$replaceWith',
        '$sortByCount',
        '$sample',
    }
    for stage in pipeline:
        if not isinstance(stage, dict) or len(stage) != 1 or next(iter(stage)) not in allowed:
            raise ValueError('不允许此聚合阶段')
    if re.search(r'"\$(where|function|accumulator)"', json.dumps(pipeline)):
        raise ValueError('不允许服务端 JavaScript')
    uri = runtime_env.get(config.get('uri_env', 'DATAFORGE_MONGO_URI'), '')
    if not uri:
        raise ValueError('缺少数据库环境变量 DATAFORGE_MONGO_URI')
    with pymongo.MongoClient(uri, serverSelectionTimeoutMS=5000) as client:
        rows = list(
            client[config['db_name']][collection].aggregate(
                pipeline + [{'$limit': MAX_ROWS + 1}], maxTimeMS=10000
            )
        )
        return {'documents': json_value(rows[:MAX_ROWS]), 'truncated': len(rows) > MAX_ROWS}


def schema(databases):
    result = {}
    for name, cfg in databases.items():
        typ = cfg['type']
        if typ == 'sqlite':
            result[name] = query(
                cfg, "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        elif typ in ('postgres', 'duckdb'):
            result[name] = query(
                cfg,
                "SELECT table_schema, table_name, column_name, data_type FROM information_schema.columns WHERE table_schema NOT IN ('pg_catalog','information_schema') ORDER BY table_schema,table_name,ordinal_position",
            )
        elif typ == 'mongodb':
            import pymongo

            uri = runtime_env.get(cfg.get('uri_env', 'DATAFORGE_MONGO_URI'), '')
            if not uri:
                raise ValueError('缺少数据库环境变量 DATAFORGE_MONGO_URI')
            with pymongo.MongoClient(uri, serverSelectionTimeoutMS=5000) as client:
                result[name] = {'collections': client[cfg['db_name']].list_collection_names()}
        else:
            raise ValueError('不支持的数据库类型：' + typ)
    return result


def validate_grading(task):
    expected = task.get('expected')
    default = 'numeric' if type(expected) in (int, float) else 'exact'
    validator = task.get('validator', default)
    label = f"题目 {task['id']} 的"
    if validator not in ('exact', 'numeric', 'set'):
        raise ValueError(label + 'validator 仅支持 exact / numeric / set')
    if validator == 'set' and 'expected' in task and not isinstance(expected, list):
        raise ValueError(label + '集合答案 expected 必须为数组')
    if validator == 'numeric':
        for key in ('expected', 'atol', 'rtol'):
            if key not in task:
                continue
            value = task[key]
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                number = math.nan
            if isinstance(value, bool) or not math.isfinite(number) or (key != 'expected' and number < 0):
                requirement = '有限数值' if key == 'expected' else '非负有限数值'
                raise ValueError(f'{label}{key} 必须是{requirement}')


def external_fingerprint(dataset, cfg):
    """Use only an explicit public instance label. Never hash a DSN or connection secret."""
    if dataset.get('source') == 'dab-official':
        variable = {'postgres': 'DATAFORGE_POSTGRES_SNAPSHOT', 'mongodb': 'DATAFORGE_MONGO_SNAPSHOT'}[cfg['type']]
        version = runtime_env.get(variable, '')
    else:
        version = cfg.get('snapshot_version', '')
    if version:
        if not isinstance(version, str) or not re.fullmatch(r'[\w.+-]{1,80}', version):
            raise ValueError('外部数据库版本标记只接受 1–80 个字母、数字、下划线、点、加减号')
        return 'external-instance:' + version
    # Older runs used the dataset revision, which for official data is the
    # question-bank commit. Keep this format readable, with a warning in reports.
    return 'external-snapshot:' + str(dataset.get('revision') or 'unspecified')


def validate_dataset(data):
    if not isinstance(data, dict) or not isinstance(data.get('tasks'), list) or not data['tasks']:
        raise ValueError('数据集需要非空 tasks 数组')
    if len(data['tasks']) > 500:
        raise ValueError('每个数据集最多 500 道题')
    if not isinstance(data.get('databases'), dict) or not data['databases']:
        raise ValueError('需要 databases 映射')
    for cfg in data['databases'].values():
        if set(cfg) - {'type', 'path', 'db_name', 'dsn_env', 'uri_env', 'snapshot_version'}:
            raise ValueError(
                '数据库配置只接受 type/path/db_name/dsn_env/uri_env/snapshot_version，凭据通过服务端环境变量提供'
            )
        if cfg.get('type') not in ('sqlite', 'duckdb', 'postgres', 'mongodb'):
            raise ValueError('数据库类型必须是 sqlite / duckdb / postgres / mongodb')
        if 'snapshot_version' in cfg:
            if cfg['type'] not in ('postgres', 'mongodb') or not cfg['snapshot_version']:
                raise ValueError('只有外部数据库可填写非空实例版本标记')
            external_fingerprint(data, cfg)
        if cfg['type'] in ('sqlite', 'duckdb'):
            cfg['path'] = str(Path(cfg['path']).resolve())
            if not Path(cfg['path']).is_file():
                raise ValueError('数据库文件不存在')
    ids = set()
    for task in data['tasks']:
        if 'official_ref' in task:
            raise ValueError('官方验证器只能通过已校验的官方子集入口接入')
        if not isinstance(task.get('id'), str) or task['id'] in ids:
            raise ValueError('题目 id 必须是唯一字符串')
        ids.add(task['id'])
        if not isinstance(task.get('question'), str) or not task['question'].strip():
            raise ValueError('题目不能为空')
        validate_grading(task)
    return data


def import_dab(folder, revision, hints=True):
    import yaml

    root = Path(folder).resolve()
    config = root / 'db_config.yaml'
    if not config.is_file():
        raise ValueError('请选择包含 db_config.yaml 的 DAB 数据集目录')
    cfg = yaml.safe_load(config.read_text(encoding='utf-8'))['db_clients']
    dbs = {}
    for name, item in cfg.items():
        typ = item['db_type'].lower()
        typ = {'postgresql': 'postgres', 'mongo': 'mongodb'}.get(typ, typ)
        dbs[name] = {'type': typ}
        if typ in ('sqlite', 'duckdb'):
            dbs[name]['path'] = str((root / item['db_path']).resolve())
        else:
            dbs[name]['db_name'] = item['db_name']
    desc = root / ('db_description_withhint.txt' if hints else 'db_description.txt')
    if not desc.is_file():
        raise ValueError('所选提示版本不存在：' + desc.name)
    tasks = []
    for f in sorted(root.glob('query*/query.json')):
        obj = json.loads(f.read_text(encoding='utf-8'))
        question = obj if isinstance(obj, str) else obj['query']
        tasks.append({'id': f.parent.name, 'question': question, 'tags': ['DAB'], 'validator': 'exact'})
    return validate_dataset(
        {
            'name': root.name,
            'source': 'dab',
            'revision': revision,
            'description': desc.read_text(encoding='utf-8'),
            'hints': hints,
            'databases': dbs,
            'tasks': tasks,
        }
    )
