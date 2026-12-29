"""Isolated stdio transport to the pinned DeepSeek Harness JS components."""

import json
import os
import shutil
import subprocess
import threading
import time

from dataforge.paths import ROOT

RUNTIME = ROOT / 'agent-runtime'
VERSION = '0.3.0-rc.4'
DEADLINE = 240
MISSING = '未加载 DeepSeek Harness。请安装 Node.js 24，在项目目录执行 npm ci --prefix agent-runtime --ignore-scripts，或使用 Docker。'
_last_check = (0, False)
_probe_lock = threading.Lock()


def _options():
    executable = shutil.which('node')
    if not executable:
        raise ValueError(MISSING)
    return dict(
        args=[
            executable,
            '--permission',
            '--allow-fs-read=' + str(RUNTIME),
            '--max-old-space-size=192',
            str(RUNTIME / 'worker.mjs'),
        ],
        cwd=RUNTIME,
        env={k: os.environ[k] for k in ('SystemRoot', 'WINDIR') if k in os.environ},
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        stderr=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
    )


def _probe():
    try:
        manifest = RUNTIME / 'node_modules' / '@deepseek-ai' / 'dsh-agent-loop' / 'package.json'
        if json.loads(manifest.read_bytes())['version'] != VERSION:
            return False
        result = subprocess.run(**_options(), input=b'{"type":"check"}\n', timeout=8)
        return result.returncode == 0 and json.loads(result.stdout) == {'type': 'ready', 'protocol': 1}
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return False


def status():
    global _last_check
    with _probe_lock:
        if time.monotonic() >= _last_check[0]:
            _last_check = (time.monotonic() + 60, _probe())
        ready = _last_check[1]
    return dict(ready=ready, version=VERSION, message='' if ready else MISSING, max_calls=8, timeout=DEADLINE)


def run(init, invoke):
    """One JS worker, no shared process state, one outstanding RPC at a time."""
    deadline = time.monotonic() + DEADLINE
    with subprocess.Popen(**_options(), stdin=subprocess.PIPE) as process:
        timer = threading.Timer(DEADLINE, process.kill)
        timer.daemon = True
        timer.start()
        try:
            for index in range(32):
                line = process.stdout.readline(2_000_001)
                if not line or len(line) > 2_000_000:
                    break
                message = json.loads(line)
                if index == 0 and message == {'type': 'ready', 'protocol': 1}:
                    response = init
                elif index and message['type'] in ('model', 'tool'):
                    response = invoke(message, deadline)
                elif index and message['type'] == 'done':
                    return message['text']
                else:
                    break
                data = json.dumps(response, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
                process.stdin.write(data.encode('utf-8') + b'\n')
                process.stdin.flush()
        finally:
            timer.cancel()
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
    if time.monotonic() >= deadline:
        raise ValueError('本轮达到 4 分钟时限，请缩小任务范围')
    raise ValueError('DSH 未能完成本轮，请检查工具参数或模型是否支持函数调用')
