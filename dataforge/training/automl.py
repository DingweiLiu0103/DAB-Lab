"""Public, bounded AutoML search spaces. Keep this module importable without trainer dependencies."""

import itertools
import random

from .architecture import DEFAULTS, default_layers
from .catalog import CATALOG, parameters

VERSION = 3
INTERACTIONS = (
    'ridge',
    'elastic_net',
    'linear_regression',
    'ridge_classifier',
    'decision_tree',
    'tree_reg',
    'random_forest',
    'forest_reg',
    'extra_trees',
    'extra_reg',
    'hist_gradient',
    'hist_reg',
    'gaussian_nb',
)
BLEND = tuple(k for k in INTERACTIONS if k != 'ridge_classifier')
MAX_TRIALS = 32
GOALS = {
    'classification': ('macro_f1', 'accuracy', 'balanced_accuracy', 'macro_auc', 'macro_ap'),
    'regression': ('rmse', 'mae', 'r2'),
}
MINIMIZE = ('mae', 'rmse')
# The first four methods form the default shortlist. Round-robin search covers every chosen family.
METHODS = {
    'classification': (
        'ridge_classifier',
        'random_forest',
        'hist_gradient',
        'linear_svc',
        'extra_trees',
        'decision_tree',
        'knn',
        'gbdt',
        'xgboost',
        'lightgbm',
        'catboost',
        'logistic',
        'mlp',
        'wide_deep',
        'tab_resnet',
        'ft_transformer',
        'gaussian_nb',
        'lda',
        'qda',
        'nearest_centroid',
        'svc',
        'perceptron',
        'sgd_classifier',
        'adaboost',
        'bagging',
        'voting',
        'stacking',
        'gaussian_process',
    ),
    'regression': (
        'ridge',
        'forest_reg',
        'hist_reg',
        'elastic_net',
        'extra_reg',
        'tree_reg',
        'knn_reg',
        'gbdt_reg',
        'xgboost_reg',
        'lightgbm_reg',
        'catboost_reg',
        'lasso',
        'mlp_reg',
        'wide_deep_reg',
        'tab_resnet_reg',
        'ft_transformer_reg',
        'linear_regression',
        'bayesian_ridge',
        'huber',
        'sgd_reg',
        'svr',
        'kernel_ridge',
        'adaboost_reg',
        'bagging_reg',
        'voting_reg',
        'stacking_reg',
        'gaussian_process_reg',
        'quantile_reg',
    ),
}
AXES = {
    'alpha': (1.0, 0.1, 10.0, 0.01, 100.0, 0.001),
    'C': (1.0, 0.1, 10.0, 0.01, 100.0, 0.5),
    'l1_ratio': (0.5, 0.2, 0.8),
    'n_estimators': (50, 30, 90, 120),
    'max_depth': (6, 3, 10, 14),
    'min_samples_leaf': (1, 3, 6),
    'n_neighbors': (5, 3, 9, 15, 1),
    'weights': ('uniform', 'distance'),
    'learning_rate': (0.1, 0.05, 0.2),
    'tree_depth': (5, 3, 7),
    'max_iter': (60, 30, 100),
    'max_leaf_nodes': (15, 7, 31),
    'width': (32, 16, 64),
    'depth': (1, 2),
    'dropout': (0.1, 0.0, 0.25),
    'heads': (4, 2),
    'epsilon': (0.1, 0.01, 0.5, 1.0),
    'kernel_length': (1.0, 0.3, 3.0),
    'sgd_alpha': (0.0001, 0.001, 0.01, 0.00001),
    'reg_param': (0.1, 0.3, 0.01, 0.6),
    'gamma': (0.1, 0.01, 1.0, 0.001),
    # Keep the target quantile fixed; compare point predictions on the same global objective.
    'quantile': (0.5,),
}


def space(algorithm):
    spec = CATALOG[algorithm]
    axes = {key: AXES[key] for key in spec['params']}
    if spec['engine'] == 'torch':
        base = spec['lr']
        axes['lr'] = (base, base / 2, base * 2, base / 5, base * 3)
    return axes


def public_options():
    return dict(
        version=VERSION,
        metrics=GOALS,
        methods=METHODS,
        minimize=MINIMIZE,
        max_trials=MAX_TRIALS,
        interactions=INTERACTIONS,
        blend=BLEND,
        spaces={k: space(k) for methods in METHODS.values() for k in methods},
    )


def ranges(requested, methods):
    """Accept only subsets of the published axes. Preserve the server's deterministic order."""
    if not isinstance(requested, dict) or set(requested) - set(methods):
        raise ValueError('仅能调整已选算法的搜索范围')
    result = {}
    for algorithm, choices in requested.items():
        axes = space(algorithm)
        if not isinstance(choices, dict) or set(choices) - set(axes):
            raise ValueError('搜索参数与候选算法不匹配')
        for key, values in choices.items():
            allowed = axes[key]
            if (
                not isinstance(values, list)
                or not 1 <= len(values) <= len(allowed)
                or any(type(v) not in (int, float, str) or v not in allowed for v in values)
                or len(set(values)) != len(values)
            ):
                raise ValueError('每个搜索参数须至少选一个有效值，不能重复')
            if len(values) < len(allowed):
                result.setdefault(algorithm, {})[key] = [v for v in allowed if v in values]
    return result


def options(request):
    if not isinstance(request, dict) or set(request) - {
        'task',
        'algorithms',
        'metric',
        'strategy',
        'interactions',
        'blend',
        'budget',
        'neural_device',
        'epochs',
        'seconds',
        'version',
        'ranges',
    }:
        raise ValueError('AutoML 搜索配置无效')
    task = request.get('task')
    if not isinstance(task, str) or task not in GOALS:
        raise ValueError('AutoML 支持表格分类与回归')
    if type(request.get('version', VERSION)) is not int or request.get('version', VERSION) != VERSION:
        raise ValueError('搜索空间版本已更新，请刷新核对')
    metric = request.get('metric', GOALS[task][0])
    if metric not in GOALS[task]:
        raise ValueError('优化指标与任务类型不匹配')
    strategy = request.get('strategy', 'grid')
    if strategy not in ('grid', 'random', 'bayes'):
        raise ValueError('请选择网格、随机或贝叶斯搜索')
    methods = request.get('algorithms', list(METHODS[task][:4]))
    if (
        not isinstance(methods, list)
        or not 1 <= len(methods) <= len(METHODS[task])
        or any(key not in METHODS[task] for key in methods)
        or len(set(methods)) != len(methods)
    ):
        raise ValueError('请选取不重复的同任务候选算法')
    blend = request.get('blend', False)
    interactions = request.get('interactions', False)
    if type(blend) is not bool or type(interactions) is not bool:
        raise ValueError('请核对特征组合与融合选项')
    if blend and len(set(methods).intersection(BLEND)) < 2:
        raise ValueError('折外融合需要至少两种可输出数值或类别概率的受支持算法')
    if interactions and not set(methods).intersection(INTERACTIONS):
        raise ValueError('所选方法不支持二阶特征组合')
    budget = request.get('budget', 8)
    if type(budget) is not int or not max(2, len(methods) + int(blend)) <= budget <= MAX_TRIALS:
        raise ValueError(f'搜索上限应为 2–{MAX_TRIALS}，且须覆盖全部已选算法')
    epochs = request.get('epochs', 8)
    if type(epochs) is not int or not 1 <= epochs <= 30:
        raise ValueError('AutoML 的 PyTorch 训练轮数应为 1–30')
    seconds = request.get('seconds', 600)
    if type(seconds) is not int or not 30 <= seconds <= 1200:
        raise ValueError('搜索时间预算应为 30–1200 秒')
    device = request.get('neural_device', 'cpu')
    if device not in ('cpu', 'cuda') or (
        device == 'cuda' and not any(CATALOG[k]['engine'] == 'torch' for k in methods)
    ):
        raise ValueError('仅 PyTorch 候选可选择 GPU')
    narrowed = ranges(request.get('ranges', {}), methods)
    return dict(
        task=task,
        metric=metric,
        algorithms=methods,
        strategy=strategy,
        interactions=interactions,
        blend=blend,
        budget=budget,
        seconds=seconds,
        epochs=epochs,
        neural_device=device,
        version=VERSION,
        ranges=narrowed,
    )


def request(body, validate):
    if (
        set(body)
        - {'name', 'source', 'data', 'dataset_id', 'automl', 'split', 'device', 'preprocessing', 'resources'}
        or body.get('device', 'cpu') != 'cpu'
    ):
        raise ValueError('AutoML 仅接受数据、划分和搜索配置')
    settings = options(body['automl'])
    split = body.get('split', {})
    if not isinstance(split, dict) or split.get('folds', 3) not in (3, 5):
        raise ValueError('AutoML 需要 3 折或 5 折交叉验证')
    # A shared tabular specification is used only for outer splitting, never for fitting a trial.
    spec = 'ridge_classifier' if settings['task'] == 'classification' else 'ridge'
    payload = {k: v for k, v in body.items() if k != 'automl'}
    payload.update(algorithm=spec, device='cpu', split={'folds': 3, **split})
    if body.get('source') in ('upload', 'dataset'):
        payload.setdefault('preprocessing', 'mixed')
    budget = payload.pop('resources', None)
    base, data = validate(payload)
    if 'resources' in body:
        from . import resources

        resources.validate(budget, settings['neural_device'] == 'cuda')
        base['resources'] = budget
    base.pop('params', None)
    base['automl'] = settings
    return base, data


def verify_worker(worker, config):
    options = config.get('automl')
    if not options:
        return
    if worker.get('automl_version') != VERSION or any(
        method not in worker.get('algorithms', []) for method in options['algorithms']
    ):
        raise ValueError('请先升级训练容器以使用当前 AutoML 搜索空间')
    if options['neural_device'] == 'cuda' and not worker.get('gpu'):
        raise ValueError('PyTorch 候选需要可用的 CUDA 设备')


def _grid(key, settings, rng):
    axes = space(key)
    axes.update(settings.get('ranges', {}).get(key, {}))
    values = list(itertools.product(*axes.values()))
    if settings['strategy'] == 'random':
        rng.shuffle(values)
    elif axes:
        # Span tree depths, learning rates etc. early in a truncated grid; then visit the remaining cells.
        diagonal = [
            tuple(axis[i % len(axis)] for axis in axes.values()) for i in range(max(map(len, axes.values())))
        ]
        values = list(dict.fromkeys(diagonal + values))
    for cell in values:
        params = dict(zip(axes, cell))
        item = dict(algorithm=key, device='cpu')
        if CATALOG[key]['engine'] == 'torch':
            item.update(epochs=settings['epochs'], lr=params.pop('lr'), device=settings['neural_device'])
        if key in DEFAULTS:
            item['layers'] = default_layers(key)
        if params:
            item['params'] = parameters(key, params)
        yield item
        if settings['interactions'] and key in INTERACTIONS:
            yield dict(item, interactions=True)


def pool(config):
    # A worker upgrade can occur between queuing and fitting.
    settings = options(config['automl'])
    rng = random.Random(config['split']['seed'])
    grids = [_grid(key, settings, rng) for key in settings['algorithms']]
    planned = []
    for group in itertools.zip_longest(*grids):
        for item in group:
            if item:
                planned.append(item)
            if len(planned) >= (128 if settings['strategy'] == 'bayes' else settings['budget']):
                return planned
    return planned


def candidates(config):
    settings = options(config['automl'])
    choices = pool(config)[: settings['budget'] - int(settings['blend'])]
    if settings['blend']:
        algorithm = 'voting' if settings['task'] == 'classification' else 'voting_reg'
        choices.append(dict(algorithm=algorithm, device='cpu', blend=True))
    return choices


def winner_config(config, board):
    index = board['winner']
    winner = next(row for row in board['trials'] if row['id'] == index)
    return dict(config, **winner['settings'], best_trial=index)
