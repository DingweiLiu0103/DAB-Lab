"""OpenSSH SFTP-only targets. Require a dedicated, confined account and exclusive writer."""

import base64
import hashlib
import secrets
import stat
import zipfile
from contextlib import suppress

import asyncssh

if __package__:
    from .files import MAX, archive_entries, parts
else:
    from files import MAX, archive_entries, parts


def temporary(parent):
    return parent + '/.dab-' + secrets.token_hex(16)


async def entries(client, parent):
    result = {}
    async for item in client.scandir(parent):
        if item.filename in ('.', '..'):
            continue
        if len(result) >= 1000:
            raise ValueError('当前目录超过 1,000 项')
        info = item.attrs
        mode = info.permissions or 0
        # SFTP v3 does not carry nlink in ATTRS. OpenSSH supplies it in longname.
        fields = (item.longname or '').split(None, 2)
        links = info.nlink if info.nlink is not None else (fields[1] if len(fields) > 1 else None)
        safe = stat.S_ISDIR(mode) or (stat.S_ISREG(mode) and str(links) == '1')
        result[item.filename] = info if safe else None
    return result


async def read(client, path):
    async with client.open(path, 'rb') as stream:
        if not stat.S_ISREG((await stream.stat()).permissions or 0):
            raise ValueError('仅支持普通文件')
        raw = await stream.read(MAX + 1)
    if len(raw) > MAX:
        raise ValueError('单文件上限为 2 MiB')
    return raw


async def create(client, path, raw):
    async with client.open(path, 'xb', asyncssh.SFTPAttrs(permissions=0o600)) as stream:
        if await stream.write(raw) != len(raw):
            raise ValueError('文件写入未完成')
        return (await stream.stat()).uid


async def publish(client, parent, path, raw, version):
    temp = temporary(parent)
    try:
        uid = await create(client, temp, raw)
        if version:
            info = (await entries(client, parent)).get(path.rsplit('/', 1)[1])
            if not info or uid is None or info.uid != uid or not info.permissions & stat.S_IWUSR:
                raise ValueError('仅可编辑当前账号拥有且可写的普通文件')
            if hashlib.sha256(await read(client, path)).hexdigest() != version:
                raise ValueError('文件内容已改变，请重新读取后核对')
            await client.chmod(temp, info.permissions & 0o777)
            await client.posix_rename(temp, path)
        else:
            await client.rename(temp, path)
    finally:
        with suppress(asyncssh.Error, OSError):
            await client.remove(temp)


async def extract(client, parent, path):
    raw = await read(client, path)
    dest = path + '.unpacked'
    temp = temporary(parent)
    private = asyncssh.SFTPAttrs(permissions=0o700)
    await client.mkdir(temp, private)
    directories = set()
    try:
        for names, body in archive_entries(raw):
            folder = temp
            for name in names if body is None else names[:-1]:
                folder += '/' + name
                if folder not in directories:
                    await client.mkdir(folder, private)
                    directories.add(folder)
            if body is not None:
                await create(client, folder + '/' + names[-1], body)
        await client.rename(temp, dest)
    except BaseException:
        with suppress(asyncssh.Error, OSError):
            await client.rmtree(temp)
        raise
    return dict(directory=dest.rsplit('/', 1)[1])


async def request(client, root, action, data):
    relative = data.get('path', '')
    names = [] if relative == '' and action == 'list' else parts(relative)
    parent = ''
    for name in parts(root.strip('/')) + (names if action == 'list' else names[:-1]):
        parent += '/' + name
        if not stat.S_ISDIR((await client.lstat(parent)).permissions or 0):
            raise ValueError('目录无效或包含链接')
    items = await entries(client, parent)
    if action == 'list':
        rows = [
            dict(name=k, directory=stat.S_ISDIR(v.permissions), size=v.size, modified=v.mtime)
            for k, v in items.items()
            if v and k.isprintable() and '\\' not in k
        ]
        return dict(entries=sorted(rows, key=lambda row: (not row['directory'], row['name'])))
    name = names[-1]
    path = parent + '/' + name
    info = items.get(name)
    version = data.get('version')
    if action == 'mkdir' or (action == 'write' and not version):
        if name in items:
            raise ValueError('同名文件或目录已存在，请更换名称')
    elif not info or (action not in ('delete', 'rename') and not stat.S_ISREG(info.permissions)):
        raise ValueError('文件不存在或包含链接、特殊文件')
    if action == 'read':
        raw = await read(client, path)
        return dict(content=base64.b64encode(raw).decode(), version=hashlib.sha256(raw).hexdigest())
    if action == 'write':
        raw = base64.b64decode(data['content'], validate=True)
        if len(raw) > MAX:
            raise ValueError('单文件上限为 2 MiB')
        if version and data.get('confirm') != relative:
            raise ValueError('覆盖前请确认文件路径')
        await publish(client, parent, path, raw, version)
    elif action == 'mkdir':
        await client.mkdir(path, asyncssh.SFTPAttrs(permissions=0o700))
    elif action == 'extract':
        return await extract(client, parent, path)
    elif action == 'delete':
        if data.get('confirm') != relative:
            raise ValueError('删除前请确认文件路径')
        await (client.rmdir if stat.S_ISDIR(info.permissions) else client.remove)(path)
    elif action == 'rename':
        new = parts(data['name'])
        if len(new) != 1 or new[0] in items:
            raise ValueError('请只输入未使用的新名称')
        await client.rename(path, parent + '/' + new[0])
    else:
        raise ValueError('未知操作')
    return dict(ok=True)


async def operate(client, root, action, data):
    try:
        return await request(client, root, action, data)
    except (ValueError, zipfile.BadZipFile) as exc:
        return dict(error=str(exc)[:120])
    except asyncssh.SFTPError:
        return dict(error='SFTP 操作失败，请核对文件状态、权限和服务器扩展支持')
