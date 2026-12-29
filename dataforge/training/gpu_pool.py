"""Opt-in local parallel supervision under the existing single workspace lease."""

import subprocess
import time
from uuid import UUID

from . import node_logs, resources
from .worker import launch


def devices(value):
    ids = value.split(',')
    if (
        not 2 <= len(ids) <= 8
        or len(set(ids)) != len(ids)
        or any(x != 'GPU-' + str(UUID(x[4:])) for x in ids)
    ):
        raise ValueError('请配置 2–8 个不同的完整 GPU UUID。')
    return ids


def readings():
    try:
        return subprocess.check_output(
            [
                'nvidia-smi',
                '--query-gpu=uuid,memory.total,memory.free,utilization.gpu',
                '--format=csv,noheader,nounits',
            ],
            timeout=2,
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return ''


def inventory(raw, ids):
    result = {}
    seen = set()
    for line in raw.splitlines():
        uid, *values = [x.strip() for x in line.split(',')]
        if uid not in ids:
            continue
        if uid in seen:
            result.pop(uid, None)
            continue
        seen.add(uid)
        try:
            total, free, load = map(int, values)
        except ValueError:
            continue
        if 0 <= free <= total <= 2**20 and total and 0 <= load <= 100:
            result[uid] = dict(free=free, total=total, load=load)
    return result


class Pool:
    def __init__(self, queue, token, ids, minimum):
        if not 1 <= minimum <= 2**20:
            raise ValueError('请设置有效的显存下限。')
        self.queue = queue
        self.token = token
        self.ids = ids
        self.minimum = minimum
        self.children = {}
        self.misses = dict.fromkeys(ids, 0)
        self.next_log = 0

    def _stop(self, slot, message):
        ident, child, _ = self.children[slot]
        if child.poll() is None:
            child.kill()
        child.wait()
        del self.children[slot]
        self.queue.finish(ident, message)
        node_logs.record(self.queue, self.token, ident)

    def close(self):
        for slot in list(self.children):
            self._stop(slot, '调度进程中断，请确认任务状态')

    def tick(self):
        with self.queue.open() as db:
            if not self.queue.owns_lease(db, self.token):
                raise RuntimeError('训练进程已失去队列所有权')
        now = time.monotonic()
        for slot, (ident, child, deadline) in list(self.children.items()):
            if child.poll() is not None or not self.queue.running(ident):
                self._stop(slot, '训练进程异常退出，请检查内存、驱动和容器日志')
            elif resources.exceeded(child):
                self._stop(slot, '训练进程常驻内存超过任务配额，请增加内存或减少样本')
            elif now >= deadline:
                self._stop(slot, '超过 30 分钟上限，请减少轮数或样本量')
            elif now >= self.next_log:
                node_logs.record(self.queue, self.token, ident)
        if now >= self.next_log:
            self.next_log = now + 3

    def _start(self, slot, free=None):
        if slot in self.children:
            return
        ident = self.queue.claim(self.token, device='cuda' if slot else 'cpu', free_vram=free)
        if not ident:
            return
        try:
            child = launch(self.queue, ident, slot)
        except (OSError, ValueError, KeyError, TypeError):
            self.queue.finish(ident, '请核对训练环境和分配设备')
            return
        if child is not None:
            self.children[slot] = (ident, child, time.monotonic() + 1800)
            node_logs.record(self.queue, self.token, ident, 'started')

    def refresh(self, raw):
        self.tick()
        visible = inventory(raw, self.ids)
        for uid in self.ids:
            self.misses[uid] = 0 if uid in visible else self.misses[uid] + 1
            if self.misses[uid] >= 2 and uid in self.children:
                self._stop(uid, '设备连续两次不可用，请检查设备后重新提交')
        self._start('')
        for uid in sorted(visible, key=lambda x: -visible[x]['free']):
            if visible[uid]['free'] >= self.minimum:
                self._start(uid, visible[uid]['free'])
        with self.queue.open() as db:
            waiting = db.execute("""SELECT count(*) FROM jobs WHERE status='queued'
                     AND coalesce(json_extract(config,'$.automl.neural_device'),json_extract(config,'$.device'))='cuda'""").fetchone()[
                0
            ]
        # Waiting counts are a projection. A fresh reading is mandatory before actual placement.
        cards = [
            dict(
                uuid=x,
                healthy=x in visible,
                busy=x in self.children,
                waiting=0,
                minimum=self.minimum,
                **visible.get(x, {}),
            )
            for x in self.ids
        ]
        ready = [x for x in cards if x['healthy'] and x['total'] >= self.minimum]
        for _ in range(waiting):
            if not ready:
                break
            target = min(ready, key=lambda x: (x['waiting'] + int(x['busy']), -x['free']))
            target['waiting'] += 1
        return cards
