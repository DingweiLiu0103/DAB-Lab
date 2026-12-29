"""Linux file operations over the SSH channel. All paths are relative to pinned directory descriptors."""

import base64
import contextlib
import hashlib
import io
import json
import os
import secrets
import shutil
import stat
import sys
import zipfile

MAX = 2 * 1024 * 1024
# SFTP uses the platform-independent path and archive validators only.
if sys.platform == 'linux':
    import fcntl

    DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def parts(path):
    if not isinstance(path, str) or len(path) > 1024 or not path.isprintable() or '\\' in path:
        raise ValueError('路径无效')
    result = path.split('/')
    if len(result) > 32 or any(x in ('', '.', '..') or len(x.encode()) > 255 for x in result):
        raise ValueError('仅支持授权目录下的相对路径')
    return result


@contextlib.contextmanager
def folder(parent, names, create=False):
    fd = os.dup(parent)
    try:
        for name in names:
            if create:
                try:
                    os.mkdir(name, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            new = os.open(name, DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = new
        yield fd
    finally:
        os.close(fd)


def regular(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('仅支持无链接的普通文件')


def content(fd, name):
    regular(os.stat(name, dir_fd=fd, follow_symlinks=False))
    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), 'rb') as source:
        info = os.fstat(source.fileno())
        regular(info)
        data = source.read(MAX + 1)
    if len(data) > MAX:
        raise ValueError('单文件上限为 2 MiB')
    return data


def publish(fd, name, data, version=None):
    temporary = '.dab-' + secrets.token_hex(16)
    handle = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=fd)
    try:
        with os.fdopen(handle, 'wb') as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        if version:
            if hashlib.sha256(content(fd, name)).hexdigest() != version:
                raise ValueError('文件内容已改变，请重新读取后核对')
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            regular(info)
            if info.st_uid != os.geteuid() or not info.st_mode & stat.S_IWUSR:
                raise ValueError('仅可编辑当前账号拥有且可写的文件')
            os.chmod(temporary, info.st_mode & 0o777, dir_fd=fd)
            os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
        else:
            os.link(temporary, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
    finally:
        try:
            os.unlink(temporary, dir_fd=fd)
        except FileNotFoundError:
            pass


def rename(fd, name, new):
    # Atomic no-replace semantics on Linux, including directories.
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    if not hasattr(libc, 'renameat2'):
        raise ValueError('当前系统不支持安全重命名')
    if libc.renameat2(fd, name.encode(), fd, new.encode(), 1):
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))


def archive_entries(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        entries = z.infolist()
        if not entries or len(entries) > 128 or sum(v.file_size for v in entries) > 8 * MAX:
            raise ValueError('解压上限为 128 项、16 MiB')
        for entry in entries:
            names = parts(entry.filename.rstrip('/'))
            kind = stat.S_IFMT(entry.external_attr >> 16)
            if (
                kind not in (0, stat.S_IFREG, stat.S_IFDIR)
                or entry.file_size > MAX
                or entry.compress_type not in (0, 8)
                or entry.flag_bits & 1
            ):
                raise ValueError('压缩包含链接、加密文件、超限文件或不支持的格式')
            yield names, None if entry.is_dir() else z.read(entry)


def extract(fd, name):
    dest = name + '.unpacked'
    temp = '.dab-' + secrets.token_hex(16)
    raw = content(fd, name)
    os.mkdir(temp, 0o700, dir_fd=fd)
    try:
        with folder(fd, [temp]) as target:
            for names, body in archive_entries(raw):
                with folder(target, names if body is None else names[:-1], True) as parent:
                    if body is not None:
                        publish(parent, names[-1], body)
        rename(fd, temp, dest)
    except BaseException:
        shutil.rmtree(temp, dir_fd=fd)
        raise
    return {'directory': dest}


def browse(fd):
    rows = []
    with os.scandir(fd) as entries:
        for i, item in enumerate(entries):
            if i >= 1000:
                raise ValueError('当前目录超过 1,000 项，请使用终端整理')
            info = item.stat(follow_symlinks=False)
            directory = stat.S_ISDIR(info.st_mode)
            if not directory and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
                continue
            if item.name.isprintable() and '\\' not in item.name:
                rows.append(
                    dict(name=item.name, directory=directory, size=info.st_size, modified=int(info.st_mtime))
                )
    return dict(entries=sorted(rows, key=lambda row: (not row['directory'], row['name'])))


def operate(root, action, data):
    if sys.platform != 'linux':
        raise ValueError('目标文件操作仅适用于 Linux')
    path = data.get('path', '')
    items = parts(path) if path != '' else []
    if not items and action != 'list':
        raise ValueError('请选择文件')
    with folder(root, items if action == 'list' else items[:-1]) as fd:
        if action == 'list':
            return browse(fd)
        if action in ('delete', 'write', 'rename', 'extract', 'mkdir'):
            # Serialize cooperating sessions across the version check and atomic publish.
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        name = items[-1]
        if action == 'read':
            raw = content(fd, name)
            return dict(content=base64.b64encode(raw).decode(), version=hashlib.sha256(raw).hexdigest())
        if action == 'write':
            raw = base64.b64decode(data['content'], validate=True)
            if len(raw) > MAX:
                raise ValueError('单文件上限为 2 MiB')
            version = data.get('version')
            if version and data.get('confirm') != path:
                raise ValueError('覆盖前请确认文件路径')
            publish(fd, name, raw, version)
        elif action == 'mkdir':
            os.mkdir(name, 0o700, dir_fd=fd)
        elif action == 'extract':
            return extract(fd, name)
        elif action in ('delete', 'rename'):
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            directory = stat.S_ISDIR(info.st_mode)
            if not directory and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
                raise ValueError('不支持链接或特殊文件')
            if action == 'delete':
                if data.get('confirm') != path:
                    raise ValueError('删除前请确认文件路径')
                (os.rmdir if directory else os.unlink)(name, dir_fd=fd)
            else:
                new = parts(data['name'])
                if len(new) != 1:
                    raise ValueError('请只输入新名称')
                rename(fd, name, new[0])
        else:
            raise ValueError('未知操作')
    return dict(ok=True)


if __name__ == '__main__':
    request = json.load(sys.stdin)
    try:
        start = os.open('/', DIRECTORY)
        try:
            with folder(start, parts(request['root'].strip('/'))) as root:
                result = operate(root, request['action'], request['data'])
        finally:
            os.close(start)
    except BlockingIOError:
        result = dict(error='目录正在被修改，请稍后重试')
    except FileExistsError:
        result = dict(error='同名文件或目录已存在，请更换名称')
    except (ValueError, zipfile.BadZipFile) as exc:
        result = dict(error=str(exc)[:120])
    except Exception:
        result = dict(error='文件操作失败，请检查目录、权限、链接和磁盘空间。只能删除空目录。')
    print(json.dumps(result))
