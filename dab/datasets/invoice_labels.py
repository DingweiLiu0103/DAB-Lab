"""Import and validate local OCR answer sheets without retaining the uploaded file."""

import base64
import binascii
import io
import json
import math
import re
import unicodedata
import zipfile
from datetime import date, datetime
from decimal import Decimal

from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell

MAX_DOCS = 50
MAX_FIELDS = 24
LABEL_BYTES = 2 * 1024**2
KINDS = {'text', 'money', 'date'}


def _text(value, limit):
    if (
        not isinstance(value, str)
        or not 0 < len(value.strip()) <= limit
        or any(unicodedata.category(c) in ('Cs', 'Cc') for c in value)
    ):
        raise ValueError(f'请填写 1–{limit} 字的单行文本')
    return value.strip()


def filename(name):
    name = _text(name, 200)
    if not re.fullmatch(r'[^/\\:]+\.(?:pdf|jpe?g|png)', name, re.I):
        raise ValueError('文件名应带 PDF、JPG 或 PNG 扩展名，不能包含目录')
    return name


def _field_names(names):
    if not 1 <= len(names) <= MAX_FIELDS:
        raise ValueError(f'请设置 1–{MAX_FIELDS} 个评分字段')
    for name in names:
        if _text(name, 40) != name or name in ('文件名', '__proto__', 'constructor', 'prototype'):
            raise ValueError('字段名不能使用保留名称或在首尾加空格')
    if len(set(names)) != len(names):
        raise ValueError('评分字段名重复')
    return names


def schema(fields):
    if not isinstance(fields, list) or any(not isinstance(f, dict) for f in fields):
        raise ValueError('请提供评分字段列表')
    names = _field_names([f.get('name') for f in fields])
    if any(f.get('kind') not in KINDS for f in fields):
        raise ValueError('评分类型必须是文本、金额或日期')
    return dict(zip(names, [f['kind'] for f in fields]))


def decode(content, limit):
    try:
        if isinstance(content, str) and 0 < len(content) <= 4 * ((limit + 2) // 3):
            data = base64.b64decode(content, validate=True)
            if 0 < len(data) <= limit:
                return data
    except (binascii.Error, ValueError):
        pass
    raise ValueError(f'文件为空、编码无效或超过 {limit // 1024**2} MB')


def _unique(pairs):
    values = {}
    for key, value in pairs:
        if key in values:
            raise ValueError('答案表中存在重复的文件名或字段名')
        values[key] = value
    return values


def _cell(cell):
    val = cell.value
    if cell.data_type in ('e', 'f'):
        raise ValueError('请将公式或错误单元格转换为实际值')
    if isinstance(val, (date, datetime)):
        return val.strftime('%Y-%m-%d')
    if type(val) is int and re.fullmatch('0{2,128}', cell.number_format or ''):
        return str(val).zfill(len(cell.number_format))
    return val


def _excel(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if len(z.infolist()) > 300 or sum(f.file_size for f in z.infolist()) > 12 * 1024**2:
            raise ValueError('Excel 表内容过大，请只保留答案表')
    book = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
    try:
        sheet = book.worksheets[0]
        if (sheet.max_row or 0) > MAX_DOCS + 1 or (sheet.max_column or 0) > MAX_FIELDS + 1:
            raise ValueError('Excel 表超出范围，请删除多余行和列')
        rows = sheet.iter_rows(max_row=MAX_DOCS + 2, max_col=MAX_FIELDS + 2)
        headers = [_cell(c) for c in next(rows)]
        while headers and headers[-1] is None:
            headers.pop()
        if not headers or headers[0] != '文件名':
            raise ValueError('Excel 第一行请依次填写「文件名」和各评分字段')
        _field_names(headers[1:])
        pairs = []
        for cells in rows:
            row = [_cell(c) for c in cells]
            if all(c is None for c in row):
                continue
            if any(c is not None for c in row[len(headers) :]):
                raise ValueError('Excel 表有未命名的列')
            pairs.append((filename(row[0]), dict(zip(headers[1:], row[1:]))))
        return _unique(pairs)
    finally:
        book.close()


def read(body):
    raw = decode(body.get('content'), LABEL_BYTES)
    ext = str(body.get('name')).lower()
    try:
        if ext.endswith('.xlsx'):
            values = _excel(raw)
        elif ext.endswith('.json'):
            values = json.loads(
                raw.decode('utf-8-sig'), object_pairs_hook=_unique, parse_int=str, parse_float=str
            )
        else:
            raise ValueError('答案表仅支持 .xlsx 或 UTF-8 .json')
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError('请检查 JSON 语法和 UTF-8 编码') from exc
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('无法解析答案表，请使用模板另存为普通 .xlsx 或 .json 文件') from exc
    if not isinstance(values, dict) or not 1 <= len(values) <= MAX_DOCS:
        raise ValueError(f'答案表应包含 1–{MAX_DOCS} 份票据，JSON 请按文件名映射到字段对象')
    names = None
    answer = {}
    for key, row in values.items():
        file = filename(key)
        if file in answer or not isinstance(row, dict):
            raise ValueError('每个文件名只能对应一组字段')
        if names is None:
            names = _field_names(list(row))
        if set(row) != set(names):
            raise ValueError(f'{file} 的评分字段与首行不一致')
        answer[file] = {k: _literal(row[k]) if row[k] is not None else '' for k in names}
    return {'columns': names, 'answers': answer}


def _literal(value):
    if type(value) not in (str, int, float) or (type(value) is float and not math.isfinite(value)):
        raise ValueError('字段值应为文本、数字或日期')
    return _text(str(value), 512) if str(value).strip() else ''


def standard(value, kind):
    literal = _literal(value)
    if not literal:
        raise ValueError('请填写标准答案')
    if kind == 'text':
        return literal
    value = unicodedata.normalize('NFKC', literal)
    if kind == 'money':
        match = re.fullmatch(r'(?:¥\s*)?(-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?)\s*元?', value)
        if not match:
            raise ValueError('金额应为数字，最多保留两位小数')
        return format(Decimal(match[1].replace(',', '')), '.2f')
    match = re.fullmatch(r'(\d{4})[-./年](\d{1,2})[-./月](\d{1,2})日?', value)
    if match:
        try:
            return date(*map(int, match.groups())).isoformat()
        except ValueError:
            pass
    raise ValueError('日期应为有效的 YYYY-MM-DD')


def answers_for(files, fields, values):
    if not isinstance(values, dict) or set(files) != set(values):
        raise ValueError('答案表与所选票据文件名必须一一对应，请检查扩展名和大小写')
    answers = {}
    for name in files:
        row = values[name]
        if not isinstance(row, dict) or set(row) != set(fields):
            raise ValueError(f'{name} 的答案与评分字段不一致')
        answers[name] = {}
        for key, kind in fields.items():
            try:
                answers[name][key] = standard(row[key], kind)
            except ValueError as exc:
                raise ValueError(f'{name} · {key} · {exc}') from exc
    return answers


def template(body):
    fields = schema(body.get('fields'))
    names = body.get('filenames')
    if not isinstance(names, list) or len(names) > MAX_DOCS:
        raise ValueError('请检查文件名列表')
    book = Workbook(write_only=True)
    sheet = book.create_sheet('评分答案')

    def text_cell(value):
        cell = WriteOnlyCell(sheet, value=value)
        cell.data_type = 's'
        cell.number_format = '@'
        return cell

    files = [filename(name) for name in names] or ['示例.pdf']
    sheet.append([text_cell(v) for v in ['文件名', *fields]])
    for name in files:
        sheet.append([text_cell(name), *(text_cell('') for _ in fields)])
    output = io.BytesIO()
    book.save(output)
    return {'content': base64.b64encode(output.getvalue()).decode('ascii')}
