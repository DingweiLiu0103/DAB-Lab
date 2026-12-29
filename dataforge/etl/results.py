"""Accept exactly one bounded local CSV per successful, correlated SeaTunnel run."""

import hashlib
import os
import re
import stat
from contextlib import ExitStack

from dataforge.training import recipes


def _read(root, ident):
    if not re.fullmatch('[0-9a-f]{32}', ident):
        raise ValueError('批次编号无效')
    # Keep Linux opens relative to a non-symlink directory descriptor, even across renames.
    directory = root / ident
    with ExitStack() as cleanup:
        if os.name == 'posix':
            folder = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            cleanup.callback(os.close, folder)
            source = folder
        else:
            if directory.is_symlink() or directory.is_junction():
                raise ValueError('拒绝读取链接目录')
            source = directory
        with os.scandir(source) as entries:
            entry = next(entries, None)
            if not entry or entry.name != 'result.csv' or next(entries, None):
                raise ValueError('每个批次须仅输出一个 result.csv 文件')
            # Windows DirEntry.stat omits the file ID and link count.
            before = (
                entry.stat(follow_symlinks=False)
                if os.name == 'posix'
                else os.stat(entry.path, follow_symlinks=False)
            )
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or entry.is_symlink():
                raise ValueError('结果文件须为普通文件且不能是链接')
        if os.name == 'posix':
            handle = os.open('result.csv', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            file = cleanup.enter_context(os.fdopen(handle, 'rb'))
        else:
            file = cleanup.enter_context((directory / 'result.csv').open('rb'))
        current = os.fstat(file.fileno())
        if (
            not stat.S_ISREG(current.st_mode)
            or current.st_nlink != 1
            or not os.path.samestat(before, current)
        ):
            raise ValueError('结果文件在读取前发生变化')
        data = file.read(recipes.MAX_BYTES + 1)
        after = os.fstat(file.fileno())
        if not data or len(data) > recipes.MAX_BYTES:
            raise ValueError('结果须为非空 CSV 且不超过 16 MiB')
        if (
            current.st_size != len(data)
            or after.st_size != len(data)
            or current.st_mtime_ns != after.st_mtime_ns
        ):
            raise ValueError('结果文件仍在写入，请核对海豚任务')
        return data


def receive(root, ident, flow):
    try:
        raw = _read(root, ident)
    except OSError:
        raise ValueError('未能读取本批次的 result.csv，请检查结果目录和共享权限') from None
    source_hash = hashlib.sha256(raw).hexdigest()
    if not flow['header']:
        raw = recipes.csv_bytes(flow['columns'], []) + raw.removeprefix(b'\xef\xbb\xbf')
    columns, rows = recipes.read_csv(raw)
    if columns != flow['columns']:
        raise ValueError('CSV 列名或顺序与批准的流程不符')
    if not flow['min_rows'] <= len(rows) <= flow['max_rows']:
        raise ValueError('结果行数超出允许范围')
    if 'key' in flow:
        index = columns.index(flow['key'])
        keys = {row[index] for row in rows}
        if '' in keys or len(keys) != len(rows):
            raise ValueError('主键有空值或重复值')
    data = recipes.csv_bytes(columns, rows)
    return data, dict(
        columns=columns,
        rows=len(rows),
        size=len(data),
        source_sha256=source_hash,
        sha256=hashlib.sha256(data).hexdigest(),
    )
