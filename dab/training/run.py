"""Fit and evaluate a validated training recipe. Imported only in the training environment."""

import hashlib
import io
import math
import statistics
import sys
import time
import traceback

import torch
from torch import nn

from .architecture import DEFAULTS, default_layers, plan
from .catalog import CATALOG, parameters
from .data import profile, training_sets
from .metrics import class_evidence, scores
from .networks import preset
from .queue import configured

MODULES = {
    'linear': nn.Linear,
    'conv': nn.Conv2d,
    'max': nn.MaxPool2d,
    'avg': nn.AvgPool2d,
    'flatten': nn.Flatten,
    'relu': nn.ReLU,
    'gelu': nn.GELU,
    'tanh': nn.Tanh,
    'sigmoid': nn.Sigmoid,
    'dropout': nn.Dropout,
}


class BranchedModel(nn.Module):
    """Replay a validated, topologically ordered plan. Slot zero is the input."""

    def __init__(self, operations):
        super().__init__()
        self.blocks = nn.ModuleList()
        self.steps = []
        for op, args in operations:
            if op in MODULES:
                self.steps.append(('apply', len(self.blocks)))
                self.blocks.append(MODULES[op](*args))
            else:
                self.steps.append((op, args[0]))

    def forward(self, x):
        values = {0: x}
        for op, index in self.steps:
            if op == 'save':
                values[index] = x
            elif op == 'read':
                x = values[index]
            elif op == 'add':
                x = x + values[index]
            elif op == 'concat':
                x = torch.cat((x, values[index]), dim=1)
            else:
                x = self.blocks[index](x)
        return x


def model(algorithm, inputs, outputs, layers=None, params=None):
    if algorithm not in DEFAULTS:
        return preset(algorithm, inputs, outputs, parameters(algorithm, params or {}))
    if layers is None:
        layers = default_layers(algorithm)
    operations = plan(algorithm, layers, inputs, outputs)
    if any(kind == 'save' for kind, _ in operations):
        return BranchedModel(operations)
    modules = [MODULES[kind](*args) for kind, args in operations]
    # Preserve the unprefixed weight and bias keys in existing logistic checkpoints.
    return modules[0] if algorithm == 'logistic' else nn.Sequential(*modules)


def cross_validate(config, fit, folds, outer, stage):
    """Run independent inner fits, retaining aggregate validation statistics only."""
    started = time.monotonic()
    count = outer['split']['folds']
    fingerprint = hashlib.sha256(outer['split_sha256'].encode())
    rows = []
    for i, partition in enumerate(folds, 1):
        if stage:
            stage(f'交叉验证 · 第 {i} / {count} 折')
        meta = partition[-1]
        fingerprint.update(meta['split_sha256'].encode())
        try:
            metrics, details = fit(config, partition, None)
        except ValueError as exc:
            raise ValueError(f'第 {i} 折验证失败，{exc}') from None
        rows.append(
            dict(
                train=meta['train'],
                validation=meta['validation'],
                overlap=meta['overlap'],
                **({'groups': meta['groups']} if 'groups' in meta else {}),
                metrics=metrics,
                warning=details.get('warning'),
            )
        )
    summary = {}
    for key in rows[0]['metrics']:
        values = [r['metrics'][key] for r in rows]
        summary[key] = (
            dict(mean=statistics.fmean(values), std=statistics.pstdev(values)) if None not in values else None
        )
    if stage:
        stage('交叉验证完成，正在训练最终模型')
    return dict(
        folds=rows, summary=summary, split_sha256=fingerprint.hexdigest(), seconds=time.monotonic() - started
    )


def train(config, data, report, stage=None, leaderboard=None):
    if 'automl' in config and 'best_trial' not in config:
        from .search import select_model

        return select_model(config, data, report, stage, leaderboard)
    algorithm = config['algorithm']
    spec = CATALOG[algorithm]
    if spec['params']:
        config = dict(config, params=parameters(algorithm, config.get('params', {})))
    prepared, folds = training_sets(config, data)
    if spec['engine'] == 'torch':
        fit = fit_torch
    else:
        from .classic import fit_classic

        fit = fit_classic
    cv = cross_validate(config, fit, folds, prepared[-1], stage) if folds else None
    return fit(config, prepared, report, cv)


def fit_torch(config, prepared, report, cv=None, search=None):
    from .balance import resample

    algorithm, device = config['algorithm'], config['device']
    x, y, train_ids, val_ids, meta = resample(prepared)
    task = meta['task']
    if device == 'cuda' and not torch.cuda.is_available():
        raise ValueError('GPU 已离线，未切换到 CPU')
    torch.set_num_threads(2)
    torch.manual_seed(42)
    started = time.monotonic()
    net = model(
        algorithm, len(meta['columns']), len(meta['classes']) or 1, config.get('layers'), config.get('params')
    ).to(device)
    x = torch.from_numpy(x).to(device)
    if task == 'classification':
        targets = torch.from_numpy(y).to(device)
    elif task == 'regression':
        normalized = (y - meta['target_mean']) / meta['target_scale']
        targets = torch.tensor(normalized, dtype=torch.float32, device=device).unsqueeze(1)
    else:
        targets = x
    training = torch.tensor(train_ids, device=device)
    validation_ids = torch.tensor(val_ids, device=device)
    expected = x[validation_ids].cpu().numpy() if y is None else y[val_ids]
    optimizer = torch.optim.Adam(net.parameters(), lr=config['lr'])
    criterion = nn.CrossEntropyLoss() if task == 'classification' else nn.MSELoss()
    history = []
    for epoch in range(1, config['epochs'] + 1):
        net.train()
        total = 0.0
        order = training[torch.randperm(len(training), device=device)]
        for batch in order.split(64):
            optimizer.zero_grad(set_to_none=True)
            loss = criterion(net(x[batch]), targets[batch])
            loss.backward()
            optimizer.step()
            total += loss.item() * len(batch)
        if epoch < config['epochs'] and (search or report is None):
            if not math.isfinite(total):
                raise ValueError('训练数值异常，请检查数据或降低学习率')
            if report:
                history.append(dict(epoch=epoch, loss=total / len(order)))
                report(history)
            continue
        net.eval()
        with torch.no_grad():
            values = torch.cat([net(x[batch]) for batch in validation_ids.split(64)])
            if not torch.isfinite(values).all().item() or not math.isfinite(total):
                raise ValueError('训练数值异常，请检查数据或降低学习率')
            evidence = None
            predicted = values.cpu().numpy()
            if task == 'classification':
                if epoch == config['epochs']:
                    evidence = class_evidence(None, 'torch', predicted)
                predicted = predicted.argmax(axis=1)
            if task == 'regression':
                predicted = predicted[:, 0].astype('float64') * meta['target_scale'] + meta['target_mean']
            metrics, extra = scores(
                task, expected, predicted, meta['classes'], evidence=evidence, validation=report is not None
            )
        history.append(dict(epoch=epoch, loss=total / len(order), **metrics))
        if report:
            report(history)
    if report is None:
        return metrics, extra
    validation = dict(profile(meta), **extra, fit_seconds=time.monotonic() - started)
    if cv:
        validation['cross_validation'] = cv
    if search:
        validation['automl'] = search
    output = io.BytesIO()
    torch.save(
        dict(
            format_version=1,
            config=config,
            meta=meta,
            metrics=history,
            validation=validation,
            torch_version=str(torch.__version__),
            state_dict={k: v.cpu() for k, v in net.state_dict().items()},
        ),
        output,
    )
    if output.tell() > 32 * 1024**2:
        raise ValueError('模型超过 32 MiB，请减少层数或宽度')
    return output.getvalue(), validation


def main(ident):
    queue = configured()
    inputs = queue.inputs(ident)
    if not inputs:
        return
    try:
        artifact, validation = train(
            *inputs,
            lambda metrics: queue.progress(ident, metrics),
            lambda message: queue.stage(ident, message),
            lambda board: queue.search_results(ident, board),
        )
    except ValueError as exc:
        queue.finish(ident, str(exc)[:160])
    except torch.OutOfMemoryError:
        queue.finish(ident, '设备内存不足，请减少数据量')
    except Exception as exc:
        # Avoid logging user data from a decoder exception.
        traceback.print_tb(exc.__traceback__)
        print(type(exc).__name__, file=sys.stderr)
        queue.finish(ident, '训练失败，请检查文件格式、设备和训练容器日志')
    else:
        summary = f"训练 {validation['train']} · 验证 {validation['validation']} · "
        summary += (
            f"{len(validation['classes'])} 类"
            if validation['classes']
            else f"{validation['features']} 个特征"
        )
        queue.finish(ident, summary, artifact, validation)


if __name__ == '__main__':
    main(sys.argv[1])
