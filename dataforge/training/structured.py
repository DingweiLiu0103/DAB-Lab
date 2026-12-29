"""Small fixed input contracts for single-object boxes, binary masks and paired labels."""

import numpy as np

from . import recipes

TARGETS = {
    'detection': ['present', 'left', 'top', 'right', 'bottom'],
    'segmentation': ['mask'],
    'multitask': ['refund', 'late'],
}
_PIXELS = [f'p{i}{j}' for i in range(8) for j in range(8)]


def features(task):
    return ['days', 'units', 'price', 'discount'] if task == 'multitask' else list(_PIXELS)


def fixture(task, seed=42, count=240):
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(count):
        if task == 'multitask':
            days, units, price, discount = map(int, rng.integers([1, 1, 10, 0], [21, 16, 501, 80]))
            rows.append(
                [days, units, price, discount, int(price > 230 and discount < 50), int(days + units > 20)]
            )
        else:
            pixels = rng.integers(0, 50, size=(8, 8))
            mask = np.zeros_like(pixels)
            box = [0] * 5
            if i % 4:
                x, y = rng.integers(0, 6, size=2)
                x2, y2 = rng.integers([x + 1, y + 1], [9, 9])
                mask[y:y2, x:x2] = 1
                pixels += mask * 190
                box = [1, x, y, x2, y2]
            target = box if task == 'detection' else [''.join(map(str, mask.flat))]
            rows.append(list(pixels.flat) + target)
    return recipes.csv_bytes(features(task) + TARGETS[task], rows)


def read(task, data, labeled):
    columns = features(task)
    header, rows = recipes.read_csv(data)
    if header != columns + (TARGETS[task] if labeled else []) or len(rows) > 4096:
        raise ValueError('请按任务模板核对列名、目标和顺序，最多 4096 行。')
    x = []
    labels = []
    for i, row in enumerate(rows, 1):
        raw = row[: len(columns)]
        if task == 'multitask':
            try:
                values = list(map(float, raw))
            except ValueError:
                raise ValueError(f'第 {i} 行需要数值特征。') from None
            if any(not 0 <= x <= 1e9 for x in values) or values[3] > 100:
                raise ValueError(f'第 {i} 行特征应非负且最多十亿，折扣为 0–100。')
        else:
            if any(not v.isascii() or not v.isdigit() or len(v) > 3 or int(v) > 255 for v in raw):
                raise ValueError(f'第 {i} 行需要 64 个 0–255 的整数灰度值。')
            values = list(map(int, raw))
        x.append(values)
        if not labeled:
            continue
        target = row[len(columns) :]
        if task == 'detection':
            if any(v not in list('012345678') for v in target):
                raise ValueError(f'第 {i} 行检测框请使用 0–8 的整数。')
            present, left, top, right, bottom = map(int, target)
            valid = (present == 0 and left == top == right == bottom == 0) or (
                present == 1 and left < right and top < bottom
            )
        elif task == 'segmentation':
            valid = len(target[0]) == 64 and set(target[0]) <= {'0', '1'}
        else:
            valid = set(target) <= {'0', '1'}
        if not valid:
            raise ValueError(f'第 {i} 行目标格式错误，请核对边界和标签。')
        labels.append(''.join(target))
    return np.array(x, dtype=np.float32), labels, columns


def targets(task, labels):
    y = np.array([list(s) for s in labels], dtype=np.float32)
    if task == 'detection':
        y[:, 1:] /= 8
    return y


def measure(task, y, pred):
    binary = pred >= 0.5
    if task == 'multitask':
        correct = binary == y
        return dict(
            refund_accuracy=float(correct[:, 0].mean()),
            late_accuracy=float(correct[:, 1].mean()),
            joint_accuracy=float(correct.all(axis=1).mean()),
        )
    if task == 'segmentation':
        overlap = (binary * y).sum(axis=1)
        size = binary.sum(axis=1) + y.sum(axis=1)

        def ratio(a, b):
            return float(np.divide(a, b, out=np.ones(len(a)), where=b > 0).mean())

        return dict(dice=ratio(2 * overlap, size), mask_iou=ratio(overlap, size - overlap))
    start = np.maximum(y[:, 1:3], pred[:, 1:3])
    end = np.minimum(y[:, 3:], pred[:, 3:])
    intersection = np.maximum(0, end - start).prod(axis=1)
    union = (y[:, 3:] - y[:, 1:3]).prod(axis=1) + (pred[:, 3:] - pred[:, 1:3]).prod(axis=1) - intersection
    iou = intersection / np.maximum(1e-9, union)
    seen = binary[:, 0]
    present = y[:, 0] == 1
    hits = int((seen & present & (iou >= 0.5)).sum())
    total = int(seen.sum() + present.sum())
    return dict(
        box_f1=2 * hits / total if total else 1.0,
        presence_accuracy=float((seen == present).mean()),
        box_recall=hits / max(1, int(present.sum())),
    )
