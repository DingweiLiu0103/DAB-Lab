"""Standalone CPU worker. Only the identity and the private mailbox are shared."""

import argparse
import hmac
import json
import math
import os
import random
import secrets
import tempfile
import time
from pathlib import Path

CAPABILITY = 'mean-bootstrap-v1'


def _mac(secret, name, data):
    wire = json.dumps([name, data], sort_keys=True, allow_nan=False, separators=(',', ':')).encode()
    return hmac.digest(bytes.fromhex(secret), wire, 'sha256').hex()


def send(folder, name, secret, data):
    out = json.dumps([data, _mac(secret, name, data)]).encode()
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as stream:
        stream.write(out)
    try:
        os.replace(stream.name, folder / name)
    finally:
        Path(stream.name).unlink(missing_ok=True)


def receive(folder, name, secret):
    path = folder / name
    try:
        if path.is_symlink() or not path.is_file():
            return {}
        with path.open('rb') as reader:
            data, tag = json.loads(reader.read(512001))
        if isinstance(data, dict) and hmac.compare_digest(tag, _mac(secret, name, data)):
            return data
    except (ValueError, TypeError, OverflowError, RecursionError, OSError):
        pass
    return {}


def numeric(x):
    return type(x) in (float, int) and -1e12 <= x <= 1e12


def estimate(values):
    if not 2 <= len(values) <= 10000 or not all(map(numeric, values)):
        raise ValueError('输入必须为 2–10000 个有效数值。')
    rng = random.Random(108)
    n = len(values)
    samples = sorted(math.fsum(rng.choices(values, k=n)) / n for _ in range(400))
    return dict(mean=math.fsum(values) / n, low=samples[9], high=samples[389])


class Agent:
    capability = CAPABILITY

    def __init__(self, folder, ticket, memory):
        self.folder = folder
        self.ticket = ticket
        self.instance = secrets.token_hex(16)
        self.memory = memory
        self.answer = None

    def step(self):
        now = time.time()
        if self.ticket['expires'] <= now:
            raise ValueError('节点身份已过期。')
        secret = self.ticket['secret']
        offer = receive(self.folder, 'offer.json', secret)
        lease = offer.get('lease')
        if (
            lease
            and offer['instance'] == self.instance
            and offer['expires'] > now
            and offer['capability'] == self.capability
            and self.memory >= 64
        ):
            if not self.answer or self.answer['lease'] != lease:
                start = time.process_time()
                result = estimate(offer['values'])
                self.answer = dict(lease=lease, result=result, cpu=time.process_time() - start)
        else:
            self.answer = None
        send(
            self.folder,
            'heartbeat.json',
            secret,
            dict(
                id=self.ticket['id'],
                instance=self.instance,
                stamp=int(time.time() * 1e6),
                capability=self.capability,
                memory=self.memory,
                answer=self.answer,
            ),
        )
        return bool(self.answer)


def main():
    parser = argparse.ArgumentParser(description='执行固定的单列 CPU 均值区间估计')
    parser.add_argument('--identity', required=True, type=Path)
    parser.add_argument('--folder', required=True, type=Path)
    parser.add_argument('--memory-mib', required=True, type=int)
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args()
    agent = Agent(args.folder, json.loads(args.identity.read_text(encoding='utf8')), args.memory_mib)
    while True:
        if agent.step() and args.once:
            return
        time.sleep(0.5)


if __name__ == '__main__':
    main()
