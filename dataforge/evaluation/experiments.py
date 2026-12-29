"""Create frozen experiment batches and manage their lifecycle without HTTP."""

import itertools

from dataforge import storage as s
from dataforge.datasets import invoice, official_dab, scopes
from dataforge.models import benchmark, client, endpoints, providers, thinking_levels

from . import engine, python_runtime
from .grading import performance, stats

ARCHES = {
    'single': 'Single-Pass SQL',
    'react': 'ReAct',
    'plan': 'Plan-and-Execute',
    'vision': 'Direct LLM',
    'text': '文本直答',
}


def public_experiment(e, detail=False):
    e = {**e, 'models': [s.public_model(m) for m in e['models']]}
    # Translate only the automatically generated batch suffix, preserving custom titles.
    key = e.get('config', {}).get('architecture')
    legacy = {'single': '单轮 SQL', 'plan': '先规划后执行'}.get(key)
    if legacy and e.get('batch_name'):
        old = e['batch_name'] + ' · ' + legacy
        if e.get('name') == old or e.get('name', '').startswith(old + ' · '):
            e['name'] = e['batch_name'] + ' · ' + ARCHES[key] + e['name'][len(old) :]
    if key == 'benchmark':
        if detail:
            e['results'] = [benchmark.with_distribution(r) for r in e.get('results', [])]
            e['request_usage'] = benchmark.request_usage(e)
        else:
            e.pop('results', None)
            e.pop('manifest', None)
        e.pop('calibration', None)
        return e
    if e['status'] == 'running':
        if detail:
            live = engine.live_trials(e['id'], True)
            e.update(live_trials=live, active_count=len(live))
            if live:
                e.update(
                    current={k: v for k, v in live[0].items() if k != 'trace'}, live_trace=live[0]['trace']
                )
        else:
            e['active_count'] = engine.live_trials(e['id'])
    if detail:
        if e.get('config', {}).get('max_batch_calls'):
            e['batch_calls'] = s.batch_calls(e)
        if e.get('grading_kind') == 'official-dab':
            e['question_scope'] = scopes.describe(e['manifest']['datasets'], e.get('benchmark_commit'))
        e['performance'] = performance(e.get('results', []))
    else:
        e = {k: v for k, v in e.items() if k not in ('manifest', 'results', 'live_trace')}
    return e


def unique_ids(value, label):
    if (
        not isinstance(value, list)
        or not value
        or any(not isinstance(x, str) or not x for x in value)
        or len(set(value)) != len(value)
    ):
        raise ValueError(label + '不能为空或重复')
    return value


def create_experiment(body):
    return create_batch(body, standalone=True)['experiments'][0]


def _check_snapshots(body, models, datasets):
    # Compare the exact records that will be frozen, before filtering tasks.
    # CLI and older API clients can still submit IDs without a browser preview.
    if 'snapshots' not in body:
        return
    reviewed = body['snapshots']
    changed = []
    for key, label, records in (('models', '模型连接', models), ('datasets', '题集', datasets)):
        expected = {r['id']: s.digest(r) for r in records}
        if not isinstance(reviewed, dict) or reviewed.get(key) != expected:
            changed.append(label)
    if changed:
        raise ValueError('、'.join(changed) + '已变更，请关闭窗口并刷新后重新核对。未创建实验。')


def _submission(body, kind):
    if 'submission_id' not in body:
        return None
    token = body['submission_id']
    if (
        not isinstance(token, str)
        or len(token) not in (16, 32)
        or any(c not in '0123456789abcdef' for c in token)
    ):
        raise ValueError('提交编号无效')
    return token, s.digest([kind, body])


def create_benchmark(body):
    if engine.source_fingerprints() != engine.LOADED_SOURCE_FINGERPRINTS:
        raise ValueError('服务端代码已更新，请重启服务后创建实验')
    config = benchmark.configuration(body)
    model = s.get('models', body['id'])
    _check_snapshots(body, [model], [])
    if model.get('private_endpoint'):
        if body.get('confirm') is not True or 'snapshots' not in body or not body.get('submission_id'):
            raise ValueError('私有端点压测需要核对版本并确认请求量')
        endpoints.check(
            model, limit=config['max_tokens'], inputs=max(config['targets']), stream=True, usage=True
        )
    if not s.model_key(model):
        raise ValueError('请先配置 API Key')
    record = benchmark.experiment(model, config, str(body.get('name') or ''))
    record['manifest']['source_fingerprints'] = engine.LOADED_SOURCE_FINGERPRINTS
    record['protocol_hash'] = s.digest(record['manifest'])
    (record,) = s.save_trials_batch([record], submission=_submission(body, 'benchmark'))
    engine.WAKE.set()
    return public_experiment(record)


def _diagnostic(source, datasets):
    """Reference prior immutable questions without copying any result into a new run."""
    if source is None:
        return None
    if not isinstance(source, dict) or source.get('kind') not in (
        'wrong',
        'errors',
        'regressions',
        'selection',
    ):
        raise ValueError('诊断复跑来源无效')
    ids = unique_ids(source.get('experiment_ids'), '来源实验')
    if len(ids) > 2:
        raise ValueError('诊断复跑只接受一个实验或一对实验')

    def frozen_keys(items):
        return {(d['id'], d.get('revision'), t['id'], s.digest(t)) for d in items for t in d['tasks']}

    chosen = frozen_keys(datasets)
    for ident in ids:
        previous = s.get('experiments', ident, detail=False)
        original = frozen_keys(previous['manifest'].get('datasets', []))
        if not chosen or not chosen <= original:
            raise ValueError('诊断复跑只能选择来源实验中的题目。扩大范围请另建实验。')
    return {'experiment_ids': ids, 'kind': source['kind']}


class BatchValidationError(ValueError):
    """Local preparation failed before any attempt to admit the batch."""


def create_batch(body, standalone=False, *, provision_all=False, before_commit=None):
    try:
        experiments, batch_id, name, submission = _prepare_batch(body, standalone, provision_all)
    except ValueError as exc:
        raise BatchValidationError(str(exc)) from exc
    experiments = s.save_trials_batch(experiments, submission=submission, before_commit=before_commit)
    engine.WAKE.set()
    return {
        'id': experiments[0].get('batch_id', batch_id),
        'name': name,
        'experiments': [public_experiment(e) for e in experiments],
    }


def _prepare_batch(body, standalone, provision_all):
    if engine.source_fingerprints() != engine.LOADED_SOURCE_FINGERPRINTS:
        raise ValueError('服务端代码已更新，请重启服务后创建实验')
    architectures = unique_ids(
        [body.get('architecture', 'react')] if standalone else body.get('architectures'), '架构'
    )
    if not set(architectures) <= set(ARCHES):
        raise ValueError('未知架构')
    requested = body.get('thinking_mode', 'default')
    if requested == 'compare' and not standalone and not provision_all:
        modes = ('off', 'on')
    elif isinstance(requested, str) and requested in client.THINKING_MODES:
        modes = (requested,)
    else:
        raise ValueError('思考模式无效，对比模式需要创建批次')
    adapter = body.get('thinking_api', 'template')
    if requested not in ('default', 'level') and adapter not in ('template', 'direct', 'auto'):
        raise ValueError('请选择支持的思考参数格式')
    model_ids = unique_ids(body.get('model_ids'), '模型')
    dataset_ids = unique_ids(body.get('dataset_ids'), '数据集')
    models = [s.get('models', i) for i in model_ids]
    if 'thinking_api' not in body and any(m.get('provider', 'custom') != 'custom' for m in models):
        adapter = 'auto'
    if requested == 'level':
        adapter = 'level'
        thinking_levels.compile_level(body.get('thinking_level'), body.get('thinking_params'), model_ids)
    elif 'thinking_params' in body or 'thinking_level' in body:
        raise ValueError('请切换到思考等级模式后再填写等级参数')
    if provision_all:
        # Only the local provisioning CLI calls this path. Never derive the flag from HTTP input.
        datasets, fingerprints = official_dab.planned_catalog()
        if dataset_ids != [d['id'] for d in datasets] or body.get('task_ids') or standalone:
            raise ValueError('分批准备需要完整官方题库')
    else:
        datasets = [s.get('datasets', i) for i in dataset_ids]
    _check_snapshots(body, models, datasets)
    if any(ds.get('project_source') for ds in datasets) and (
        body.get('project_egress') is not True or 'snapshots' not in body
    ):
        raise ValueError('项目题集需要单独核对模型与题集快照并确认本次评测外发。')
    official_flags = [d.get('source') == 'dab-official' for d in datasets]
    text_flags = [d.get('source') == 'scenario-text' for d in datasets]
    direct_text = any(text_flags)
    if direct_text and (not all(text_flags) or architectures != ['text'] or body.get('python_tool')):
        raise ValueError('文本题集只能使用文本直答，请与表格或票据分开评测')
    if not direct_text and 'text' in architectures:
        raise ValueError('文本直答仅支持文本场景题集')
    vision = any(d.get('source') == 'invoice' for d in datasets)
    if vision and (len(datasets) != 1 or architectures != ['vision'] or body.get('python_tool')):
        raise ValueError('发票需使用 Direct LLM 单独评测，不使用数据库或 Python 工具')
    if not vision and 'vision' in architectures:
        raise ValueError('Direct LLM 当前仅支持发票识别')
    if not vision and 'ocr_prompt' in body:
        raise ValueError('只有 Direct LLM 支持自定义识别提示词')
    prompt = (
        invoice.validate_prompt(body.get('ocr_prompt', invoice.default_prompt(datasets[0])))
        if vision
        else None
    )
    if any(official_flags) and not all(official_flags):
        raise ValueError('官方 DAB 子集请单独运行，不与自测或自定义数据混合计分')
    if any(not s.model_key(m) for m in models):
        raise ValueError('所选模型尚未配置 API Key')
    # No loop budget unless explicitly requested. The per-trial deadline always applies.
    steps = body.get('max_steps')
    if isinstance(steps, str):
        steps = int(steps) if steps.strip() else None
    if steps is not None and (type(steps) is not int or steps < 1):
        raise ValueError('循环轮数上限请留空或填写正整数')
    concurrency = body.get('concurrency', 1)
    if type(concurrency) is not int or not 1 <= concurrency <= engine.MAX_CONCURRENCY:
        raise ValueError(f'并发数应为 1–{engine.MAX_CONCURRENCY} 的整数')
    cfg = {
        'concurrency': concurrency,
        'repeats': int(body.get('repeats', 1)),
        'max_steps': steps,
        'temperature': float(body.get('temperature', 0)),
        'max_tokens': int(body.get('max_tokens', 4096)),
        'trial_timeout': int(body.get('trial_timeout', 600)),
    }
    for key, label in [('max_trial_tokens', '单题累计 Token'), ('max_batch_calls', '批次调用次数')]:
        value = body.get(key)
        if value is not None:
            if type(value) is not int or not 1 <= value <= 2_147_483_647:
                raise ValueError(label + '上限请留空或填写正整数（最多 2,147,483,647）')
            cfg[key] = value
    if not 1 <= cfg['repeats'] <= 20:
        raise ValueError('重复次数应为 1–20')
    if (
        not 0 <= cfg['temperature'] <= 2
        or not 128 <= cfg['max_tokens'] <= 16384
        or not 10 <= cfg['trial_timeout'] <= 1800
    ):
        raise ValueError('采样参数或超时超出范围')
    for model in models:
        endpoints.check(
            model, limit=cfg['max_tokens'], vision=vision, tools=bool({'plan', 'react'} & set(architectures))
        )
    selected = body.get('task_ids', {})
    if vision or direct_text:
        cfg['max_steps'] = 1
    if not isinstance(selected, dict) or set(selected) - set(dataset_ids):
        raise ValueError('题目与数据集不匹配')
    if body.get('python_tool') and any(a != 'single' for a in architectures) and not python_runtime.AVAILABLE:
        raise ValueError(python_runtime.RUNTIME)
    for ds in datasets:
        if ds['id'] in selected:
            ids = unique_ids(selected[ds['id']], '题目')
            ds['tasks'] = [t for t in ds['tasks'] if t['id'] in ids]
            if len(ds['tasks']) != len(ids):
                raise ValueError('所选题目不在数据集中')
        if not provision_all and ds.get('source') == 'dab-official':
            official_dab.check_submission(ds)
    if 'single' in architectures and any(
        c['type'] == 'mongodb' for d in datasets for c in d['databases'].values()
    ):
        raise ValueError('Single-Pass SQL 不支持 MongoDB，请选择 ReAct 或 Plan-and-Execute')
    total = sum(len(d['tasks']) for d in datasets) * len(models) * cfg['repeats']
    if vision and datasets[0].get('visual'):
        ds = datasets[0]
        if (
            not ds['visual']['allow_images']
            or body.get('image_egress') != ds['image_manifest_sha256']
            or 'snapshots' not in body
        ):
            raise ValueError('图文问答需要发布时允许图片外发，并按本次模型和图片版本重新确认。')
        if prompt != invoice.default_prompt(ds):
            raise ValueError('图文问答必须使用发布时核对的题面和输出要求。')
        planned = total * len(modes)
        if cfg.get('max_batch_calls', planned) < planned:
            raise ValueError('批次调用上限不足以完成本次图文问答。')
        cfg.setdefault('max_batch_calls', planned)
    if total > 10000:
        raise ValueError('单个实验最多 10000 次运行')
    diagnostic = _diagnostic(body.get('diagnostic'), datasets)
    batch_id = s.uid()
    name = str(body.get('name') or '未命名实验').strip()[:120]
    if not provision_all:
        fingerprints = engine.expected_fingerprints(datasets)
    variants = [None]
    if 'prompt_versions' in body:
        from . import prompts

        if (
            standalone
            or provision_all
            or not direct_text
            or len(models) != 1
            or len(datasets) != 1
            or selected
            or modes != ('default',)
            or cfg['repeats'] != 1
            or len(body.get('snapshots', {})) != 2
        ):
            raise ValueError('自定义提示词仅支持独立文本对照批次')
        variants = body['prompt_versions']
        expected = prompts._pair(
            dict(
                model=model_ids[0],
                dataset=dataset_ids[0],
                versions=variants,
                max_tokens=cfg['max_tokens'],
                max_batch_calls=cfg.get('max_batch_calls'),
            )
        )
        if {k: v for k, v in body.items() if k != 'submission_id'} != expected:
            raise ValueError('提示词对照配置已改变')
    experiments = []
    for architecture, mode, version in itertools.product(architectures, modes, variants):
        config = {
            **cfg,
            'architecture': architecture,
            'python_tool': bool(body.get('python_tool')) and architecture != 'single',
        }
        config.update(thinking_mode=mode, thinking_api=adapter if mode != 'default' else None)
        if mode == 'level':
            config.update(thinking_level=body['thinking_level'], thinking_params=body['thinking_params'])
        manifest = (
            engine.manifest(config, datasets, fingerprints, ocr_prompt=prompt)
            if vision
            else engine.manifest(config, datasets, fingerprints)
        )
        if config['thinking_api'] == 'auto':
            manifest['thinking_options'] = {m['id']: providers.options(m, mode) for m in models}
        exp = {
            'id': s.uid(),
            'name': name,
            'created_at': s.now(),
            'status': 'queued',
            'config': config,
            'models': models,
            'manifest': manifest,
            'protocol_hash': s.digest(manifest),
            'total': total,
            'results': [],
            'stats': stats([]),
            'cancel_requested': False,
            'grading_kind': 'invoice' if vision else 'official-dab' if all(official_flags) else 'custom',
            'benchmark_commit': official_dab.PINNED_COMMIT if all(official_flags) else None,
        }
        if version:
            manifest.update(
                protocol='custom-text-prompt-v1',
                system_prompt='[private]',
                prompt_version=version,
                renderer=prompts.RENDERER,
                harness_alignment='Private versioned text template',
            )
            exp.update(
                protocol_hash=s.digest(manifest), prompt_version=version, prompt_side='AB'[len(experiments)]
            )
        if diagnostic:
            exp['diagnostic'] = diagnostic
        if provision_all:
            exp['provision_all'] = True
        if not standalone:
            exp.update(batch_id=batch_id, batch_name=name, name=name + ' · ' + ARCHES[architecture])
        if version:
            exp['name'] += ' · ' + exp['prompt_side'] + ' ' + version[:10]
        if mode != 'default':
            exp['name'] += (
                ' · '
                + client.THINKING_MODES[mode]
                + (' ' + config['thinking_level'] if mode == 'level' else '')
            )
        experiments.append(exp)
    return experiments, batch_id, name, _submission(body, 'experiment' if standalone else 'batch')


def delete_experiments(ids):
    ids = unique_ids(ids, '实验 ID')
    with s.LOCK, s.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        groups = set()
        for ident in ids:
            row = db.execute(
                """SELECT json_extract(payload,'$.status'),json_extract(payload,'$.batch_id')
                              FROM objects WHERE kind='experiments' AND id=?""",
                (ident,),
            ).fetchone()
            if not row:
                raise ValueError('实验记录已变更，请刷新后重试')
            if row[0] not in ('completed', 'failed', 'cancelled', 'interrupted'):
                raise ValueError('运行中或排队中的实验不能删除，请先取消并等待结束')
            groups.add(row[1] or ident)
        if len(groups) != 1:
            raise ValueError('一次只能删除同一批次的记录')
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='blind_rounds'").fetchone():
            db.executemany(
                'DELETE FROM blind_votes WHERE round IN (SELECT id FROM blind_rounds WHERE experiment=?)',
                [(i,) for i in ids],
            )
            db.executemany('DELETE FROM blind_rounds WHERE experiment=?', [(i,) for i in ids])
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='judge_reviews'").fetchone():
            db.executemany('DELETE FROM judge_reviews WHERE experiment=?', [(i,) for i in ids])
        db.executemany('DELETE FROM trials WHERE experiment=?', [(i,) for i in ids])
        db.executemany("DELETE FROM objects WHERE kind='experiments' AND id=?", [(i,) for i in ids])
        key = next(iter(groups))
        db.execute(
            """DELETE FROM call_budgets WHERE batch=? AND NOT EXISTS (
                SELECT 1 FROM objects WHERE kind='experiments'
                AND coalesce(json_extract(payload,'$.batch_id'),id)=?)""",
            (key, key),
        )
    return {'count': len(ids)}


def cancel(ident, batch=False):
    with s.LOCK:
        targets = (
            [e for e in s.history() if e.get('batch_id') == ident and ident]
            if batch
            else [s.get('experiments', ident, detail=False)]
        )
        active = [e for e in targets if e['status'] in ('queued', 'running', 'interrupted')]
        if not active:
            raise ValueError('没有可取消的实验')
        for e in active:
            update = {'cancel_requested': True}
            if e['status'] != 'running':
                update.update(status='cancelled', finished_at=s.now())
            s.patch('experiments', e['id'], update)
            if e.get('grading_kind') == 'benchmark':
                benchmark.stop(e['id'])
    return {'ok': True, 'count': len(active)}


def resume(ident):
    with s.LOCK:
        exp = s.get('experiments', ident, detail=False)
        if exp['status'] != 'interrupted':
            raise ValueError('仅可继续意外中断的实验')
        if (
            engine.source_fingerprints() != exp['manifest'].get('source_fingerprints')
            or engine.source_fingerprints() != engine.LOADED_SOURCE_FINGERPRINTS
        ):
            raise ValueError('运行代码已变更，请复制配置后创建新实验')
        saved = s.patch(
            'experiments',
            ident,
            {
                'status': 'queued',
                'resumed_at': s.now(),
                'error': None,
                'cancel_requested': False,
                'current': None,
                'live_trace': [],
            },
        )
    engine.WAKE.set()
    return public_experiment(saved)
