"""Fetch the locked DAB dataset, resuming large downloads at verified range boundaries."""

import argparse
import concurrent.futures
import http.client
import os
import random
import shutil
import sys
import time
import urllib.request
from pathlib import Path
from urllib.error import HTTPError

if not __package__:  # Support python provision/<script>.py
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dataforge import env as runtime_env

if runtime_env.get('DATAFORGE_HOME') and runtime_env.get('DATAFORGE_OFFICIAL_DATA_DIR') is None:
    os.environ['DATAFORGE_OFFICIAL_DATA_DIR'] = str(Path(runtime_env.required('DATAFORGE_HOME')) / 'data')
from dataforge.datasets import official_dab as dab

BLOCK = 8 * 1024 * 1024


def parts_dir(item):
    path = dab.data_path(item)
    return path.parent / ('.' + path.name + '.parts')


def fetch_part(item, start):
    end = min(start + BLOCK, item['size']) - 1
    target = parts_dir(item) / str(start)
    size = end + 1 - start
    if target.exists() and target.stat().st_size == size:
        return
    urls = dab._urls(item)
    if item['size'] > 5 * 1024**3:
        urls = urls[:1]  # Snapshot is too large for the Git LFS mirror.
    if len(urls) > 1 and (start // BLOCK) % 2 and item['size'] > BLOCK:
        urls.reverse()
    partial = target.with_suffix('.partial')
    for retry in range(9):
        pos = partial.stat().st_size if partial.exists() else 0
        if pos >= size:
            partial.unlink()
            pos = 0
        url = urls[retry % len(urls)]
        req = urllib.request.Request(
            url,
            headers={
                'Range': f'bytes={start + pos}-{end}',
                'User-Agent': 'DataForge/1.0',
                'Accept-Encoding': 'identity',
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=50) as response:
                if response.status == 206:
                    if response.headers.get('Content-Range') != f"bytes {start + pos}-{end}/{item['size']}":
                        raise ValueError('range mismatch')
                elif response.status != 200 or start + pos or end + 1 != item['size']:
                    raise ValueError('range unsupported')
                with partial.open('ab') as f:
                    while pos < size:
                        block = response.read(min(256 * 1024, size - pos))
                        if not block:
                            raise ValueError('short range')
                        f.write(block)
                        pos += len(block)
                partial.replace(target)
                return
        except (OSError, ValueError, http.client.HTTPException) as exc:
            delay = min(45, 1.6 ** (retry + 1)) + random.random()
            if isinstance(exc, HTTPError) and exc.code == 429:
                header = exc.headers.get('Retry-After', '30')
                delay = max(delay, min(120, int(header) if header.isdigit() else 30))
            if retry in (2, 5, 8):
                print(
                    'Retry',
                    Path(item['path']).name,
                    start,
                    type(exc).__name__,
                    getattr(exc, 'code', ''),
                    flush=True,
                )
            time.sleep(delay)
    raise RuntimeError('Unfinished range at ' + str(start))


def assemble(item):
    path = dab.data_path(item)
    folder = parts_dir(item)
    pending = folder / 'assembled.tmp'
    with pending.open('wb') as f:
        for start in range(0, item['size'], BLOCK):
            with (folder / str(start)).open('rb') as part:
                shutil.copyfileobj(part, f, 1024 * 1024)
    if not dab._verify_file(pending, item):
        pending.unlink()
        for pos in range(0, item['size'], BLOCK):
            (folder / str(pos)).unlink()
        raise ValueError('Failed pinned file check: ' + item['path'])
    pending.replace(path)
    for pos in range(0, item['size'], BLOCK):
        (folder / str(pos)).unlink()
    if not any(folder.iterdir()):
        folder.rmdir()


def fetch(names, workers):
    dab.verify_sources()
    items = [e for name in names for e in dab.data_entries(name)]
    # Make small datasets and SQL/BSON dumps available to the database loaders first.
    items.sort(
        key=lambda e: (e['size'] > 500_000_000, Path(e['path']).suffix not in ('.sql', '.bson'), e['size'])
    )
    jobs = {}
    failures = set()
    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        remaining = {}
        for e in items:
            if dab._verify_file(dab.data_path(e), e):
                continue
            folder = parts_dir(e)
            folder.mkdir(parents=True, exist_ok=True)
            offsets = range(0, e['size'], BLOCK)
            remaining[e['path']] = len(offsets)
            for pos in offsets:
                jobs[pool.submit(fetch_part, e, pos)] = e
        print('Missing', len(remaining), 'files,', len(jobs), 'parts', flush=True)
        for n, job in enumerate(concurrent.futures.as_completed(jobs), 1):
            e = jobs[job]
            rel = e['path']
            remaining[rel] -= 1
            try:
                job.result()
                if not remaining[rel] and rel not in failures:
                    assemble(e)
                    print('Verified', rel, e['size'], flush=True)
            except Exception as exc:
                failures.add(rel)
                print('Failed', rel, type(exc).__name__, flush=True)
            if n % 10 == 0:
                print(time.strftime('%H:%M:%S'), n, '/', len(jobs), flush=True)
    if failures:
        return sorted({rel.split('/')[0].removeprefix('query_') for rel in failures})
    return []


def recover(names, workers, passes=4):
    """After transient outages, retry only incomplete groups at lower concurrency."""
    pending = names
    for attempt in range(passes):
        pending = fetch(pending, workers)
        if not pending:
            return
        if attempt + 1 < passes:
            workers = max(1, workers // 2)
            print('Resuming failed groups:', ', '.join(pending), flush=True)
            time.sleep(30 * (attempt + 1))
    raise SystemExit('Retry to finish: ' + ', '.join(pending))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('datasets', nargs='*')
    cli.add_argument('--workers', type=int, default=8, choices=range(1, 33))
    opts = cli.parse_args()
    recover(opts.datasets or [d['name'] for d in dab.catalog()], opts.workers)
