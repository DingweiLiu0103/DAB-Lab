"""Convert one uploaded sheet to a private SQLite table and check reference queries locally."""

import csv
import hashlib
import io
import math
import re
import sqlite3
import tempfile
import time
import zipfile
from contextlib import closing, contextmanager
from pathlib import Path

from openpyxl import load_workbook

from dataforge import storage
from dataforge.datasets import databases, invoice_labels

MAX_ROWS = 5000
MAX_COLUMNS = 40
MAX_BYTES = 4 * 1024**2


def uploaded(upload):
    if not isinstance(upload, dict):
        raise ValueError('请上传一个 CSV 或 Excel 文件')
    name = str(upload.get('name', '')).lower()
    data = invoice_labels.decode(upload.get('content'), MAX_BYTES)
    if name.endswith('.csv'):
        try:
            source = data.decode('utf-8-sig')
        except UnicodeDecodeError as exc:
            raise ValueError('CSV 请另存为 UTF-8 编码') from exc
        try:
            yield from csv.reader(io.StringIO(source, newline=''), strict=True)
        except csv.Error as exc:
            raise ValueError('CSV 格式有误，请检查引号和分隔符') from exc
        return
    if not name.endswith('.xlsx'):
        raise ValueError('仅支持 UTF-8 CSV 或 .xlsx，单个文件上限 4 MB')
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if len(z.infolist()) > 300 or sum(f.file_size for f in z.infolist()) > 24 * 1024**2:
                raise ValueError('Excel 内容过大，请仅保留要测的数据')
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
        try:
            sheet = book.worksheets[0]
            if (sheet.max_row or 0) > MAX_ROWS + 1 or (sheet.max_column or 0) > MAX_COLUMNS:
                raise ValueError('请将首个工作表限制在 5000 行数据、40 列以内')
            for row in sheet.iter_rows(
                max_row=sheet.max_row or MAX_ROWS + 2, max_col=sheet.max_column or MAX_COLUMNS + 1
            ):
                values = [invoice_labels._cell(c) for c in row]
                while values and values[-1] is None:
                    values.pop()
                yield values
        finally:
            book.close()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('无法读取工作表，请另存为普通 .xlsx 文件') from exc


def _value(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) > 2048 or '\0' in text or re.search(r'[\ud800-\udfff]', text):
        raise ValueError('单元格不能超过 2048 个字符或包含空字节')
    return text


def _column_type(values):
    values = [v for v in values if v is not None]
    if not values or not all(re.fullmatch(r'-?(?:0|[1-9][0-9]{0,14})(?:\.[0-9]{1,12})?', v) for v in values):
        return 'TEXT'
    return 'REAL' if any('.' in v for v in values) else 'INTEGER'


def path_for(key):
    if not isinstance(key, str) or not re.fullmatch(r'[a-f0-9]{64}', key):
        raise ValueError('表格版本无效')
    return storage.DATA / 'scenario-data' / (key + '.sqlite')


def _hash(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def verified(table):
    path = path_for(table['sha256'])
    if not path.is_file() or _hash(path) != table['sha256']:
        raise ValueError('场景表格缺失或校验失败，请用原文件重新创建草稿')
    return path


def prepare(upload):
    with staged(uploaded(upload)) as (table, _):
        return table


def synthetic(data):
    """Convert a small, typed JSON matrix. The agent cannot select files or submit DDL."""
    if not isinstance(data, dict):
        raise ValueError('需要返回包含 columns 和 rows 的 data 对象')
    columns = data.get('columns')
    rows = data.get('rows')
    if (
        not isinstance(columns, list)
        or not 2 <= len(columns) <= 12
        or not all(isinstance(c, str) for c in columns)
    ):
        raise ValueError('合成表需要 2–12 个字符串列名')
    if not isinstance(rows, list) or not 5 <= len(rows) <= 40:
        raise ValueError('合成表需要 5–40 行虚构数据')
    yield columns
    for i, row in enumerate(rows, 1):
        if not isinstance(row, list) or len(row) != len(columns):
            raise ValueError(f'合成表第 {i} 行和表头列数不符')
        for value in row:
            if value is not None and (
                type(value) not in (str, int, float)
                or (type(value) is float and not math.isfinite(value))
                or len(str(value)) > 200
            ):
                raise ValueError(f'合成表第 {i} 行需使用短文本、有限数字或 null')
        if not any(_value(v) is not None for v in row):
            raise ValueError(f'合成表第 {i} 行不能为空')
        yield row


@contextmanager
def staged(source, *, generated=False):
    """Commit the SQLite file only after the associated questions have also passed validation."""
    with closing(source) as records:
        header = [_value(c) for c in next(records, [])]
        if not 1 <= len(header) <= MAX_COLUMNS or not all(header):
            raise ValueError('首行需要 1–40 个非空列名')
        if len({k.casefold() for k in header}) != len(header):
            raise ValueError('列名不能重复')
        if any(len(k) > 64 or any(ord(c) < 32 for c in k) for k in header):
            raise ValueError('列名应为 1–64 字的单行文本')
        rows = []
        for line, cells in enumerate(records, 2):
            if not cells or all(v is None or v == '' for v in cells):
                continue
            if len(cells) > len(header):
                raise ValueError(f'第 {line} 行多于表头列数')
            row = [_value(v) for v in cells]
            rows.append(row + [None] * (len(header) - len(row)))
            if len(rows) > MAX_ROWS:
                raise ValueError('表格最多包含 5000 行数据')
    if not rows:
        raise ValueError('请至少提供一行示例数据')
    types = [_column_type(col) for col in zip(*rows)]
    columns = [{'name': n, 'type': t} for n, t in zip(header, types)]
    schema = ', '.join('"' + name.replace('"', '""') + '" ' + typ for name, typ in zip(header, types))
    folder = storage.DATA / 'scenario-data'
    folder.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=folder) as stage:
        temp = Path(stage) / 'data.sqlite'
        with closing(sqlite3.connect(temp)) as con, con:
            con.execute('CREATE TABLE records (' + schema + ')')
            con.executemany('INSERT INTO records VALUES (' + ','.join('?' for _ in header) + ')', rows)
            sample = [list(r) for r in con.execute('SELECT * FROM records LIMIT 3')]
        digest = _hash(temp)
        table = dict(
            sha256=digest,
            columns=columns,
            rows=len(rows),
            sample=sample,
            content_hash=storage.digest([columns, rows]),
        )
        if generated:
            table['synthetic'] = {'columns': header, 'rows': rows}
        yield table, temp
        with storage.LOCK:
            path = path_for(digest)
            if path.exists():
                verified(table)
            else:
                temp.rename(path)


def schema(table):
    columns = ', '.join('"' + col['name'].replace('"', '""') + '" ' + col['type'] for col in table['columns'])
    return f"records ({columns}) · {table['rows']} 行"


# The authoring agent may only propose a single deterministic, scalar aggregation or lookup.
_FUNCTIONS = frozenset(
    'abs avg coalesce count ifnull iif instr length like lower ltrim max min nullif replace round rtrim substr substring sum total trim upper rank dense_rank row_number'.split()
)


def _allow(action, table, column, db, trigger):
    if action == sqlite3.SQLITE_SELECT:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ and table == 'records' and db in ('main', None):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION and str(column).lower() in _FUNCTIONS:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


class Reference:
    def __init__(self, table, *, staged_path=None):
        path = staged_path if staged_path is not None else verified(table)
        self.db = sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)
        # Quoted misspellings must fail instead of silently becoming string literals.
        if hasattr(sqlite3, 'SQLITE_DBCONFIG_DQS_DML'):
            self.db.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)
        self.db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 65536)
        self.db.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 8192)
        self.db.setlimit(sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 8)
        self.db.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 64)
        self.db.setlimit(sqlite3.SQLITE_LIMIT_VDBE_OP, 30000)
        self.db.set_authorizer(_allow)
        self.deadline = time.monotonic() + 5

    def close(self):
        self.db.close()

    def value(self, sql):
        databases.safe_sql(sql)
        if not re.match(r'^\s*(?:select|with)\b', sql, re.I) or not re.search(r'\brecords\b', sql, re.I):
            raise ValueError('请使用从 records 表读取数据的 SELECT 查询')
        code = re.sub(r"""'(?:''|[^'])*'|"(?:""|[^"])*"|\x60[^\x60]*\x60|--[^\n]*|/\*[\s\S]*?\*/""", ' ', sql)
        if re.search(r'\blimit\b', code, re.I) and not re.search(r'\border\s+by\b', code, re.I):
            raise ValueError('使用 LIMIT 时请用 ORDER BY 明确排序和并列规则')
        until = min(self.deadline, time.monotonic() + 0.5)
        self.db.set_progress_handler(lambda: int(time.monotonic() > until), 1000)
        reads = []

        def audit(action, table, column, db, trigger):
            if action == sqlite3.SQLITE_READ and table == 'records':
                reads.append(column)
            return _allow(action, table, column, db, trigger)

        self.db.set_authorizer(audit)
        try:
            rows = self.db.execute(sql).fetchmany(2)
        except (sqlite3.Error, MemoryError, OverflowError) as exc:
            raise ValueError('参考 SQL 无法执行，请检查列名、函数和查询范围') from exc
        if not any(reads) and not re.search(r'\bcount\s*\(\s*\*\s*\)', code, re.I):
            raise ValueError('请通过列名或 COUNT(*) 从表格计算答案')
        if not reads or len(rows) != 1 or len(rows[0]) != 1:
            raise ValueError('参考 SQL 需从 records 返回单行单列的结果')
        value = rows[0][0]
        if value is None or isinstance(value, bytes) or not str(value).strip() or len(str(value)) > 1000:
            raise ValueError('查询结果为空或过长，请调整参考 SQL')
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError('查询结果需要是有限数值')
        return value
