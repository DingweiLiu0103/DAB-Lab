"""Fixed data formats. Never extract an archive or accept uploaded executable objects."""

import base64
import csv
import hashlib
import io
import json
import zipfile
import zlib

import numpy as np
from PIL import Image

from . import balance, encoding, graphs, grouping, recipes, structured
from .architecture import DEFAULTS, default_layers, plan
from .catalog import CATALOG, parameters, partition
from .text import example_text, prepare_text, read_text


def table(data, task='classification', *, mixed=False, schema=None):
    supervised = task in ('classification', 'regression')
    reader = csv.reader(io.StringIO(data.decode('utf-8-sig'), newline=''), strict=True)
    header = [field.strip() for field in next(reader, [])]
    if (
        not 1 <= len(header) - int(supervised) <= 128
        or len(set(header)) != len(header)
        or any(not field or not field.isprintable() or len(field) > 80 for field in header)
    ):
        raise ValueError('CSV 需含唯一非空列名和 1–128 个数值特征' + ('，另加末列目标' if supervised else ''))
    if supervised and schema is not None:
        schema['target_column'] = header[-1]
    features, labels = [], []
    for i, row in enumerate(reader, 2):
        if len(features) >= 20000:
            raise ValueError('表格最多 20,000 行')
        if len(row) != len(header):
            raise ValueError(f'第 {i} 行列数不匹配')
        cells = row[:-1] if supervised else row
        if mixed:
            values = [v.strip() for v in cells]
            if any(v and (not v.isprintable() or len(v) > 128) for v in values):
                raise ValueError(f'第 {i} 行混合特征应为空或最多 128 个可打印字符')
            features.append(values)
        else:
            try:
                features.append([float(v) for v in cells])
            except (ValueError, OverflowError):
                raise ValueError(f'第 {i} 行特征应为数值且不能为空') from None
        if supervised:
            target = row[-1].strip()
            if task == 'regression':
                try:
                    target = float(target)
                except (ValueError, OverflowError):
                    raise ValueError(f'第 {i} 行回归目标应为数值且不能为空') from None
                if not abs(target) <= 1e12:
                    raise ValueError(f'第 {i} 行回归目标须为绝对值不超过 10¹² 的有限数值')
            elif not target or not target.isprintable() or len(target) > 64:
                raise ValueError(f'第 {i} 行类别应为 1–64 个可打印字符')
            labels.append(target)
    if mixed:
        return np.asarray(features, dtype=object), labels, header[:-1] if supervised else header
    x = np.asarray(features, dtype=np.float64)
    if not np.isfinite(x).all() or (np.abs(x) > 1e12).any():
        raise ValueError('特征必须为有限数值且绝对值不超过 10¹²')
    return x.astype(np.float32), labels, header[:-1] if supervised else header


def pixels(raw):
    with Image.open(io.BytesIO(raw), formats=('JPEG', 'PNG')) as image:
        if image.width * image.height > 4_000_000 or image.is_animated:
            raise ValueError('每张图片限 400 万像素且必须为静态图')
        image = image.convert('RGB').resize((32, 32), Image.Resampling.BILINEAR)
        return np.asarray(image, dtype=np.float32).transpose(2, 0, 1) / 255


def images(data):
    features, labels = [], []
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        files = archive.infolist()
        if len(files) > 2100 or sum(f.file_size for f in files) > 64 * 1024**2:
            raise ValueError('ZIP 解压后最多 64 MiB、2,100 个条目')
        for entry in files:
            if entry.is_dir():
                continue
            parts = entry.filename.split('/')
            if (
                len(parts) != 2
                or parts[0] in ('.', '..')
                or '\\' in entry.filename
                or not parts[1].lower().endswith(('.png', '.jpg', '.jpeg'))
            ):
                raise ValueError('ZIP 内只放「类别名/图片.jpg」或「类别名/图片.png」')
            if len(labels) >= 2000 or entry.file_size > 4 * 1024**2:
                raise ValueError('最多 2,000 张图片，每张最多 4 MiB')
            try:
                with archive.open(entry) as file:
                    features.append(pixels(file.read(4 * 1024**2 + 1)))
            except (
                OSError,
                SyntaxError,
                ValueError,
                RuntimeError,
                zipfile.BadZipFile,
                Image.DecompressionBombError,
                zlib.error,
            ):
                raise ValueError(
                    f'第 {len(labels) + 1} 张图片无法读取，请检查完整性、格式、尺寸和加密设置'
                ) from None
            labels.append(parts[0].strip())
    return np.asarray(features), labels, []


def sample(vision):
    rng = np.random.default_rng(42)
    if not vision:
        x = rng.normal(size=(600, 4)).astype(np.float32)
        y = x[:, 0] + 0.5 * x[:, 1] - x[:, 2] + rng.normal(scale=0.25, size=len(x))
        return x, ['正类' if v > 0 else '负类' for v in y], ['x1', 'x2', 'x3', 'x4']
    x = rng.uniform(0, 0.2, (240, 3, 32, 32)).astype(np.float32)
    for i, offset in enumerate(rng.integers(3, 25, size=len(x))):
        frame = x[i] if i % 2 else x[i].transpose(0, 2, 1)
        frame[:, offset : offset + 4, :] += 0.8
    return x, ['竖条', '横条'] * 120, []


def example(key):
    if key in ('box8', 'mask8', 'dual'):
        task = {'box8': 'detection', 'mask8': 'segmentation', 'dual': 'multitask'}[key]
        return structured.read(task, structured.fixture(task), True)
    if key == 'graph':
        return graphs.example()
    if key == 'text':
        return example_text()
    if key in ('classification', 'image'):
        return sample(key == 'image')
    rng = np.random.default_rng(42)
    if key.startswith('sequence'):
        t = np.linspace(0, 2 * np.pi, 24)
        phase = rng.uniform(-np.pi, np.pi, (600, 1))
        direction = rng.choice([-1, 1], (600, 1))
        waves = np.sin(t + phase) + direction * np.linspace(-1, 1, len(t))
        x = waves + rng.normal(0, 0.08, waves.shape)
        y = (
            waves[:, -1] + direction[:, 0] * 0.1
            if key.endswith('_reg')
            else ['上升' if v > 0 else '下降' for v in direction[:, 0]]
        )
        return x.astype(np.float32), y, [f't{i + 1}' for i in range(len(t))]
    x = rng.normal(size=(600, 4))
    y = []
    if key == 'regression':
        y = 3 * x[:, 0] + x[:, 1] - 2 * x[:, 2] + rng.normal(0, 0.2, len(x))
    elif key == 'clustering':
        x += np.repeat([[-4, 4, 1, 0], [0, -4, 3, 1], [4, 3, -4, 0]], 200, axis=0)
    elif key == 'reduction':
        x[:, 2:] = x[:, :2] @ [[2, -1], [1, 2]] + 0.1 * x[:, 2:]
    elif key == 'anomaly':
        x[:30] *= 6
    return x.astype(np.float32), y, ['x1', 'x2', 'x3', 'x4']


def sample_keys(x, labels):
    for i, sample in enumerate(x):
        if isinstance(sample, str):
            content = sample.encode('utf-8')
        elif sample.dtype == object:
            content = json.dumps(sample.tolist(), ensure_ascii=False).encode('utf-8')
        else:
            content = (sample + np.float32(0)).astype('<f4', copy=False).tobytes()
        digest = hashlib.sha256(content).digest()
        feature = digest
        if len(labels):
            label = labels[i]
            if not isinstance(label, str):
                label = float(label) or 0.0
            digest = hashlib.sha256(digest + json.dumps(label).encode('utf-8')).digest()
        yield feature, digest


def sample_fingerprints(x, labels, *partitions, evidence=None):
    rows = list(sample_keys(x, labels))
    if evidence is not None:
        # Keep compact input and labeled keys in the artifact only, never in profile().
        evidence['row_keys'] = {
            name: base64.b64encode(b''.join(rows[i][0][:16] + rows[i][1][:16] for i in ids)).decode()
            for name, ids in zip(('train', 'validation'), partitions, strict=True)
        }
    return [
        hashlib.sha256(b''.join(sorted(rows[i][1] for i in ids))).hexdigest()
        for ids in (range(len(x)), *partitions)
    ]


def overlap(x, train, valid, text):
    """Count validation rows whose inputs occur in training, without retaining per-row identifiers."""

    def fingerprint(i):
        row = x[i]
        if text:
            return row
        # Treat negative and positive zero as the same numeric feature.
        return hashlib.sha256((row + np.float32(0)).tobytes()).digest()

    seen = {fingerprint(i) for i in train}
    return sum(fingerprint(i) in seen for i in valid)


def _extract_groups(data, column):
    header, rows = recipes.read_csv(data)
    if header[0] != column or any(not r[0] for r in rows):
        raise ValueError('训练数据缺少分组列，请从原表重新准备')
    groups = np.unique([r[0] for r in rows], return_inverse=True)[1]
    return recipes.csv_bytes(header[1:], (r[1:] for r in rows)), groups


def source_split(config, data):
    return raw_split(
        config['algorithm'],
        data,
        config.get('split'),
        mixed=config.get('preprocessing') == 'mixed',
        group=config.get('workbench', {}).get('plan', {}).get('group'),
    )


def raw_split(algorithm, data, policy=None, *, mixed=False, group=None):
    evidence = {}
    group_ids = None
    spec = CATALOG[algorithm]
    task, vision = spec['task'], spec['kind'] == 'zip'
    if task in structured.TARGETS:
        evidence['target_column'] = task + '-v1'
    text = spec['sample'] == 'text'
    if data is None:
        x, labels, columns = example(spec['sample'])
        content = hashlib.sha256(
            json.dumps(x.tolist()).encode() if text else x.astype('<f4', copy=False).tobytes()
        )
        content.update(json.dumps([columns, list(labels)]).encode())
        digest = content.hexdigest()
    else:
        digest = hashlib.sha256(data).hexdigest()
        if group:
            data, group_ids = _extract_groups(data, group)
        if spec['sample'] == 'graph':
            graphs.validate(data, True)
        try:
            if task in structured.TARGETS:
                x, labels, columns = structured.read(task, data, True)
            elif text:
                x, labels, columns = read_text(data)
            else:
                x, labels, columns = (
                    images(data) if vision else table(data, task, mixed=mixed, schema=evidence)
                )
        except (
            UnicodeError,
            csv.Error,
            OSError,
            zipfile.BadZipFile,
            RuntimeError,
            Image.DecompressionBombError,
        ):
            raise ValueError('请检查 ZIP 和图片是否完整、未加密，或 CSV 是否为 UTF-8') from None
    policy = partition(algorithm, {} if policy is None else policy)
    ordered = policy['method'] == 'tail'
    percent = policy['percent']
    classes, train, valid = [], [], []
    rng = np.random.default_rng(policy.get('seed', 42))
    if task == 'classification':
        classes = sorted(set(labels))
        if not 2 <= len(classes) <= 50 or any(not v or len(v) > 64 or not v.isprintable() for v in classes):
            raise ValueError('需要 2–50 个非空类别，类别名不超过 64 字符')
        ids = {label: i for i, label in enumerate(classes)}
        y = np.array([ids[v] for v in labels], dtype=np.int64)
        for i in range(len(classes)):
            indices = np.flatnonzero(y == i)
            if len(indices) < 5:
                raise ValueError(f'每个类别至少需要 5 个样本，第 {i + 1} 类仅有 {len(indices)} 个')
            if ordered or group:
                continue
            indices = rng.permutation(indices)
            count = max(1, round(len(indices) * percent / 100))
            valid.extend(indices[:count])
            train.extend(indices[count:])
    else:
        if len(x) < 10:
            raise ValueError('至少需要 10 行样本，首行为列名')
        y = np.asarray(labels, dtype=np.float64) if task == 'regression' else None
        if task in structured.TARGETS:
            y = structured.targets(task, labels)
        if not ordered and not group:
            indices = rng.permutation(len(x))
            count = max(2, round(len(x) * percent / 100))
            valid, train = indices[:count].tolist(), indices[count:].tolist()
    if group:
        train, valid = grouping.holdout(group_ids, y if classes else None, policy)
    if ordered:
        cutoff = len(x) - max(2, round(len(x) * percent / 100))
        train, valid = list(range(cutoff)), list(range(cutoff, len(x)))
        if classes and (len(set(y[train])) != len(classes) or len(set(y[valid])) != len(classes)):
            raise ValueError('按行顺序留出时，训练集和验证集均须覆盖全部类别，请调整比例或使用分层随机划分')
    if spec['sample'].startswith('sequence') and len(columns) < 2:
        raise ValueError('序列模型至少需要两个按时间排列的数值特征')
    folds = policy.get('folds')
    if folds:
        if classes and min(np.bincount(y[train])) < folds:
            raise ValueError(f'{folds} 折交叉验证需要留出后训练集每类至少 {folds} 个样本')
        if not classes and len(train) < folds * 2:
            raise ValueError(f'{folds} 折回归验证需要留出后训练集至少 {folds * 2} 个样本')
    return (
        x,
        y,
        train,
        valid,
        dict(
            task=task,
            **({'_groups': group_ids, 'group_column': group} if group else {}),
            classes=classes,
            columns=columns,
            split=policy,
            data_sha256=digest,
            sample_sets=sample_fingerprints(x, labels, train, valid, evidence=evidence),
            **evidence,
        ),
    )


def split_fingerprint(train, valid):
    return hashlib.sha256(np.asarray(train + [-1] + valid, dtype='<i8').tobytes()).hexdigest()


def transform(algorithm, params, raw):
    """Fit all preprocessing on this partition's training rows, including each inner fold."""
    x, y, train, valid, base = raw
    spec = CATALOG[algorithm]
    text = spec['sample'] == 'text'
    meta = dict(
        base,
        train=len(train),
        validation=len(valid),
        seed=base['split'].get('seed'),
        split_sha256=split_fingerprint(train, valid),
    )
    # Group membership is needed for splitting only, never copy row-level codes into a model.
    codes = meta.pop('_groups', None)
    if codes is not None:
        meta['groups'] = dict(
            column=meta.pop('group_column'),
            total=len(np.unique(codes)),
            train=len(np.unique(codes[train])),
            validation=len(np.unique(codes[valid])),
        )
    if not text and x.dtype == object:
        x = encoding.prepare(x, train, meta, y)
    meta['overlap'] = overlap(x, train, valid, text)
    if meta['classes']:
        meta.update(counts=np.bincount(y).tolist(), validation_counts=np.bincount(y[valid]).tolist())
        balance.describe(y, train, meta)
    elif meta['task'] in structured.TARGETS:
        targets = y[train]
        if meta['task'] == 'multitask':
            if (np.ptp(targets, axis=0) == 0).any():
                raise ValueError('训练部分的两个任务均需正负样本。')
        elif meta['task'] == 'detection' and not targets[:, 0].any():
            raise ValueError('检测训练部分至少需要一个正样本。')
        elif meta['task'] == 'segmentation' and not np.ptp(targets):
            raise ValueError('分割训练部分需要前景和背景。')
    elif y is not None:
        target = y[train]
        constant = not np.ptp(target)
        meta.update(
            target_mean=float(target[0] if constant else target.mean()),
            target_scale=1.0 if constant else float(target.std()) or 1.0,
            target_range=[float(y.min()), float(y.max())],
        )
    if text:
        config = parameters(algorithm, params or {})
        x = prepare_text(x, train, valid, meta, config.get('length'))
    elif meta['task'] in ('detection', 'segmentation'):
        meta.update(mean=[0.0] * 64, scale=[255.0] * 64, preprocessing='gray8-v1')
        x = x / np.float32(255.0)
    elif spec['sample'] == 'graph':
        x = graphs.normalize(x, train, meta)
    elif spec['kind'] == 'zip':
        meta['preprocessing'] = 'RGB 32x32 bilinear CHW / 255'
    else:
        training = x[train].astype(np.float64, copy=False)
        deviation = training.std(axis=0)
        meta['constant_features'] = int((deviation < 1e-8).sum())
        scaling = meta.get('workbench', {}).get('plan', {}).get('scaling', 'standard')
        if scaling == 'robust':
            q1, center, q3 = np.quantile(training, [0.25, 0.5, 0.75], axis=0)
            scale = q3 - q1
        elif scaling == 'minmax':
            center, scale = training.min(axis=0), np.ptp(training, axis=0)
        elif scaling == 'none':
            center, scale = np.zeros_like(deviation), np.ones_like(deviation)
        else:
            center, scale = training.mean(axis=0), deviation
        scale[scale < 1e-8] = 1
        # Keep the inference schema compatible: mean is the offset, scale the denominator.
        meta.update(mean=center.tolist(), scale=scale.tolist())
        if 'workbench' in meta:
            meta['scaling'] = scaling
        x = ((x - center) / scale).astype(np.float32)
    return x, y, train, valid, meta


def split(algorithm, data, params=None, policy=None):
    return transform(algorithm, params, raw_split(algorithm, data, policy))


def profile(meta):
    """Return aggregate counts and comparison evidence, without feature values or per-row labels."""
    keys = (
        'task',
        'modality',
        'characters',
        'length',
        'truncated',
        'vocabulary_size',
        'unknown_characters',
        'train',
        'validation',
        'classes',
        'counts',
        'validation_counts',
        'constant_features',
        'source_features',
        'categorical_features',
        'missing_values',
        'clipped_values',
        'missing_indicators',
        'selected_sources',
        'encoded_features',
        'resampling',
        'groups',
        'scaling',
        'unknown_levels',
        'target_range',
        'seed',
        'split',
        'overlap',
        'data_sha256',
        'split_sha256',
    )
    return dict({key: meta[key] for key in keys if key in meta}, features=len(meta['columns']))


def inner_splits(raw, count):
    """The outer training rows are already shuffled, in class blocks for classification.

    Round-robin allocation keeps each class and the total number of rows balanced.
    Materialize only outer training samples. No holdout inputs reach an inner fit.
    """
    x, y, train, _, meta = raw
    x, y = x[train], y[train]
    if '_groups' in meta:
        codes = meta['_groups'][train]
        base = dict(meta, _groups=codes)
        for fit, valid in grouping.folds(codes, y if meta['classes'] else None, count, meta['split']['seed']):
            yield x, y, fit, valid, base
        return
    positions = np.arange(len(train))
    for i in range(count):
        mask = positions % count == i
        yield x, y, positions[~mask].tolist(), positions[mask].tolist(), meta


def training_sets(config, data):
    raw = source_split(config, data)
    if 'control' in config:
        # Reserve epoch selection rows before fitting encoders, scalers or resampling.
        x, y, train, valid, meta = raw
        policy = meta['split']
        if '_groups' in meta:
            labels = y[train] if meta['classes'] else None
            fit, watch = grouping.holdout(meta['_groups'][train], labels, dict(policy, percent=20))
            fit, watch = [train[i] for i in fit], [train[i] for i in watch]
        elif policy['method'] == 'tail':
            size = max(1, round(len(train) * 0.2))
            fit, watch = train[:-size], train[-size:]
        else:
            fit, watch = [], []
            for label in range(len(meta['classes']) or 1):
                indices = [i for i in train if y[i] == label] if meta['classes'] else train
                size = max(1, round(len(indices) * 0.2))
                fit.extend(indices[size:])
                watch.extend(indices[:size])
        if not watch or len(fit) < 2 or (meta['classes'] and len(set(y[fit])) != len(meta['classes'])):
            raise ValueError('早停划分后训练数据不足，请增加样本或调整划分')
        final = prepare_partition(config, (x, y, fit, valid, meta))
        # Keep the full outer partition in the sample ledger for independent test exclusion.
        final[-1].update(_monitor=[int(i) for i in watch], train=len(train))
        return final, ()
    final = prepare_partition(config, raw)
    count = raw[-1]['split'].get('folds', 0)
    folds = (prepare_partition(config, part) for part in inner_splits(raw, count)) if count else ()
    return final, folds


def prepare(config, data):
    """Preflight the data and parameter bounds of all requested fits on the CPU."""
    result, folds = training_sets(config, data)
    for _ in folds:
        pass
    return result


def prepare_partition(config, raw):
    algorithm = config['algorithm']
    if 'workbench' in config:
        raw = (*raw[:-1], dict(raw[-1], workbench=config['workbench']))
    result = transform(algorithm, config.get('params'), raw)
    return check_partition(config, result)


def check_partition(config, result):
    """Validate the method on the supplied split without fitting or altering its data."""
    algorithm = config['algorithm']
    x, y, train, _, meta = result
    if config.get('sha256', meta['data_sha256']) != meta['data_sha256']:
        raise ValueError('文件内容与提交时不一致，请重新选择数据')
    features, classes = len(meta['columns']), len(meta['classes'])
    if algorithm in DEFAULTS:
        plan(algorithm, config.get('layers', default_layers(algorithm)), features, classes)
    params = parameters(algorithm, config.get('params', {}))
    if params.get('n_neighbors', 0) >= len(train):
        raise ValueError(f'近邻数量须小于训练集样本数 {len(train)}')
    clusters = params.get('n_clusters') or params.get('mixtures')
    if clusters and (clusters > len(train) or len(np.unique(x[train], axis=0)) < clusters):
        raise ValueError('聚类数量不能超过训练集中不同特征组合的数量')
    if params.get('n_components', 0) > len(train):
        raise ValueError('降维后维数不能超过训练集样本数')
    if (params.get('n_components') or params.get('latent') or 0) >= features and meta['task'] == 'reduction':
        raise ValueError(f'降维后的维数须小于特征数 {features}')
    if algorithm == 'stacking' and min(np.bincount(y[train])) < 3:
        raise ValueError('堆叠分类需要每个类别至少 3 个训练样本，请减少折数或补充数据')
    if algorithm == 'mean_shift' and len(x) > 1500:
        raise ValueError('均值漂移最多支持 1,500 行样本')
    if algorithm == 'elliptic_envelope':
        if len(x) > 5000 or features > 32 or len(train) <= 2 * features:
            raise ValueError('稳健协方差要求最多 5,000 行、32 个特征，训练样本数要超过特征数的两倍')
        if np.linalg.matrix_rank(x[train]) != features:
            raise ValueError('稳健协方差需要满秩特征，请去除常量或共线列')
    if algorithm in ('dbscan', 'birch') and len(x) > 3000:
        raise ValueError('密度和层次聚类最多支持 3,000 行样本')
    if algorithm in ('kernel_ridge', 'kernel_pca') and len(x) > 2000:
        raise ValueError('核岭回归和核主成分分析最多支持 2,000 行样本')
    if algorithm in ('kernel_pca', 'ica') and params['n_components'] >= len(train):
        raise ValueError('该降维方法要求输出维数小于训练样本数')
    if algorithm == 'ica' and np.linalg.matrix_rank(x[train]) < params['n_components']:
        raise ValueError('输入有效维数不足，请减少独立成分数或移除共线列')
    if algorithm.startswith('gaussian_process') and (
        len(x) > 800 or len(train) + meta.get('resampling', {}).get('added', 0) > 800 or classes > 10
    ):
        raise ValueError('高斯过程限 800 行、最多 10 个类别')
    if features and meta.get('constant_features') == features:
        raise ValueError('训练集所有特征均为常量，请检查特征列')
    if 'tree_depth' in params:
        leaves = 2 ** params['tree_depth']
        if leaves * params['n_estimators'] * max(1, classes) > 420_000:
            raise ValueError('预计提升树模型过大，请降低树深或树数量')
    if 'max_depth' in params:
        leaves = min(len(train), 2 ** params['max_depth'])
        if leaves * params.get('n_estimators', 1) * (max(1, classes) + 8) > 8_000_000:
            raise ValueError('预计树模型过大，请降低树深或树数量')
    return result
