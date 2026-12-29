"""Read-only comparison of scored questions shared by the selected snapshots."""

import json
import re
from collections import defaultdict

from dataforge import storage as s
from dataforge.datasets import scopes

from . import analysis_report as report

MAX_SELECTIONS = 6


def _selection(items):
    if not isinstance(items, list) or len(items) > MAX_SELECTIONS:
        raise ValueError(f'最多选择 {MAX_SELECTIONS} 条历史成绩')
    selected = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError('历史成绩格式错误')
        key = (item.get('experiment_id'), item.get('model_id'))
        if not all(isinstance(v, str) and v for v in key) or key in selected:
            raise ValueError('历史成绩不能为空或重复')
        selected.append(key)
    return selected


def _connection(model):
    return (model['id'], *_identity(model), model.get('provider', 'custom'), model.get('base_url', ''))


def _prompt(exp):
    manifest = exp['manifest']
    return {
        'system': manifest['system_prompt'],
        'user': manifest.get('user_prompt', manifest['datasets'][0]['tasks'][0]['question']),
    }


def _history(excluded, datasets, selected, first, identities, prompt_model=None):
    """Read finished runs one at a time. Only retrieve traces for chosen runs."""
    if not datasets:
        return
    with s.connect() as db:
        for row in db.execute("""
                SELECT id, payload FROM objects WHERE kind='experiments'
                AND json_extract(payload,'$.status')='completed'
                ORDER BY json_extract(payload,'$.created_at') DESC,rowid DESC"""):
            eid = row[0]
            if eid in excluded:
                continue
            exp = json.loads(row[1])
            if exp.get('diagnostic'):
                continue
            if not any(d['id'] in datasets for d in exp.get('manifest', {}).get('datasets', [])):
                if not prompt_model or not (_custom_invoice(first) and _custom_invoice(exp)):
                    continue
            if not exp.get('models') or len({m['id'] for m in exp['models']}) != len(exp['models']):
                continue
            count = exp.get('config', {}).get('repeats')
            if type(count) is not int or not 1 <= count <= 20:
                continue
            if exp.get('grading_kind') != first.get('grading_kind') or exp.get(
                'benchmark_commit'
            ) != first.get('benchmark_commit'):
                continue
            # Do not scan trace blobs for runs that only repeat the anchor model.
            if prompt_model:
                exp['models'] = [m for m in exp['models'] if _connection(m) == _connection(prompt_model)]
            else:
                exp['models'] = [m for m in exp['models'] if _identity(m) not in identities]
            if not exp['models']:
                continue
            full = [mid for chosen, mid in selected if chosen == eid]
            rows = db.execute(
                '''
                SELECT CASE WHEN model IN (SELECT value FROM json_each(?)) THEN payload
                       ELSE json_remove(payload,'$.trace','$.answer','$.error') END
                FROM trials WHERE experiment=?''',
                (json.dumps(full), eid),
            )
            exp.setdefault('results', []).extend(json.loads(r[0]) for r in rows)
            yield exp


def _external_versions(exp, dataset_ids):
    """Describe only public version evidence for the datasets in the intersection."""
    manifest = exp['manifest']
    hashes = manifest.get('database_fingerprints', {})
    rows = []
    for ds in manifest['datasets']:
        did = ds['id']
        if did not in dataset_ids:
            continue
        prefix = did + '/'
        databases = ds.get('databases') or {}
        names = {name for name, value in databases.items() if value.get('type') in ('postgres', 'mongodb')}
        names.update(
            k[len(prefix) :]
            for k, v in hashes.items()
            if k.startswith(prefix)
            and isinstance(v, str)
            and v.startswith(('external-snapshot:', 'external-instance:'))
        )
        for name in sorted(names):
            fingerprint = hashes.get(prefix + name, '')
            instance = None
            if isinstance(fingerprint, str) and fingerprint.startswith('external-instance:'):
                value = fingerprint.partition(':')[2]
                if re.fullmatch(r'[\w.+-]{1,80}', value):
                    instance = value
            official = ds.get('source') == 'dab-official'
            revision = ds.get('revision') or (exp.get('benchmark_commit') if official else None)
            if (
                not revision
                and not official
                and isinstance(fingerprint, str)
                and fingerprint.startswith('external-snapshot:')
            ):
                revision = fingerprint.partition(':')[2]
            if (
                not isinstance(revision, str)
                or not re.fullmatch(r'[\w.+-]{1,100}', revision)
                or revision == 'unspecified'
            ):
                revision = None
            dbtype = databases.get(name, {}).get('type')
            rows.append(
                dict(
                    dataset_id=did,
                    dataset=ds.get('name', did),
                    engine={'postgres': 'PostgreSQL', 'mongodb': 'MongoDB'}.get(dbtype, '外部库'),
                    instance=instance,
                    revision=revision,
                    official=official,
                )
            )
    return rows


def _tasks(exp, dataset_id):
    """Compare revision, data hashes, inputs, tasks and expected grading targets.
    Fingerprint only the relevant image when scopes differ on the invoice set.
    """
    manifest = exp['manifest']
    hashes = manifest.get('database_fingerprints', {})
    tasks = {}
    for ds in manifest['datasets']:
        did = ds['id']
        if dataset_id and did != dataset_id:
            continue
        meta = {k: v for k, v in ds.items() if k not in ('tasks', 'created_at', 'name')}
        files = {k: v for k, v in hashes.items() if k.startswith(did + '/') or '/' not in k}
        invoice = ds.get('source') == 'invoice'
        fingerprint = report._digest([meta, None if invoice else files])
        for task in ds['tasks']:
            key = (did, task['id'])
            image = (
                [files.get(did + '/' + page) for page in task['image_ids']]
                if 'image_ids' in task
                else files.get(did + '/' + task['image_id'])
                if invoice
                else None
            )
            if key in tasks:
                raise ValueError('题目快照重复')
            tasks[key] = (task, report._digest([fingerprint, task, image]))
    return tasks


def _custom_invoice(exp):
    manifest = exp.get('manifest', {})
    banks = manifest.get('datasets', [])
    if manifest.get('protocol') != 'invoice-custom-v1' or len(banks) != 1:
        return False
    ds = banks[0]
    digest = ds.get('image_manifest_sha256')
    return bool(
        ds.get('source') == 'invoice'
        and isinstance(digest, str)
        and re.fullmatch('[a-f0-9]{64}', digest)
        and ds['id'] == 'invoice-user-' + digest
        and ds.get('revision') == 'v1-' + digest[:12]
        and manifest.get('image_manifest_sha256') == digest
        and exp.get('protocol_hash') == s.digest(manifest)
    )


def _invoice_keys(exp):
    """Use original keys for scoring, but compare ordered page hashes instead of version-specific URLs."""
    manifest = exp['manifest']
    ds = manifest['datasets'][0]
    hashes = manifest.get('database_fingerprints', {})
    keys = {}
    for t in ds['tasks']:
        pages = [hashes.get(ds['id'] + '/' + image) for image in t.get('image_ids', [])]
        if pages and all(pages):
            task = {k: v for k, v in t.items() if k != 'image_ids'}
            keys[t['id']] = s.digest([ds['name'], ds['fields'], task, pages])
    return keys


def _valid_fields(exp, row, task, did):
    fields = (row.get('grading') or {}).get('fields') or {}
    expected = task.get('expected')
    hashes = exp['manifest'].get('database_fingerprints', {})
    return (
        row.get('status') == 'completed'
        and row.get('grading_kind') == 'invoice'
        and isinstance(expected, dict)
        and bool(expected)
        and set(fields) == set(expected)
        and all(type(f.get('passed')) is bool and f.get('expected') == expected[k] for k, f in fields.items())
        and row['passed'] is all(f['passed'] for f in fields.values())
        and bool(task.get('image_ids'))
        and all(hashes.get(did + '/' + page) for page in task['image_ids'])
    )


def _scored(exp, model, tasks, official, prompt=False):
    """Each eligible question must have exactly one valid score per repeat."""
    seen = defaultdict(set)
    invalid = set()
    for row in exp.get('results', []):
        key = (row.get('dataset_id'), row.get('task_id'))
        if row.get('model_id') != model['id'] or key not in tasks:
            continue
        if (
            not report._matches_trial(row, model, exp['config'], tasks[key][0])
            or row['repeat'] in seen[key]
            or report._score(row, key[0] in official) is None
            or (prompt and not _valid_fields(exp, row, tasks[key][0], key[0]))
        ):
            invalid.add(key)
        else:
            seen[key].add(row['repeat'])
    return {k for k, v in seen.items() if len(v) == exp['config']['repeats']} - invalid


def _differences(left, right, *, ignore_fields=()):
    # A protocol hash covers the whole scope, so compare the configuration and
    # non-scope manifest independently of the question-level match above.
    labels = {
        'architecture': '架构',
        'thinking_mode': '思考模式',
        'thinking_api': '思考参数',
        'thinking_options': '思考参数',
        'thinking_level': '思考等级',
        'thinking_params': '等级参数',
        'repeats': '重复次数',
        'temperature': '温度',
        'max_tokens': '输出上限',
        'max_steps': '步数上限',
        'max_trial_tokens': '单题 Token 停止线',
        'max_batch_calls': '批次调用上限',
        'trial_timeout': '超时',
        'concurrency': '并发数',
        'tools': '工具',
        'python_tool': 'Python 工具',
        'source_fingerprints': '评测代码',
        'system_prompt': '系统提示词',
        'user_prompt': '识别要求',
        'official_validator': '验证器',
    }
    differences = []
    for name in ('config', 'manifest'):
        a, b = left[name], right[name]
        if name == 'manifest' and left.get('grading_kind') == right.get('grading_kind') == 'invoice':
            # v2 originally used the task text directly.
            a, b = ({'user_prompt': x['datasets'][0]['tasks'][0]['question'], **x} for x in (a, b))
        for k in sorted((a.keys() | b.keys()) - {'datasets', 'database_fingerprints', 'benchmark_scope'}):
            if k in ignore_fields:
                continue
            default = 'default' if k == 'thinking_mode' else 1 if k == 'concurrency' else None
            if a.get(k, default) != b.get(k, default):
                differences.append(labels.get(k, '评测协议'))
    for exp in (left, right):
        if not exp.get('protocol_hash') or not exp['manifest'].get('protocol'):
            differences.append('协议记录不完整')
        elif len(exp['protocol_hash']) == 64 and exp['protocol_hash'] != s.digest(exp['manifest']):
            differences.append('快照校验不一致')
    if left['manifest'] == right['manifest'] and left.get('protocol_hash') != right.get('protocol_hash'):
        differences.append('协议摘要')
    return list(dict.fromkeys(differences))


def _identity(model):
    return model.get('model') or model['id'], model.get('version') or ''


def _label(exp, model, differences):
    config = exp['config']
    return {
        'experiment_id': exp['id'],
        'experiment_name': exp.get('batch_name') or exp.get('name') or exp['id'],
        'model_id': model['id'],
        'model_name': model.get('name') or model.get('model') or model['id'],
        'model': model.get('model', ''),
        'version': model.get('version') or '',
        'created_at': exp.get('created_at', ''),
        'experiment_status': exp['status'],
        'architecture': config['architecture'],
        'thinking_level': config.get('thinking_level'),
        'thinking_mode': config.get('thinking_mode', 'default'),
        'repeats': config['repeats'],
        'matched': not differences,
        'differences': differences,
    }


def _group(members, common, warnings, prompt=False):
    """Recompute per-model metrics. Never pool trials or run selection tests."""
    # In prompt comparisons B is the current version and owns the page's question keys.
    first = members[-1 if prompt else 0][0]
    datasets, scope, tasks, tags = [], [], {}, defaultdict(list)
    for ds in first['manifest']['datasets']:
        subset = [t for t in ds['tasks'] if (ds['id'], t['id']) in common]
        if not subset:
            continue
        datasets.append({**ds, 'tasks': subset})
        scope.append(
            {
                'id': ds['id'],
                'name': ds.get('name') or ds['id'],
                'source': ds.get('source'),
                'revision': ds.get('revision'),
                'task_ids': [t['id'] for t in subset],
            }
        )
        for task in subset:
            key = ds['id'], task['id']
            tasks[key] = task
            for tag in {t.strip() for t in task.get('tags') or [] if isinstance(t, str) and t.strip()}:
                tags[tag].append(key)
    models = []
    for exp, model, history, diff in members:
        rows = [
            row
            for row in exp['results']
            if row.get('model_id') == model['id'] and (row.get('dataset_id'), row.get('task_id')) in tasks
        ]
        if prompt:
            original_id = exp['manifest']['datasets'][0]['id']
            current_id = datasets[0]['id']
            if original_id != current_id:
                rows = [
                    {**r, 'dataset_id': current_id}
                    for r in exp['results']
                    if r.get('model_id') == model['id']
                    and r.get('dataset_id') == original_id
                    and (current_id, r.get('task_id')) in tasks
                ]
        metrics, _ = report._measure(model, exp, rows, tasks, exp['config']['repeats'], datasets, tags)
        models.append(
            {
                **metrics,
                **_label(exp, model, diff),
                'history': history,
                **({'ocr_prompt': _prompt(exp), 'invoice_dataset_id': original_id} if prompt else {}),
                'protocol_hash': exp.get('protocol_hash'),
            }
        )
    if any(m['thinking_conflict'] for m in models):
        warnings.append('存在与请求模式不符的推理信号，思考模式以请求为准。')
    ids = list(dict.fromkeys(m['experiment_id'] for m in models))

    def shared(field, fallback=None):
        return models[0][field] if all(m[field] == models[0][field] for m in models) else fallback

    return {
        'group_id': report._digest([[(m['experiment_id'], m['model_id']) for m in models], scope])[:16],
        'architecture': shared('architecture', '混合架构'),
        'thinking_mode': shared('thinking_mode', 'mixed'),
        'thinking_level': shared('thinking_level'),
        'grading_kind': first.get('grading_kind'),
        'benchmark_commit': first.get('benchmark_commit'),
        'protocol_hash': shared('protocol_hash'),
        'experiment_ids': ids,
        'scope': scope,
        **(
            {'question_scope': scopes.describe(datasets, first.get('benchmark_commit'))}
            if first.get('grading_kind') == 'official-dab'
            else {}
        ),
        'question_count': len(common),
        'repeats': shared('repeats'),
        'complete': True,
        'warnings': warnings,
        'models': models,
        'pairs': [],
    }


def build(experiments, body):
    selected = _selection(body.get('selections', []))
    index = body.get('group_index', 0)
    dataset_id = body.get('dataset_id', '')
    if not isinstance(dataset_id, str):
        raise ValueError('数据集编号格式错误')
    bins = report._bins(experiments)
    if type(index) is not int or not 0 <= index < len(bins):
        raise ValueError('请选择有效的报告分组')
    cohort = bins[index][1]
    first = cohort[0]
    anchor = [(e, m, False, []) for e in cohort for m in e['models']]
    prompt_id = body.get('prompt_model_id')
    prompt_model = None
    if prompt_id is not None:
        anchor = [member for member in anchor if member[1]['id'] == prompt_id]
        if len(anchor) != 1 or len(selected) > 1:
            raise ValueError('提示词对比需要指定一个当前模型和至多一条历史成绩')
        first, prompt_model = anchor[0][:2]
        if (
            first.get('grading_kind') != 'invoice'
            or first['config']['architecture'] != 'vision'
            or first['status'] != 'completed'
            or first.get('diagnostic')
            or not prompt_model.get('base_url')
            or not first['manifest'].get('system_prompt')
        ):
            raise ValueError('请选择已完成的正式票据实验进行提示词对比')
    tasks = _tasks(first, dataset_id)
    if not tasks:
        raise ValueError('请选择当前分组中的数据集')
    official = {d['id'] for d in first['manifest']['datasets'] if d.get('source') == 'dab-official'}
    anchor.sort(key=lambda item: item[1]['id'] != body.get('baseline_id'))
    identities = {_identity(m) for _, m, _, _ in anchor}
    available = set(tasks)
    for exp, model, _, _ in anchor:
        available &= _scored(exp, model, tasks, official, bool(prompt_model))
    common = available.copy()
    evidence = _external_versions(first, {k[0] for k in tasks})
    unknown = {row['dataset_id'] for row in evidence if not row['instance']}
    candidates, chosen = [], {}
    excluded = {first['id']} if prompt_model else {e['id'] for e in experiments}
    for exp in _history(excluded, {k[0] for k in available}, selected, first, identities, prompt_model):
        current_id = first['manifest']['datasets'][0]['id']
        original_id = exp['manifest']['datasets'][0]['id']
        revised = prompt_model and original_id != current_id
        if revised:
            if not _custom_invoice(first) or not _custom_invoice(exp):
                continue
            current_pages, old_pages = _invoice_keys(first), _invoice_keys(exp)
            other = _tasks(exp, original_id)
            same = {
                k: v
                for k, v in other.items()
                if (current_id, k[1]) in available
                and k[1] in old_pages
                and old_pages[k[1]] == current_pages.get(k[1])
            }
        else:
            other = _tasks(exp, dataset_id)
            same = {k: tasks[k] for k in available if k in other and tasks[k][1] == other[k][1]}
        if not same:
            continue
        differences = _differences(first, exp, ignore_fields=('image_manifest_sha256',) if revised else ())
        if prompt_model and (
            not differences
            or set(differences) - {'系统提示词', '识别要求'}
            or not exp['manifest'].get('system_prompt')
        ):
            continue
        for model in exp['models']:
            keys = _scored(exp, model, same, official, bool(prompt_model))
            if not keys:
                continue
            if revised:
                keys = {(current_id, tid) for _, tid in keys}
            conditions = differences.copy()
            if any(k[0] in unknown for k in keys):
                conditions.append('外部库实例版本未声明')
            candidates.append(
                {
                    **_label(exp, model, conditions),
                    'question_count': len(keys),
                    'task_keys': [list(k) for k in sorted(keys)],
                }
            )
            key = exp['id'], model['id']
            if key in selected:
                chosen[key] = (exp, model, True, conditions)
                common &= keys
    if len(chosen) != len(selected):
        raise ValueError('所选历史成绩已不可用，或与当前分组没有同版本的可比题目')
    candidates.sort(key=lambda m: (not m['matched'], -m['question_count']))
    matched = all(not m[3] for m in chosen.values())
    warnings = []
    if selected:
        evidence = [r for r in evidence if any(k[0] == r['dataset_id'] for k in common)]
    if evidence:
        if any(not r['instance'] for r in evidence):
            warnings.append(
                '部分外部数据库未单独记录实例版本，请复核实际数据。题库提交号或题集版本只能标识题目来源。'
            )
        else:
            warnings.append('外部库实例版本由部署方声明，需自行核对实际内容。')
    if selected and not common:
        warnings.append('所选模型没有共同判分的题目，请减少选择。')
    elif selected:
        if len(common) < len(tasks):
            warnings.append('仅统计各模型均完整判分的共同题目，结果不代表整个数据集。')
        if prompt_model:
            if any(
                m[0]['manifest']['datasets'][0]['id'] != first['manifest']['datasets'][0]['id']
                for m in chosen.values()
            ):
                warnings.append('跨版本仅比较页序、图像、字段与标准答案一致的票据。')
            warnings.append(
                '同一模型与配置，仅对比共同票据上的提示词版本。服务状态或随机采样也可能影响结果。'
            )
        elif not matched:
            warnings.append('评测条件不同，成绩仅供参考。')
        warnings.append('历史成绩仅作描述性对比，不参与原报告的配对推断。')
    members = anchor + [chosen[k] for k in selected]
    if prompt_model:
        members.reverse()  # Historical prompt is A, current prompt is B.
    return {
        **({'prompt_model_id': prompt_id} if prompt_model else {}),
        'candidates': candidates,
        'external_versions': evidence,
        'anchor_count': len(tasks),
        'available_count': len(available),
        'common_count': len(common),
        'matched': matched,
        'warnings': warnings,
        'group': _group(members, common, warnings, bool(prompt_model)) if selected and common else None,
    }
