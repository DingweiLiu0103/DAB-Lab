"""Validated, declarative table transformations. No user expressions or executable objects."""

import csv
import hashlib
import io
import json
import math
import re
from datetime import date

BINARY = ('add', 'subtract', 'multiply', 'divide')
UNARY = ('square', 'log1p', 'year', 'month', 'weekday')
SUPERVISED = ('classification', 'regression')
TASKS = (*SUPERVISED, 'unsupervised')
MAX_ROWS = 20_000
MAX_COLUMNS = 129
MAX_BYTES = 16 * 1024**2


def field(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 80 or not value.isprintable():
        raise ValueError('列名须为 1–80 个可打印字符')
    return value.strip()


def names(values):
    if not isinstance(values, list) or len(values) > 128:
        raise ValueError('最多可选 128 个特征')
    items = [field(v) for v in values]
    if len(items) != len(set(items)):
        raise ValueError('列名不能重复')
    return items


def literal(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 64 or not value.isprintable():
        raise ValueError('筛选值和缺失标记须为 1–64 个可打印字符')
    return value.strip()


def finite(value):
    number = float(value)
    if not abs(number) <= 1e12:
        raise ValueError
    return number


def conditions(items, target):
    if not isinstance(items, list) or len(items) > 6:
        raise ValueError('最多设置 6 条行筛选条件')
    checked = []
    for item in items:
        if not isinstance(item, dict) or set(item) != {'column', 'op', 'value'}:
            raise ValueError('请指定筛选列、比较方式和值')
        name, op, value = field(item['column']), item['op'], literal(item['value'])
        if name == target:
            raise ValueError('请勿按目标列筛选样本')
        if op in ('gt', 'ge', 'lt', 'le'):
            try:
                finite(value)
            except (ValueError, OverflowError):
                raise ValueError('筛选阈值须为绝对值不超过 10¹² 的有限数值') from None
        elif op not in ('eq', 'ne', 'contains'):
            raise ValueError('不支持的行筛选方式')
        checked.append(dict(column=name, op=op, value=value))
    return checked


def matches(value, op, expected):
    if not value:
        return False
    if op == 'eq':
        return value == expected
    if op == 'ne':
        return value != expected
    if op == 'contains':
        return expected in value
    x, threshold = finite(value), finite(expected)
    return {'gt': x > threshold, 'ge': x >= threshold, 'lt': x < threshold, 'le': x <= threshold}[op]


def recipe(body):
    if not isinstance(body, dict) or set(body) - {
        'task',
        'features',
        'target',
        'group',
        'categorical',
        'filters',
        'missing_tokens',
        'scaling',
        'derived',
        'deduplicate',
        'drop_target',
        'drop_missing',
        'impute',
        'indicators',
        'outliers',
        'select_k',
        'bins',
        'balance',
    }:
        raise ValueError('数据处理配置无效')
    task = body.get('task')
    if task not in TASKS:
        raise ValueError('请指定预测任务或仅保留特征')
    if task == 'unsupervised' and body.get('target') not in (None, ''):
        raise ValueError('无监督数据不应包含目标列')
    target = field(body.get('target')) if task in SUPERVISED else None
    group = None if body.get('group') in (None, '') else field(body['group'])
    features = names(body.get('features'))
    categorical = names(body.get('categorical', []))
    if group and (task not in SUPERVISED or group == target or group in features):
        raise ValueError('分组列只适用于监督任务，不能作为特征或目标')
    if target in features or not set(categorical).issubset(features):
        raise ValueError('目标列不能作为特征，类别列必须在已选特征中')
    derived = body.get('derived', [])
    if not isinstance(derived, list) or len(derived) > 12:
        raise ValueError('最多添加 12 个派生特征')
    columns = set(features)
    operations = []
    for item in derived:
        if not isinstance(item, dict) or item.get('op') not in BINARY + UNARY:
            raise ValueError('未知派生特征操作')
        op = item['op']
        inputs = ('left', 'right') if op in BINARY else ('left',)
        if set(item) != {'name', 'op', *inputs}:
            raise ValueError('请指定派生特征名称和来源列')
        name = field(item['name'])
        args = {k: field(item[k]) for k in inputs}
        if group and (name == group or group in args.values()):
            raise ValueError('请勿使用分组列派生特征')
        if name in columns or name == target or target in args.values():
            raise ValueError('派生特征不能重名或使用目标列')
        if any(source in categorical for source in args.values()):
            raise ValueError('派生特征不支持按类别编码的来源列')
        operations.append(dict(name=name, op=op, **args))
        columns.add(name)
    if not 1 <= len(columns) <= 128:
        raise ValueError('请保留 1–128 个特征（含派生特征）')
    if group and len(columns) > 127:
        raise ValueError('指定分组列时最多可保留 127 个特征')
    result = dict(
        task=task, target=target, group=group, features=features, categorical=categorical, derived=operations
    )
    result['filters'] = conditions(body.get('filters', []), target)
    tokens = body.get('missing_tokens', [])
    if not isinstance(tokens, list) or len(tokens) > 12:
        raise ValueError('最多指定 12 个缺失标记')
    result['missing_tokens'] = list(dict.fromkeys(literal(t) for t in tokens))
    if any(',' in t or '，' in t for t in result['missing_tokens']):
        raise ValueError('单个缺失标记不能包含逗号')
    for key in ('deduplicate', 'drop_target', 'drop_missing', 'indicators'):
        value = body.get(key, False)
        if type(value) is not bool:
            raise ValueError('数据清洗选项无效')
        result[key] = value
    for key, choices in (
        ('impute', ('median', 'mean', 'zero')),
        ('scaling', ('standard', 'minmax', 'robust', 'none')),
        ('outliers', ('none', 'iqr')),
        ('balance', ('none', 'random', 'smote')),
    ):
        value = body.get(key, choices[0])
        if value not in choices:
            raise ValueError('特征处理选项无效')
        result[key] = value
    bins = body.get('bins', {})
    if (
        not isinstance(bins, dict)
        or set(bins) - columns
        or set(bins).intersection(categorical)
        or any(type(n) is not int or not 2 <= n <= 20 for n in bins.values())
    ):
        raise ValueError('请为选中的数值特征指定 2–20 个分箱。')
    if bins:
        result['bins'] = bins
    k = body.get('select_k', 0)
    if type(k) is not int or not 0 <= k <= 128 or (task == 'unsupervised' and k):
        raise ValueError('监督特征筛选数量应为 0–128，0 表示全部保留')
    if task != 'classification' and result['balance'] != 'none':
        raise ValueError('类别平衡仅适用于分类任务')
    if result['balance'] == 'smote' and (categorical or result['indicators']):
        raise ValueError('SMOTE 仅支持纯数值特征，请关闭缺失指示列并移除类别列')
    result['select_k'] = k
    return result


def read_csv(data):
    """Read a bounded source sheet, keeping text such as leading zeroes unchanged."""
    if not data or len(data) > MAX_BYTES:
        raise ValueError('CSV 须为非空文件且不超过 16 MiB')
    try:
        reader = csv.reader(io.StringIO(data.decode('utf-8-sig'), newline=''), strict=True)
        header = [field(item) for item in next(reader, [])]
        if not 1 <= len(header) <= MAX_COLUMNS or len(set(header)) != len(header):
            raise ValueError('CSV 首行应为 1–129 个不同的非空列名')
        rows = []
        for line, values in enumerate(reader, 2):
            if not values:
                continue
            if len(rows) >= MAX_ROWS:
                raise ValueError('表格最多 20,000 行')
            if len(values) != len(header):
                raise ValueError(f'第 {line} 行列数不一致')
            row = [v.strip() for v in values]
            if any(v and (len(v) > 512 or not v.isprintable()) for v in row):
                raise ValueError(f'第 {line} 行含不可打印字符或超过 512 字的单元格')
            rows.append(row)
    except (UnicodeError, csv.Error):
        raise ValueError('请检查 CSV 是否为 UTF-8 且引号和分隔符正确') from None
    if not rows:
        raise ValueError('表格没有数据行')
    return header, rows


def csv_bytes(header, rows):
    stream = io.StringIO(newline='')
    writer = csv.writer(stream, lineterminator='\n')
    writer.writerow(header)
    writer.writerows(rows)
    data = stream.getvalue().encode('utf-8')
    if len(data) > MAX_BYTES:
        raise ValueError('处理结果超过 16 MiB，请减少特征或行数')
    return data


def spreadsheet_csv(encoded):
    # Use the existing bounded, formula-free reader in the Web service. Never evaluate workbook code.
    from dataforge.scenarios.tables import uploaded

    sheet = iter(uploaded(dict(name='source.xlsx', content=encoded)))
    header = next(sheet, [])
    if not header or any(value is None for value in header) or len(header) > 40:
        raise ValueError('Excel 首行须有 1–40 个非空列名')
    rows = []
    for i, row in enumerate(sheet, 2):
        if i > 5001 or len(row) > len(header):
            raise ValueError('Excel 限 5,000 行数据，不可超出表头范围')
        if row:
            rows.append(row + [''] * (len(header) - len(row)))
    return csv_bytes(header, rows)


def calculate(op, values):
    if any(not v for v in values):
        return ''
    if op in ('year', 'month', 'weekday'):
        if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', values[0]):
            raise ValueError
        when = date.fromisoformat(values[0])
        return str(when.isoweekday() if op == 'weekday' else getattr(when, op))
    numbers = [finite(v) for v in values]
    a, b = numbers[0], numbers[-1]
    if op == 'divide' and not b:
        return ''
    if op == 'log1p' and a <= -1:
        return ''
    result = {
        'add': lambda: a + b,
        'subtract': lambda: a - b,
        'multiply': lambda: a * b,
        'divide': lambda: a / b,
        'square': lambda: a * a,
        'log1p': lambda: math.log1p(a),
    }[op]()
    if not abs(result) <= 1e12:
        raise ValueError
    return format(result, '.15g')


def project(header, rows, plan, *, prediction=False, external=False):
    """Apply only row-local operations. Test and prediction inputs never drop rows."""
    target = plan['target']
    features = plan['features']
    axes = [(op, [op[k] for k in ('left', 'right') if k in op]) for op in plan['derived']]
    inputs = set(features).union(*(set(cols) for _, cols in axes))
    group = None if external or prediction else plan.get('group')
    group_codes = {}
    if group:
        inputs.add(group)
        output_prefix = [group]
    else:
        output_prefix = []
    filters = [] if external or prediction else plan.get('filters', [])
    tokens = set(plan.get('missing_tokens', []))
    inputs.update(f['column'] for f in filters)
    if target and not prediction:
        inputs.add(target)
    if not inputs.issubset(header):
        raise ValueError('数据缺少目标、特征或派生特征的来源列')
    if any(op['name'] in header for op, _ in axes):
        raise ValueError('派生特征名称不能与原表列名相同')
    output = output_prefix + features + [op['name'] for op, _ in axes]
    positions = {name: i for i, name in enumerate(header)}
    seen, result = set(), []
    removed = dict(missing_target=0, missing_features=0, duplicates=0)
    if filters:
        removed['filtered'] = 0
    for i, row in enumerate(rows, 2):
        if tokens:
            row = ['' if value in tokens else value for value in row]
        try:
            keep = all(matches(row[positions[f['column']]], f['op'], f['value']) for f in filters)
        except (ValueError, OverflowError):
            raise ValueError(f'第 {i} 行无法按数值筛选，请检查类型或缺失标记') from None
        if not keep:
            removed['filtered'] += 1
            continue
        if target and not prediction and not row[positions[target]]:
            if plan['drop_target'] and not external:
                removed['missing_target'] += 1
                continue
            raise ValueError(f'第 {i} 行目标为空，请补齐或开启删除空目标行')
        values = [row[positions[key]] for key in features]
        for op, cols in axes:
            try:
                values.append(calculate(op['op'], [row[positions[k]] for k in cols]))
            except (ValueError, OverflowError):
                raise ValueError(f'第 {i} 行无法生成「{op["name"]}」，请检查日期、数值或计算范围') from None
        if plan['drop_missing'] and not (external or prediction) and '' in values:
            removed['missing_features'] += 1
            continue
        if group:
            value = row[positions[group]]
            if not value:
                raise ValueError(f'第 {i} 行分组列为空，请补齐或调整分组')
            # Persist only a dataset-local code. Never feed this column into the model.
            values.insert(0, group_codes.setdefault(value, f'G{len(group_codes) + 1:05d}'))
        if target and not prediction:
            values.append(row[positions[target]])
        if plan['deduplicate'] and not (external or prediction):
            key = tuple(values)
            if key in seen:
                removed['duplicates'] += 1
                continue
            seen.add(key)
        result.append(values)
    if target and not prediction:
        output.append(target)
    if not result:
        raise ValueError('处理后没有剩余样本，请调整清洗条件')
    return output, result, removed


def source_rows_hash(rows):
    """Order-independent evidence for the source before filtering or projection."""
    keys = sorted(hashlib.sha256(json.dumps(row, ensure_ascii=False).encode()).digest() for row in rows)
    return hashlib.sha256(b''.join(keys)).hexdigest()


def version_hash(plan, source_sha256):
    details = json.dumps([source_sha256, plan], sort_keys=True).encode()
    return hashlib.sha256(details).hexdigest()


def safe_csv(header, rows):
    """Offer CSV only for content that will not be treated as spreadsheet formulas."""
    return not any(
        text.startswith(('=', '+', '-', '@', '＝', '＋', '－', '＠'))
        and not re.fullmatch(r'[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?', text)
        for row in (header, *rows)
        for text in row
    )
