"""One bounded AutoML job. Rank on inner folds; fit the winning recipe on the outer train set."""

import math
import time

from . import automl
from .catalog import CATALOG
from .data import check_partition, inner_splits, prepare_partition, profile, source_split, split_fingerprint


def partitions(config, data):
    raw = source_split(config, data)
    # The candidate methods all consume the same tabular features. Fit each fold's encoder once,
    # with no holdout rows, and keep the arrays in this isolated worker until selection is done.
    folds = [prepare_partition(config, part) for part in inner_splits(raw, config['split']['folds'])]
    return raw, folds


def validate_trial(trial, folds, outer):
    if trial.get('interactions'):
        for x, _, train, _, meta in [*folds, outer]:
            width = x.shape[1]
            size = len(train) + meta.get('resampling', {}).get('added', 0)
            if width < 2 or width > 24 or size * width * (width + 1) // 2 > 2_000_000:
                raise ValueError('二阶交互需要每折 2–24 个编码特征，展开后不超过 200 万个训练值')
    for i, fold in enumerate(folds, 1):
        try:
            check_partition(trial, fold)
        except ValueError as exc:
            raise ValueError(f'第 {i} 折，{exc}') from None
    # A method may fit each smaller fold, yet exceed its sample cap on the final training set.
    check_partition(trial, outer)


def preview(config, data):
    raw, folds = partitions(config, data)
    outer = prepare_partition(config, raw)
    planned = []
    for settings in automl.candidates(config):
        row = dict(settings=settings)
        try:
            candidate = dict(config, **settings)
            validate_trial(candidate, folds, outer)
        except ValueError as exc:
            row['error'] = str(exc)[:160]
        planned.append(row)
    return dict(profile=profile(outer[-1]), planned=planned)


def rank(trials, minimize):
    good = [t for t in trials if t['status'] == 'done']
    good.sort(key=lambda t: (t['mean'] if minimize else -t['mean'], t['std'], t['id']))
    for index, row in enumerate(good, 1):
        row['rank'] = index
    return good[0]['id'] if good else None


def select_model(config, data, report, stage=None, leaderboard=None):
    from . import adaptive
    from .classic import fit_classic
    from .run import cross_validate, fit_torch

    def notice(message):
        if stage:
            stage(message)

    def engine(name):
        return fit_torch if CATALOG[name]['engine'] == 'torch' else fit_classic

    def publish():
        board['elapsed'] = time.monotonic() - started
        if leaderboard:
            leaderboard(board)

    search = config['automl']
    goal = search['metric']
    planned = automl.candidates(config)
    started = time.monotonic()
    if search['neural_device'] == 'cuda':
        import torch

        if not torch.cuda.is_available():
            raise ValueError('GPU 已离线，请检查设备后重新提交')
    notice('AutoML · 正在准备训练集内交叉验证')
    raw, folds = partitions(config, data)
    outer = prepare_partition(config, raw)
    evidence = dict(split=config['split'], split_sha256=split_fingerprint(raw[2], raw[3]))
    results = []
    board = dict(
        metric=goal,
        minimize=goal in automl.MINIMIZE,
        planned=len(planned),
        trials=results,
        folds=len(folds),
        stop='completed',
        winner=None,
    )
    scores_by_id = {}
    pool = automl.pool(config) if search['strategy'] == 'bayes' else None
    cache = {}
    for number, setting in enumerate(planned, 1):
        if results and time.monotonic() - started >= search['seconds']:
            board['stop'] = 'time'
            break
        if pool and not setting.get('blend'):
            setting = adaptive.choose(pool, results, search)
        name = setting['algorithm']
        title = f'AutoML · {number} / {len(planned)} · {CATALOG[name]["name"]}'
        notice(title)
        trial = dict(config, **setting)
        row = dict(id=number, settings=setting)
        trial_started = time.monotonic()
        try:
            validate_trial(trial, folds, outer)
            messages = iter(range(1, len(folds) + 1))

            def step(_):
                fold = next(messages, None)
                if fold:
                    notice(f'{title} · 第 {fold} / {len(folds)} 折')

            values = []
            fit = engine(name)
            if search.get('blend'):
                fit = adaptive.evaluator(setting, results, cache, fit, values)
            cv = cross_validate(trial, fit, folds, evidence, step)
            target = cv['summary'].get(goal)
            if not target or not all(math.isfinite(v) for v in target.values()):
                raise ValueError('部分折的优化指标不可计算，请检查标签分布或更换指标')
            scores_by_id[number] = cv
            row.update(
                status='done',
                mean=target['mean'],
                std=target['std'],
                summary=cv['summary'],
                fold_scores=[r['metrics'][goal] for r in cv['folds']],
                warning=next((r['warning'] for r in cv['folds'] if r.get('warning')), None),
            )
        except ValueError as exc:
            row.update(status='failed', error=str(exc)[:160])
        except (MemoryError, KeyboardInterrupt):
            raise
        except Exception:
            # Estimator diagnostics may contain private feature values or local paths.
            row.update(status='failed', error='候选训练失败，请检查资源和参数')
        row['seconds'] = time.monotonic() - trial_started
        results.append(row)
        board['leader'] = rank(results, board['minimize'])
        if row['status'] == 'done' and values:
            adaptive.retain(cache, results, number, values)
        publish()
    best = board.get('leader')
    if not best:
        raise ValueError('AutoML 没有可用的候选结果，请查看各项失败原因或更换指标')
    board['winner'] = best
    publish()
    final = automl.winner_config(config, board)
    notice(f'AutoML · 已选 {CATALOG[final["algorithm"]]["name"]}，正在用完整训练分区重新拟合')
    return engine(final['algorithm'])(final, outer, report, scores_by_id[best], search=board)
