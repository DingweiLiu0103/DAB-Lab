"""Compile bounded classifier descriptions without importing PyTorch in the Web process."""

from copy import deepcopy

EXTRA_ACTIVATIONS = ('leaky_relu', 'elu', 'silu')
ACTIVATIONS = ('relu', 'gelu', 'tanh', 'sigmoid', *EXTRA_ACTIVATIONS)

DEFAULTS = {
    'logistic': [],
    'mlp': [
        dict(type='dense', units=64, activation='relu', dropout=0),
        dict(type='dense', units=32, activation='relu', dropout=0),
    ],
    'cnn': [
        dict(type='conv', channels=16, kernel=3, stride=1, padding=1, activation='relu', dropout=0),
        dict(type='pool', mode='max', size=2, stride=2),
        dict(type='conv', channels=32, kernel=3, stride=1, padding=1, activation='relu', dropout=0),
        dict(type='pool', mode='max', size=2, stride=2),
    ],
}


def default_layers(algorithm):
    if algorithm not in DEFAULTS:
        raise ValueError('未知模型')
    return deepcopy(DEFAULTS[algorithm])


def plan(algorithm, layers, inputs, outputs):
    """Resolve implicit connections, including the flatten boundary and classifier."""
    if not isinstance(layers, list) or len(layers) > 12:
        raise ValueError('网络结构应为最多 12 层的列表')
    if algorithm not in DEFAULTS or bool(layers) != (algorithm != 'logistic'):
        raise ValueError('逻辑回归不含隐藏层，多层感知机和卷积网络至少需要一层')

    operations = []
    side = 32 if algorithm == 'cnn' else 0
    width = 3 if side else inputs or 1
    unknown = not side and inputs is None
    shapes = [(width, side, unknown)]
    consumed = set()
    floor = 0
    params = activations = 0
    has_conv = False

    def flatten():
        nonlocal width, side
        if side:
            operations.append(('flatten', ()))
            width *= side**2
            side = 0

    for index, layer in enumerate(layers, 1):
        prefix = f'第 {index} 层'
        if not isinstance(layer, dict):
            raise ValueError(prefix + '配置无效')

        def integer(key, label, low, high):
            value = layer.get(key)
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f'{prefix}的{label}应为 {low}–{high} 的整数')
            return value

        kind = layer.get('type')
        if kind == 'dense' and side:
            flatten()
            floor = index - 1
            shapes[-1] = (width, side, False)
            operations.append(('save', (floor,)))
        source = index - 1
        if 'source' in layer:
            source = integer('source', '输入层编号', floor, index - 1)
            if kind == 'merge':
                raise ValueError(prefix + '合并层必须连接上一层')
            operations.append(('read', (source,)))
        consumed.add(source)
        width, side, unknown = shapes[source]
        if kind == 'dense':
            fields = {'type', 'units', 'activation', 'dropout'}
            units = integer('units', '输出维度', 1, 1024)
            operations.append(('linear', (width, units)))
            params += (width + 1) * units
            width = units
            unknown = False
        elif kind == 'merge':
            fields = {'type', 'skip', 'mode'}
            if index < floor + 2 or layer.get('mode') not in ('add', 'concat'):
                raise ValueError(prefix + '合并需要两个不同的上游输入和有效的合并方式')
            skip = integer('skip', '分支来源', floor, index - 2)
            other, other_side, uncertain = shapes[skip]
            consumed.add(skip)
            if side != other_side:
                raise ValueError(prefix + '合并前两路特征图的高和宽必须相同')
            if layer['mode'] == 'add':
                if width != other and not (unknown or uncertain):
                    raise ValueError(prefix + '相加需要两路形状相同，请调整通道或维度')
                width = max(width, other)
                unknown = unknown and uncertain
            else:
                width += other
                unknown = unknown or uncertain
            operations.append((layer['mode'], (skip,)))
        elif kind == 'norm':
            fields = {'type'}
            shape = (width, side, side) if side else (width,)
            operations.append(('norm', (shape,)))
            params += 2 * width * (side or 1) ** 2
        elif kind == 'normalize':
            fields = {'type'}
            operations.append(('normalize', ()))
        elif kind == 'activation':
            fields = {'type', 'activation'}
            if layer.get('activation') not in ACTIVATIONS:
                raise ValueError(prefix + '激活函数无效')
            operations.append((layer['activation'], ()))
        elif kind == 'dropout' or (kind == 'channel' and side):
            fields = {'type', 'dropout'}
            operations.append((kind, (integer('dropout', '丢弃率（%）', 0, 90) / 100,)))
        elif kind == 'global' and side:
            fields = {'type', 'mode'}
            if layer.get('mode') not in ('max', 'avg'):
                raise ValueError(prefix + '请选择最大或平均池化')
            operations.append((layer['mode'], (side, side)))
            side = 1
        elif kind in ('conv', 'separable', 'pool') and side:
            stride = integer('stride', '步幅', 1, 4)
            if kind != 'pool':
                has_conv = True
                fields = {'type', 'channels', 'kernel', 'stride', 'padding', 'activation', 'dropout'}
                channels = integer('channels', '输出通道', 1, 128)
                kernel = integer('kernel', '卷积核', 1, 7)
                padding = integer('padding', '填充', 0, kernel // 2)
                if kind == 'separable':
                    operations.append(('conv', (width, width, kernel, stride, padding, 1, width, False)))
                    operations.append(('conv', (width, channels, 1)))
                    params += width * kernel**2 + (width + 1) * channels
                    activations += width * ((side + 2 * padding - kernel) // stride + 1) ** 2
                else:
                    operations.append(('conv', (width, channels, kernel, stride, padding)))
                    params += (width * kernel**2 + 1) * channels
                width = channels
            else:
                fields = {'type', 'mode', 'size', 'stride'}
                if layer.get('mode') not in ('max', 'avg'):
                    raise ValueError(prefix + '请选择最大或平均池化')
                kernel = integer('size', '池化窗口', 2, 4)
                padding = 0
                operations.append((layer['mode'], (kernel, stride)))
            side = (side + 2 * padding - kernel) // stride + 1
            if side < 1:
                raise ValueError(prefix + '输出尺寸过小，请缩小窗口或减少前面层的步幅')
        else:
            raise ValueError(prefix + '类型无效，卷积和池化只能用于展平前的图像')
        if 'source' in layer:
            fields.add('source')
        if set(layer) != fields:
            raise ValueError(prefix + '参数不匹配')
        if kind in ('conv', 'separable', 'dense'):
            activation = layer['activation']
            if activation != 'none' and activation not in ACTIVATIONS:
                raise ValueError(prefix + '激活函数无效')
            if activation != 'none':
                operations.append((activation, ()))
            dropout = integer('dropout', '丢弃率（%）', 0, 90)
            if dropout:
                operations.append(('dropout', (dropout / 100,)))
        activations += width * (side or 1) ** 2
        if activations > 524288:
            raise ValueError(prefix + '后特征总量过大，请减少通道或增大步幅')
        shapes.append((width, side, unknown))
        operations.append(('save', (index,)))
    for i in range(1, len(layers)):
        if i not in consumed:
            raise ValueError(f'第 {i} 层没有连接到输出，请合并分支或删除该层')
    if algorithm == 'cnn' and not has_conv:
        raise ValueError('卷积网络至少需要一层卷积')
    flatten()
    if params + (width + 1) * outputs > 4_000_000:
        raise ValueError('参数量超过 400 万，请降低输出维度或在展平前增加池化')
    operations.append(('linear', (width, outputs)))
    if not any(op in ('read', 'add', 'concat') for op, _ in operations):
        return [step for step in operations if step[0] != 'save']
    return operations
