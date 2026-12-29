"""Allowlisted catalog, bounded experiment proposals and aggregated trial results."""

from typing import Literal

from pydantic import Field

from dataforge import storage as s
from dataforge.datasets import invoice
from dataforge.evaluation import engine, experiments, grading
from dataforge.reports.analysis_report import question_scores

from .registry import Args, Id, tool


class Page(Args):
    offset: int = Field(default=0, ge=0, le=100000)
    limit: int = Field(default=20, ge=1, le=50)


class Catalog(Page):
    resource: Literal['models', 'datasets', 'both'] = 'both'


class Dataset(Page):
    dataset_id: Id


def architectures(ds):
    if ds.get('source') == 'scenario-text':
        return ['text']
    if ds.get('source') == 'invoice':
        return ['vision']
    mongo = any(c['type'] == 'mongodb' for c in ds.get('databases', {}).values())
    return ['react', 'plan'] if mongo else ['single', 'react', 'plan']


def dataset_info(ds):
    return dict(
        dataset_id=ds['id'],
        name=ds['name'],
        task_count=len(ds['tasks']),
        source=ds.get('source', 'custom'),
        architectures=architectures(ds),
    )


def model_info(model):
    return dict(
        model_id=model['id'], name=model['name'], model=model['model'], ready=s.public_model(model)['has_key']
    )


def available(ds):
    return ds['id'] != 'invoice-zh-v1' and (ds['id'] != invoice.DATASET or not s.fixed_invoice_warning(True))


def page(items, args):
    return items[args.offset : args.offset + args.limit]


@tool('catalog', '浏览模型和数据集')
def lab_catalog(grant, args: Catalog):
    """分页查看已配置的模型、可用数据集及支持的架构。使用返回的 ID，只有 ready 的模型可以评测。"""
    result = {}
    if args.resource != 'datasets':
        models = s.all_of('models')
        result.update(model_count=len(models), models=[model_info(m) for m in page(models, args)])
    if args.resource != 'models':
        datasets = [ds for ds in s.all_of('datasets') if available(ds)]
        result.update(dataset_count=len(datasets), datasets=[dataset_info(ds) for ds in page(datasets, args)])
    return result


@tool('catalog', '查看题目范围')
def dataset_outline(grant, args: Dataset):
    """分页列出题目 ID 和标签，供选题使用。不含题面、参考答案或源文件。"""
    ds = s.get('datasets', args.dataset_id)
    if not available(ds):
        raise ValueError('数据集暂时不可用')
    return {
        **dataset_info(ds),
        'tasks': [dict(task_id=t['id'], tags=t.get('tags', [])[:10]) for t in page(ds['tasks'], args)],
    }


class Plan(Args):
    name: str = Field(min_length=1, max_length=100)
    dataset_id: Id = Field(description='已发布的数据集 ID')
    model_ids: list[Id] = Field(min_length=1, max_length=8, description='按顺序评测，首个为对比基准')
    task_ids: list[Id] = Field(default_factory=list, max_length=500, description='留空选全题集')
    architectures: list[Literal['single', 'react', 'plan', 'text', 'vision']] = Field(
        default_factory=list, max_length=3, description='默认按数据集自动选择一种架构'
    )
    thinking_mode: Literal['default', 'off', 'on', 'compare'] = 'default'
    thinking_api: Literal['auto', 'template', 'direct'] = Field(default=None, description='思考开关请求格式')
    repeats: int = Field(default=1, ge=1, le=10)
    concurrency: int = Field(default=1, ge=1, le=min(engine.MAX_CONCURRENCY, 8))
    max_steps: int = Field(default=5, ge=1, le=16, description='每次 ReAct 或规划后的最大执行步数')
    max_tokens: int = Field(default=2048, ge=128, le=8192, description='单次请求最大输出 Token')
    max_batch_calls: int = Field(
        default=None, ge=1, le=10000, description='全批次请求上限，默认按运行量推算，最多 10000'
    )


def prepare(args):
    ids = experiments.unique_ids(args.model_ids, '模型')
    models = [s.get('models', ident) for ident in ids]
    if not all(s.public_model(m)['has_key'] for m in models):
        raise ValueError('请选择已配置密钥的模型')
    ds = s.get('datasets', args.dataset_id)
    if not available(ds):
        raise ValueError('数据集暂时不可用')
    if ds.get('project_source'):
        raise ValueError('请在工作台核对项目题集和模型，单独确认本次评测外发。')
    supported = architectures(ds)
    arches = experiments.unique_ids(args.architectures or supported[:1], '架构')
    if not set(arches) <= set(supported):
        raise ValueError('所选数据集支持的架构为 ' + '、'.join(supported))
    if args.task_ids:
        selected = experiments.unique_ids(args.task_ids, '题目')
        if not set(selected) <= {t['id'] for t in ds['tasks']}:
            raise ValueError('请从 dataset_outline 返回的范围内选择题目')
    count = len(args.task_ids) or len(ds['tasks'])
    runs = count * len(ids) * args.repeats
    modes = 2 if args.thinking_mode == 'compare' else 1
    total = runs * len(arches) * modes
    if not 1 <= total <= 10000:
        raise ValueError('智能体每批可安排 1–10000 次运行，请缩小题目或模型范围')
    calls = {'single': 1, 'text': 1, 'vision': 1, 'react': args.max_steps, 'plan': args.max_steps + 1}
    upper = runs * modes * sum(calls[a] for a in arches)
    budget = min(upper, args.max_batch_calls or 10000)
    # Planning always consumes one call before the first execution step.
    minimum = total + (runs * modes if 'plan' in arches else 0)
    if budget < minimum:
        raise ValueError(f'完整覆盖至少需要 {minimum} 次请求，请提高调用上限或缩小范围')
    config = dict(
        name=args.name,
        model_ids=ids,
        dataset_ids=[ds['id']],
        architectures=arches,
        task_ids={ds['id']: args.task_ids} if args.task_ids else {},
        repeats=args.repeats,
        thinking_mode=args.thinking_mode,
        max_steps=args.max_steps,
        max_tokens=args.max_tokens,
        max_trial_tokens=32768,
        max_batch_calls=budget,
        concurrency=args.concurrency,
        trial_timeout=300,
        temperature=0,
    )
    if args.thinking_api and args.thinking_mode != 'default':
        config['thinking_api'] = args.thinking_api
    preview = dict(
        name=args.name,
        thinking_api=config.get('thinking_api'),
        models=[model_info(m) for m in models],
        dataset=dataset_info(ds),
        task_count=count,
        task_ids=args.task_ids,
        architectures=arches,
        thinking_mode=args.thinking_mode,
        repeats=args.repeats,
        trials=total,
        max_batch_calls=budget,
        max_tokens=args.max_tokens,
        max_steps=args.max_steps,
        concurrency=args.concurrency,
        budget_may_stop=upper > budget,
        author_overlap=[
            m['name']
            for m in models
            if any(a.get('id') == m['id'] or a.get('model') == m['model'] for a in ds.get('authors', []))
        ],
    )
    # The user sees the exact destinations being approved. Agent-facing receipts
    # never include service addresses, pricing settings or credentials.
    private = dict(
        config=config, fingerprint=s.digest([models, ds]), destinations=[m['base_url'] for m in models]
    )
    return private, preview


@tool('experiments', '申请启动评测', writes=True)
def request_experiment(grant, args: Plan):
    """针对一个已发布数据集申请模型对比实验。先看 lab_catalog。仅生成限额预览，用户在平台确认后才会运行。"""
    private, preview = prepare(args)
    return grant.request('run', private, preview)


def start(grant, payload):
    config = payload['config']
    # Model edits and dataset writes use this same lock. Bind the approval to
    # the exact records seen at preview, including endpoint and encrypted key.
    with s.LOCK:
        models = [s.get('models', ident) for ident in config['model_ids']]
        ds = s.get('datasets', config['dataset_ids'][0])
        if payload['fingerprint'] != s.digest([models, ds]) or not available(ds):
            raise ValueError('模型或数据集已变更，请重新申请评测')
        batch = experiments.create_batch(config)
    ids = [e['id'] for e in batch['experiments']]
    grant.experiments.update(ids)
    return dict(batch_id=batch['id'], experiment_ids=ids, name=batch['name'])


class Experiment(Args):
    experiment_id: Id


def _read(grant, ident, *, detail=False):
    if ident not in grant.experiments and 'reports' not in grant.scopes:
        raise ValueError('只能读取当前连接启动的实验')
    exp = s.get('experiments', ident, detail=detail)
    if exp.get('grading_kind') == 'benchmark':
        raise ValueError('并发测试请在实验记录中查看')
    return exp


def _summary(exp):
    stats = exp.get('stats') or {}
    return dict(
        experiment_id=exp['id'],
        name=exp['name'],
        created_at=exp['created_at'],
        status=exp['status'],
        total=exp['total'],
        completed=stats.get('completed', 0),
        scored=stats.get('scored', 0),
        models=[m['name'] for m in exp['models']],
        architecture=exp['config']['architecture'],
        thinking_mode=exp['config'].get('thinking_mode'),
        max_batch_calls=exp['config'].get('max_batch_calls'),
    )


@tool('reports', '查找历史实验')
def list_experiments(grant, args: Page):
    """按时间倒序列出本工作台评测实验概要，不含并发测试。"""
    experiments = [e for e in s.history() if e.get('grading_kind') != 'benchmark']
    return dict(total=len(experiments), experiments=[_summary(e) for e in page(experiments, args)])


@tool('catalog', '查询实验进度')
def experiment_status(grant, args: Experiment):
    """查看本连接启动的实验进度。有历史报告权限时也可按 ID 查询其他实验。"""
    return _summary(_read(grant, args.experiment_id))


@tool('catalog', '对比模型结果')
def compare_models(grant, args: Experiment):
    """返回获授权实验内的模型通过率、耗时、吞吐、费用和配对差值。进行中的结果不能作为最终结论。"""
    exp = _read(grant, args.experiment_id, detail=True)
    result = engine.compare(exp)
    timings = grading.performance(exp.get('results', []))
    for model in result['models']:
        model.pop('by_dataset', None)
        model['performance'] = timings.get(model['model_id'])
    return {**_summary(exp), **result}


class Outcomes(Page):
    experiment_id: Id
    model_id: Id
    baseline_id: Id = Field(default=None, description='可选，默认取实验首个模型，和目标相同时不计算差值')
    focus: Literal['all', 'wrong', 'loss', 'errors'] = 'all'


@tool('catalog', '查看逐题得分')
def question_outcomes(grant, args: Outcomes):
    """分页获取题号、标签和评分统计。wrong 是实际答错，loss 是配对得分下降，errors 是执行或判分异常。无题面、答案或日志。"""
    exp = _read(grant, args.experiment_id, detail=True)
    baseline_id = args.baseline_id or exp['models'][0]['id']
    scores = question_scores(exp, args.model_id)
    base = question_scores(exp, baseline_id) if baseline_id != args.model_id else {}
    tasks = {(d['id'], t['id']): t for d in exp['manifest']['datasets'] for t in d['tasks']}
    items = []
    for key, question in scores.items():
        values, failures = question['scores'], question['errors']
        wrong = sum(x == 0 and i not in failures for i, x in enumerate(values))
        errors = sum(f not in ('已取消', '未评分') for f in failures.values())
        diffs = [
            b - a
            for a, b in zip(base.get(key, {}).get('scores', []), values)
            if a is not None and b is not None
        ]
        delta = sum(diffs) / len(diffs) if diffs else None
        if args.focus != 'all' and not {'wrong': wrong, 'errors': errors, 'loss': sum(diffs) < 0}[args.focus]:
            continue
        items.append(
            dict(
                dataset_id=key[0],
                task_id=key[1],
                tags=(tasks[key].get('tags') or [])[:10],
                scored=sum(x is not None for x in values),
                passed=values.count(1),
                wrong=wrong,
                errors=errors,
                paired=len(diffs),
                delta=delta,
            )
        )
    return dict(
        experiment_id=exp['id'],
        status=exp['status'],
        model_id=args.model_id,
        baseline_id=baseline_id,
        repeats=exp['config']['repeats'],
        total=len(items),
        questions=page(items, args),
    )


@tool('experiments', '申请取消实验', writes=True)
def request_cancel(grant, args: Experiment):
    """只可申请取消本连接启动且未结束的单个实验，平台确认后生效。"""
    if args.experiment_id not in grant.experiments:
        raise ValueError('只能申请取消本连接创建的实验')
    exp = _read(grant, args.experiment_id)
    if exp['status'] not in ('running', 'queued', 'interrupted'):
        raise ValueError('实验已结束')
    return grant.request('cancel', args.model_dump(), _summary(exp))


def cancel(grant, payload):
    if payload['experiment_id'] not in grant.experiments:
        raise ValueError('实验不属于当前连接')
    experiments.cancel(payload['experiment_id'])
    return dict(experiment_id=payload['experiment_id'], cancellation_requested=True)
