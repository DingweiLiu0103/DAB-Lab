"""Public dataset views and installation progress for the CLI and web UI."""

import threading

from dataforge import storage as s

from . import databases, invoice, official_dab, scopes

INSTALLS = {}
INSTALL_LOCK = threading.RLock()


def public_dataset(ds, detail=False):
    result = {k: v for k, v in ds.items() if k not in ('databases', 'tasks', 'retest_source')}
    result['task_ids'] = [t['id'] for t in ds['tasks']]
    result.update(
        snapshot_id=s.digest(ds),
        task_count=len(ds['tasks']),
        scored_count=sum(
            'expected' in t or (ds.get('source') == 'dab-official' and 'official_ref' in t)
            for t in ds['tasks']
        ),
        engines=sorted(set(d['type'] for d in ds['databases'].values())),
    )
    if ds.get('source') == 'invoice':
        result['engines'] = ['image']
        result['fields'] = ds.get('fields', invoice.FIELDS)
        result['ocr_prompt'] = invoice.default_prompt(ds)
        result['questions'] = [
            {k: t[k] for k in ('id', 'question', 'filename', 'image_ids', 'tags')} for t in ds['tasks']
        ]
    if ds.get('source') in ('scenario-text', 'scenario-table'):
        result['questions'] = [{k: t[k] for k in ('id', 'question', 'tags')} for t in ds['tasks']]
    if ds.get('source') == 'scenario-text':
        result['engines'] = ['text']
    if detail:
        result['tasks'] = ds['tasks']
        result['databases'] = {
            n: {k: v for k, v in d.items() if k not in ('password', 'dsn', 'uri')}
            for n, d in ds['databases'].items()
        }
    return result


def install(body):
    name = body.get('dataset', 'stockindex')
    spec = next((d for d in official_dab.catalog() if d['name'] == name), None)
    if not spec:
        raise ValueError('未知官方数据集')
    only = bool(body.get('download_only', False))
    hints = bool(body.get('hints', True))
    if not only and spec['missing_env']:
        raise ValueError('。'.join(spec['prerequisites']))

    def update(message, status='running'):
        with INSTALL_LOCK:
            INSTALLS[name] = {'status': status, 'message': str(message)[:500], 'dataset': name}

    def run():
        try:
            official_dab.prepare(progress=update, dataset=name, hints=hints, download_only=only)
            update('转储已下载，请先恢复外部数据库' if only else '已校验并注册', 'completed')
        except Exception as exc:
            update(exc if isinstance(exc, ValueError) else '准备失败，请确认可用空间和数据库配置', 'failed')

    with INSTALL_LOCK:
        if INSTALLS.get(name, {}).get('status') != 'running':
            update('等待准备')
            threading.Thread(target=run, daemon=True).start()
        return dict(INSTALLS[name])


def status():
    official = official_dab.status()
    official['presets'] = scopes.presets(official.get('datasets', []))
    with INSTALL_LOCK:
        for item in official.get('datasets', []):
            if item['name'] in INSTALLS:
                item['install'] = dict(INSTALLS[item['name']])
    return official


def import_json(body):
    ds = databases.validate_dataset(body['dataset'])
    ds.update(id=s.uid(), source='custom', created_at=s.now())
    if not ds.get('name'):
        raise ValueError('数据集名称不能为空')
    s.put('datasets', ds)
    return public_dataset(ds)


def import_directory(body):
    if not body.get('revision', '').strip():
        raise ValueError('请填写固定 commit SHA 或数据快照版本')
    ds = databases.import_dab(body['path'], body['revision'], bool(body.get('hints', True)))
    ds.update(id=s.uid(), created_at=s.now())
    s.put('datasets', ds)
    return public_dataset(ds)


def save_answers(body):
    ds = s.get('datasets', body['id'])
    if ds.get('source') in ('scenario-table', 'scenario-text'):
        raise ValueError('请从场景草稿修改答案后重新发布，历史题集保持不变')
    mapping = body['answers']
    if ds.get('source') == 'invoice':
        raise ValueError('票据题集不允许覆盖评分答案，请重新导入以创建新版本')
    if ds.get('source') == 'dab-official':
        raise ValueError('官方数据集使用固定版本的官方验证器，不允许覆盖评分答案')
    if not isinstance(mapping, dict):
        raise ValueError('答案必须是题目 ID 到答案的 JSON 映射')
    unknown = set(mapping) - {t['id'] for t in ds['tasks']}
    if unknown:
        raise ValueError('答案包含未知题目 ID')
    for t in ds['tasks']:
        if t['id'] in mapping:
            t['expected'] = mapping[t['id']]
            databases.validate_grading(t)
    s.put('datasets', ds)
    return public_dataset(ds)
