"""Build and train validated classifiers. Imported only in the training environment."""

import io
import math
import sys
import traceback

import torch
from torch import nn

from .architecture import default_layers, plan
from .data import split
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


def model(algorithm, inputs, outputs, layers=None):
    if layers is None:
        layers = default_layers(algorithm)
    operations = plan(algorithm, layers, inputs, outputs)
    if any(kind == 'save' for kind, _ in operations):
        return BranchedModel(operations)
    modules = [MODULES[kind](*args) for kind, args in operations]
    # Preserve the unprefixed weight and bias keys in existing logistic checkpoints.
    return modules[0] if algorithm == 'logistic' else nn.Sequential(*modules)


def train(config, data, report):
    algorithm, device = config['algorithm'], config['device']
    if device == 'cuda' and not torch.cuda.is_available():
        raise ValueError('GPU 已离线，未切换到 CPU')
    torch.set_num_threads(2)
    torch.manual_seed(42)
    x, y, train_ids, val_ids, meta = split(algorithm, data)
    net = model(algorithm, len(meta['columns']), len(meta['classes']), config.get('layers')).to(device)
    x, y = torch.from_numpy(x).to(device), torch.from_numpy(y).to(device)
    train_ids = torch.tensor(train_ids, device=device)
    val_ids = torch.tensor(val_ids, device=device)
    optimizer = torch.optim.Adam(net.parameters(), lr=config['lr'])
    criterion = nn.CrossEntropyLoss()
    history = []
    final_predictions = []
    for epoch in range(1, config['epochs'] + 1):
        net.train()
        total = 0.0
        order = train_ids[torch.randperm(len(train_ids), device=device)]
        for batch in order.split(64):
            optimizer.zero_grad(set_to_none=True)
            loss = criterion(net(x[batch]), y[batch])
            loss.backward()
            optimizer.step()
            total += loss.item() * len(batch)
        net.eval()
        correct = 0
        with torch.no_grad():
            for batch in val_ids.split(64):
                logits = net(x[batch])
                if not torch.isfinite(logits).all().item() or not math.isfinite(total):
                    raise ValueError('训练数值异常，请检查数据或降低学习率')
                predictions = logits.argmax(1)
                correct += (predictions == y[batch]).sum().item()
                if epoch == config['epochs']:
                    final_predictions.append(predictions)
        history.append(dict(epoch=epoch, loss=total / len(order), accuracy=correct / len(val_ids)))
        report(history)
    # Persist aggregates only. Rows are true classes, columns are predicted classes.
    count = len(meta['classes'])
    pairs = y[val_ids] * count + torch.cat(final_predictions)
    matrix = torch.bincount(pairs.cpu(), minlength=count**2).reshape(count, count).tolist()
    validation = dict(
        classes=meta['classes'], features=len(meta['columns']), train=len(train_ids), matrix=matrix
    )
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
    return output.getvalue(), validation


def main(ident):
    queue = configured()
    inputs = queue.inputs(ident)
    if not inputs:
        return
    try:
        artifact, validation = train(*inputs, lambda metrics: queue.progress(ident, metrics))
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
        count = sum(map(sum, validation['matrix']))
        summary = f"训练 {validation['train']} · 验证 {count} · {len(validation['classes'])} 类"
        queue.finish(ident, summary, artifact, validation)


if __name__ == '__main__':
    main(sys.argv[1])
