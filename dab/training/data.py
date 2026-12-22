"""Fixed data formats. Never extract an archive or accept uploaded executable objects."""

import csv
import io
import zipfile

import numpy as np
from PIL import Image


def table(data):
    reader = csv.reader(io.StringIO(data.decode('utf-8-sig'), newline=''), strict=True)
    header = next(reader, [])
    if (
        not 2 <= len(header) <= 129
        or len(set(header)) != len(header)
        or any(not field.strip() or len(field) > 80 for field in header)
    ):
        raise ValueError('CSV 需含唯一列名、1–128 个数值特征和末列分类标签')
    features, labels = [], []
    for i, row in enumerate(reader, 2):
        if len(labels) >= 20000:
            raise ValueError('表格最多 20,000 行')
        if len(row) != len(header):
            raise ValueError(f'第 {i} 行列数不匹配')
        try:
            features.append([float(v) for v in row[:-1]])
        except (ValueError, OverflowError):
            raise ValueError(f'第 {i} 行特征应为数值且不能为空') from None
        labels.append(row[-1].strip())
    x = np.asarray(features, dtype=np.float64)
    if not np.isfinite(x).all() or (np.abs(x) > 1e12).any():
        raise ValueError('特征必须为有限数值且绝对值不超过 10¹²')
    return x.astype(np.float32), labels, header[:-1]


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
            with archive.open(entry) as file:
                features.append(pixels(file.read(4 * 1024**2 + 1)))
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


def split(algorithm, data):
    vision = algorithm == 'cnn'
    if data is None:
        x, labels, columns = sample(vision)
    else:
        try:
            x, labels, columns = images(data) if vision else table(data)
        except (
            UnicodeError,
            csv.Error,
            OSError,
            zipfile.BadZipFile,
            RuntimeError,
            Image.DecompressionBombError,
        ):
            raise ValueError('请检查 ZIP 和图片是否完整、未加密，或 CSV 是否为 UTF-8') from None
    classes = sorted(set(labels))
    if not 2 <= len(classes) <= 50 or any(not v or len(v) > 64 for v in classes):
        raise ValueError('需要 2–50 个非空类别，类别名不超过 64 字符')
    ids = {label: i for i, label in enumerate(classes)}
    y = np.array([ids[v] for v in labels], dtype=np.int64)
    train, valid = [], []
    rng = np.random.default_rng(42)
    for i in range(len(classes)):
        indices = rng.permutation(np.flatnonzero(y == i))
        if len(indices) < 5:
            raise ValueError('每个类别至少需要 5 个样本')
        count = round(len(indices) * 0.2)
        valid.extend(indices[:count])
        train.extend(indices[count:])
    meta = dict(classes=classes, columns=columns, train=len(train), validation=len(valid), seed=42)
    if vision:
        meta['preprocessing'] = 'RGB 32x32 bilinear CHW / 255'
    else:
        mean = x[train].mean(axis=0, dtype=np.float64)
        scale = x[train].std(axis=0, dtype=np.float64)
        scale[scale < 1e-8] = 1
        meta.update(mean=mean.tolist(), scale=scale.tolist())
        x = ((x - mean) / scale).astype(np.float32)
    return x, y, train, valid, meta
