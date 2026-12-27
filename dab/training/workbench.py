"""Offline, bounded CSV profiling and preparation by the training worker."""

import hashlib
import math
import re
from collections import Counter
from datetime import date, timedelta

import numpy as np

from . import recipes
from .data import prepare, profile


def demo(task):
    """A reproducible small example with IDs, dates, blanks, categories and duplicates."""
    rng = np.random.default_rng(42)
    header = [
        '客户编号',
        '地区',
        '客户流失' if task == 'classification' else '下月消费',
        '访问次数',
        '订单数',
        '消费金额',
        '入会日期',
        '会员等级',
    ]
    rows = []
    for i in range(300):
        visits = int(rng.integers(2, 42))
        orders = int(rng.binomial(visits, 0.3))
        region = ['华北', '华东', '华南', '西南'][i % 4]
        spend = round(orders * float(rng.uniform(20, 120)), 2)
        active = visits + orders + 6 * (i % 4 == 1) + rng.normal(0, 8)
        if task == 'classification':
            target = '流失' if active < 18 else '留存'
        else:
            target = str(round(max(0, 0.6 * spend + 4 * visits + rng.normal(0, 50)), 2))
        rows.append(
            [
                f'C{i + 1:04d}',
                region,
                target,
                str(visits),
                str(orders),
                '' if i % 17 == 0 else str(spend),
                str(date(2023, 1, 1) + timedelta(days=i)),
                '金卡' if orders > 8 else '普通',
            ]
        )
    return recipes.csv_bytes(header, rows + [rows[0], rows[23], rows[101]])


def numeric(values):
    try:
        result = np.array([float(v) if v else np.nan for v in values], dtype=np.float64)
    except (ValueError, OverflowError):
        return None
    blanks = values.count('')
    if blanks == len(values) or np.isnan(result).sum() != blanks or (np.abs(result) > 1e12).any():
        return None
    return result


def describe(key, values):
    counts = Counter(values)
    blanks = counts.pop('', 0)
    unique = len(counts)
    series = numeric(values)
    info = dict(name=key, missing=blanks, distinct=unique, constant=unique <= 1)
    if series is not None:
        clean = series[~np.isnan(series)]
        low, q1, median, q3, high = np.quantile(clean, [0, 0.25, 0.5, 0.75, 1])
        width = q3 - q1
        bins = np.histogram(clean, bins=8)[0].tolist() if high > low else [len(clean)]
        info.update(
            kind='number',
            minimum=float(low),
            maximum=float(high),
            mean=float(clean.mean()),
            median=float(median),
            q1=float(q1),
            q3=float(q3),
            constant=bool(low == high),
            bins=bins,
            outliers=int(((clean < q1 - 1.5 * width) | (clean > q3 + 1.5 * width)).sum()),
        )
    else:
        kind = 'category' if unique else 'empty'
        if unique and all(re.fullmatch(r'\d{4}-\d{2}-\d{2}', value) for value in counts):
            try:
                for value in counts:
                    date.fromisoformat(value)
                kind = 'date'
            except ValueError:
                pass
        info.update(kind=kind, top=[dict(value=k[:64], count=n) for k, n in counts.most_common(5)])
    info['identifier'] = bool(
        unique > 4
        and unique >= 0.9 * (len(values) - blanks)
        and re.search(r'(^id$|^id_|[_ -]id$|编号|序号|号码|流水号|标识|编码$|主键|uuid)', key, re.I)
    )
    info['high_cardinality'] = info['kind'] == 'category' and unique > 64
    return info, series


def describe_table(header, rows):
    columns, series = [], []
    for key, values in zip(header, zip(*rows)):
        info, numbers = describe(key, values)
        if numbers is not None and not info['constant'] and len(series) < 20:
            series.append((key, numbers))
        columns.append(info)
    correlations = []
    for i, (left, a) in enumerate(series):
        for right, b in series[i + 1 :]:
            mask = np.isfinite(a) & np.isfinite(b)
            count = int(mask.sum())
            if count < 3 or not np.ptp(a[mask]) or not np.ptp(b[mask]):
                continue
            with np.errstate(divide='ignore', invalid='ignore'):
                r = float(np.corrcoef(a[mask], b[mask])[0, 1])
            if math.isfinite(r):
                correlations.append(dict(left=left, right=right, r=r, count=count))
    correlations.sort(key=lambda c: -abs(c['r']))
    return dict(
        rows=len(rows),
        columns=columns,
        missing=sum(c['missing'] for c in columns),
        duplicates=len(rows) - len(set(map(tuple, rows))),
        head=[[v[:64] for v in row] for row in rows[:10]],
        correlations=correlations,
        correlation_columns=[k for k, _ in series],
    )


def inspect_table(config, data):
    if config['source'] == 'sample':
        data = demo(config['sample'])
    digest = hashlib.sha256(data).hexdigest()
    if config.get('sha256', digest) != digest:
        raise ValueError('源数据已变化，请重新分析')
    header, rows = recipes.read_csv(data)
    if 'plan' not in config:
        return dict(table=describe_table(header, rows), sha256=digest), None
    plan = config['plan']
    columns, output, removed = recipes.project(header, rows, plan)
    prepared = recipes.csv_bytes(columns, output)
    algorithm = {
        'classification': 'ridge_classifier',
        'regression': 'ridge',
        'unsupervised': 'isolation_forest',
    }[plan['task']]
    lineage = dict(
        plan=plan,
        source_columns=header,
        source_sha256=digest,
        source_rows_sha256=recipes.source_rows_hash(rows),
        version=recipes.version_hash(plan, digest),
        source_id=config.get('dataset_id'),
        source_name=config.get('dataset_name'),
        source=config['source'],
        sample=config.get('sample'),
        original_rows=len(rows),
        rows=len(output),
        removed=removed,
        sha256=hashlib.sha256(prepared).hexdigest(),
        csv_export=recipes.safe_csv(columns, output),
    )
    spec = dict(algorithm=algorithm, preprocessing='mixed', workbench=lineage)
    meta = prepare(spec, prepared)[-1]
    features = list(zip(*output))
    # Report exact copies of the target, never expose the complete label column.
    copies = (
        [
            key
            for key, values in zip(columns[:-1], features[:-1])
            if key != plan.get('group') and values == features[-1]
        ]
        if plan['target']
        else []
    )
    return dict(
        table=describe_table(columns, output),
        profile=profile(meta),
        lineage=lineage,
        target_copies=copies,
    ), prepared
