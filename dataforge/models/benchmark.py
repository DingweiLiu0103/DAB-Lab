"""Stream model requests at successive load levels, one experiment per sweep."""

import json
import math
import random
import re
import threading
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from dataforge import storage as s

from . import providers

DEFAULT_LEVELS = [2, 4, 8, 16, 32, 64, 128]
_stops = {}  # Also checked between requests, without a SQLite read on every completion.


def stop(ident):
    with s.LOCK:
        if ident in _stops:
            _stops[ident].set()


def _prompt(units, seed):
    words = (' red', ' blue', ' green', ' black', ' white', ' gold', ' pink', ' brown')
    rng = random.Random(seed)
    data = ''.join(words[i & 7] for i in rng.randbytes(units))
    return 'Colors:' + data + '\nWrite a very long story using these colors.'


def _stream(lines, start):
    first = last = None
    streamed_reasoning = False
    usage = {}
    finished = False
    size = 0
    for line in lines:
        now = time.perf_counter()
        size += len(line)
        if size > 32_000_000:
            return '响应过大'
        if not line.startswith('data:'):
            continue
        data = line[5:].strip()
        if data == '[DONE]':
            finished = True
            break
        if not data:
            continue
        event = json.loads(data)
        if event.get('error'):
            return '流式接口错误'
        usage = event.get('usage') or usage
        for choice in event.get('choices') or []:
            delta = choice.get('delta') or {}
            streamed_reasoning |= bool(delta.get('reasoning_content') or delta.get('reasoning'))
            if any(delta.get(k) for k in ('content', 'reasoning_content', 'reasoning')):
                if first is None:
                    first = now
                last = now
            if choice.get('finish_reason') is not None:
                finished = True
    if not finished:
        return '流式响应中断或不支持 SSE'
    elapsed = time.perf_counter() - start
    inputs = usage.get('prompt_tokens')
    outputs = usage.get('completion_tokens')
    if type(inputs) is not int or inputs <= 0:
        return '流式响应未提供 prompt_tokens，无法校准'
    if type(outputs) is not int or outputs < 0:
        outputs = None
    ttft = first - start if first is not None else None
    details = usage.get('completion_tokens_details') or {}
    hidden = (details.get('reasoning_tokens') or usage.get('reasoning_tokens')) and not streamed_reasoning
    tpot = None
    if not hidden and outputs and outputs > 1 and first is not None and last > first:
        tpot = (last - first) / (outputs - 1)
    return {'seconds': elapsed, 'input': inputs, 'output': outputs, 'ttft': ttft, 'tpot': tpot}


def _request(http, model, prompt, limit):
    import httpx

    payload = {
        'model': model['model'],
        'messages': [{'role': 'user', 'content': prompt}],
        'stream': True,
        'stream_options': {'include_usage': True},
    }
    if model.get('provider') == 'openai' and re.match(r'^(gpt-5|o[134])', model['model']):
        payload['max_completion_tokens'] = limit
    else:
        payload.update(max_tokens=limit, temperature=0)
    try:
        request = http.build_request('POST', 'chat/completions', json=payload)
        start = time.perf_counter()
        response = http.send(request, stream=True)
        try:
            if response.status_code != 200:
                return f'HTTP {response.status_code}'
            return _stream(response.iter_lines(), start)
        finally:
            response.close()
    except httpx.HTTPError:
        return '连接失败或超时'
    except (ValueError, TypeError, AttributeError):
        return '流式响应格式异常'


def configuration(body):
    levels = body.get('levels', [body['concurrency']] if 'concurrency' in body else DEFAULT_LEVELS)
    if (
        not isinstance(levels, list)
        or not 1 <= len(levels) <= 8
        or any(type(v) is not int or not 1 <= v <= 128 for v in levels)
        or levels != sorted(set(levels))
        or (len(levels) > 1 and any(v not in [1, *DEFAULT_LEVELS] for v in levels))
    ):
        raise ValueError('请选择从小到大的并发档位，或指定 1–128 的固定并发数')
    # An unset count sends one batch at each width. Explicit counts retain the
    # original rolling workload so saved experiments can be replayed exactly.
    total = body.get('total')
    if total is not None and (type(total) is not int or not levels[-1] <= total <= 1024):
        raise ValueError('每档请求数必须不小于最高并发数，且不能超过 1024')
    mode = body.get('mode', 'short')
    short_tokens = body.get('short_tokens', 256)
    long_tokens = body.get('long_tokens', 8192)
    max_tokens = body.get('max_tokens', 256)
    if mode not in ('short', 'long', 'both'):
        raise ValueError('请选择上下文长度')
    if 'long_chars' in body or any(
        type(v) is not int or not 32 <= v <= 131072 for v in (short_tokens, long_tokens)
    ):
        raise ValueError('输入长度应为 32–131072 Token')
    if mode == 'both' and short_tokens >= long_tokens:
        raise ValueError('长上下文的输入 Token 必须大于短上下文')
    if type(max_tokens) is not int or not 1 <= max_tokens <= 16384:
        raise ValueError('单次最大输出应为 1–16384 Token')
    targets = {'short': [short_tokens], 'long': [long_tokens], 'both': [short_tokens, long_tokens]}
    return {
        'architecture': 'benchmark',
        'concurrency': levels[-1],
        'levels': levels,
        'requests_per_level': total,
        'mode': mode,
        'targets': targets[mode],
        'max_tokens': max_tokens,
    }


def stage_requests(config, width):
    count = config['requests_per_level']
    return width if count is None else count


def progress(rows):
    success = sum(row['success'] for row in rows)
    failed = sum(row['failed'] for row in rows)
    return {
        'completed': success + failed,
        'success': success,
        'failed': failed,
        'seconds': round(sum(row['seconds'] for row in rows), 4),
        'stages': sum(row['status'] == 'completed' for row in rows),
    }


def experiment(model, config, name):
    return {
        'id': s.uid(),
        'name': name.strip()[:120] or '并发测试 · ' + model['model'],
        'grading_kind': 'benchmark',
        'models': [model],
        'config': config,
        'created_at': s.now(),
        'status': 'queued',
        'stats': progress([]),
        'cancel_requested': False,
        'total': sum(stage_requests(config, width) for width in config['levels']) * len(config['targets']),
        'manifest': {'protocol': 'stream-sweep-v1', 'datasets': [], 'config': config},
    }


def import_history():
    """Copy earlier connection-level summaries exactly once. Keep source records intact."""
    for archive in s.all_of('benchmarks'):
        with s.LOCK, s.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            marker = ('imported-benchmarks', archive['id'])
            if db.execute('SELECT 1 FROM objects WHERE kind=? AND id=?', marker).fetchone():
                continue
            for run in archive.get('rows', []):
                stages = [r for r in (run.get('previous'), run) if r]
                level = run['concurrency']
                kind = 'target' if run.get('target') else 'chars'
                targets = [stage.get(kind) for stage in stages]
                cfg = {
                    'architecture': 'benchmark',
                    'concurrency': level,
                    'levels': [level],
                    'requests_per_level': run['total'],
                    'max_tokens': run.get('max_tokens', 256),
                    'mode': 'both'
                    if len(stages) == 2
                    else ('long' if run.get('mode') == 'long' else 'short'),
                    'targets': targets,
                    'legacy': True,
                    'characters': kind == 'chars',
                }
                model = {'id': archive['id'], 'model': run['model'], 'name': run['model']}
                item = experiment(model, cfg, f'并发测试 · {level} 路 · {run["model"]}')
                rows = []
                for stage in stages:
                    row = {k: v for k, v in stage.items() if k not in ('previous', 'history')}
                    row['target'] = stage.get(kind)
                    row['mean_ttft_ms'] = (stage.get('ttft_ms') or {}).get('mean')
                    row['mean_request_tps'] = (stage.get('request_tps') or {}).get('mean')
                    rows.append(row)
                item.update(
                    id=run['job'],
                    created_at=run['started_at'],
                    status=run['status'],
                    results=rows,
                    stats=progress(rows),
                    error=run.get('problem'),
                )
                db.execute(
                    'INSERT OR IGNORE INTO objects VALUES (?,?,?)',
                    ('experiments', item['id'], json.dumps(item, ensure_ascii=False)),
                )
            db.execute('INSERT INTO objects VALUES (?,?,?)', (*marker, '{}'))


def _average(values):
    return round(sum(values) / len(values), 4) if values else None


def distribution(samples, success, failed):
    """Nearest-rank percentiles of successful requests. Never infer tails from means."""
    attempts = success + failed
    values = {'success_rate': success / attempts if attempts else None}
    for source, suffix in [('seconds', 'ms'), ('ttft', 'ttft_ms')]:
        ordered = sorted(
            v
            for r in samples
            for v in [r.get(source)]
            if type(v) in (float, int) and math.isfinite(v) and v >= 0
        )
        complete = success > 0 and len(samples) == len(ordered) == success
        for p in (50, 95, 99):
            values[f'p{p}_{suffix}'] = (
                round(ordered[math.ceil(success * p / 100) - 1] * 1000, 4) if complete else None
            )
    return values


def with_distribution(stage):
    """Enrich old rows in memory without modifying the immutable result."""
    return {
        **stage,
        **distribution(stage.get('samples') or [], stage['success'], stage['failed']),
    }


USAGE_FIELDS = {
    'probes': '校准请求数',
    'probe_input': '校准输入 Token',
    'probe_output': '校准输出 Token',
    'requests': '正式请求数',
    'request_input': '正式输入 Token',
    'request_output': '正式输出 Token',
}


def request_usage(exp):
    """Account for calibration even if no level was saved. Never infer missing usage."""
    ledger = exp.get('calibration', {})
    results = {str(row.get('stage', i)): row for i, row in enumerate(exp.get('results', []), 1)}
    current = exp.get('current') or {}
    if exp['status'] == 'running' and current.get('stage'):
        results.setdefault(str(current['stage']), current)
    lines = []
    for index in sorted(set(results) | set(ledger), key=int):
        row = results.get(index, {})
        item = ledger.get(index)
        counts = item or row
        attempts = item.get('loads', 0) if item else 0
        count = (row['success'] + row['failed']) if row else 0
        probes = counts.get('probes')
        # A previous interrupted load may have sent additional requests. Only
        # a fully recorded, single load gives a trustworthy aggregate.
        incomplete = attempts > 1 or (attempts and (not row or row.get('status') == 'calibrating'))
        if incomplete:
            count = inputs = outputs = None
        elif count:
            inputs = row.get('request_input', row.get('input_tokens') if not row['failed'] else None)
            outputs = row.get('request_output', row.get('output_tokens') if not row['failed'] else None)
        else:
            inputs = outputs = 0
        lines.append(
            dict(
                stage=int(index),
                target=counts.get('target'),
                concurrency=counts.get('concurrency'),
                probes=probes,
                probe_input=counts.get('probe_input', 0 if probes == 0 else None),
                probe_output=counts.get('probe_output', 0 if probes == 0 else None),
                requests=count,
                request_input=inputs,
                request_output=outputs,
                incomplete=bool(incomplete),
            )
        )
    return lines


def add_usage(total, result, key):
    value = result.get(key) if isinstance(result, dict) else None
    if total is not None and type(value) is int and value >= 0:
        return total + value


class Stage:
    """One fixed input length and concurrency. Only the coordinator publishes results."""

    def __init__(self, exp, target, width, index, stopped):
        self.exp = exp
        self.ident = exp['id']
        self.model = exp['models'][0]
        self.target = target
        self.width = width
        self.index = index
        self.total = stage_requests(exp['config'], width)
        self.limit = exp['config']['max_tokens']
        self.active = self.peak = self.probes = 0
        self.request_input = self.request_output = 0
        self.ledger = exp.setdefault('calibration', {}).setdefault(
            str(index),
            dict(target=target, concurrency=width, probes=0, probe_input=0, probe_output=0, loads=0),
        )
        self.samples = []
        self.errors = Counter()
        self.lock = threading.Lock()
        self.start = self.end = None
        self.stopped = stopped

    def snapshot(self, status):
        n = len(self.samples)
        duration = (self.end or time.perf_counter()) - self.start if self.start is not None else 0
        known = n and all(r['output'] is not None for r in self.samples)
        outputs = sum(r['output'] for r in self.samples) if known else None
        return {
            'stage': self.index,
            'target': self.target,
            'concurrency': self.width,
            'total': self.total,
            'peak': self.peak,
            'probes': self.probes,
            'request_input': self.request_input,
            'request_output': self.request_output,
            'status': status,
            'success': n,
            'failed': sum(self.errors.values()),
            'errors': dict(self.errors),
            **distribution(self.samples, n, sum(self.errors.values())),
            'input_tokens': self.target * n,
            'output_tokens': outputs,
            'seconds': round(duration, 4),
            'rps': round(n / duration, 4) if duration else None,
            'output_tps': round(outputs / duration, 4) if known and duration else None,
            'mean_ms': _average([r['seconds'] * 1000 for r in self.samples]),
            'mean_ttft_ms': _average([r['ttft'] * 1000 for r in self.samples]),
            'mean_request_tps': _average([1 / r['tpot'] for r in self.samples if r['tpot']]),
        }

    def publish(self, status):
        current = self.snapshot(status)
        s.patch(
            'experiments',
            self.ident,
            {
                'current': current,
                'calibration': self.exp['calibration'],
                'stats': progress([*self.exp['results'], current]),
            },
        )

    def calibrate(self, http):
        units = 8
        for attempt in range(4):
            if s.cancel_requested(self.ident):
                return None
            self.probes += 1
            prior_input, prior_output = self.ledger['probe_input'], self.ledger['probe_output']
            self.ledger.update(probes=self.ledger['probes'] + 1, probe_input=None, probe_output=None)
            # Persist the attempt before sending. On interruption its usage stays unknown.
            self.publish('calibrating')
            result = _request(http, self.model, _prompt(units, 'warmup'), 1)
            self.ledger.update(
                probe_input=add_usage(prior_input, result, 'input'),
                probe_output=add_usage(prior_output, result, 'output'),
            )
            s.patch('experiments', self.ident, {'calibration': self.exp['calibration']})
            if isinstance(result, str):
                raise ValueError(f'校准 {self.target} Token 失败，{result}')
            observed = result['input']
            if observed == self.target:
                return units
            if attempt == 0:
                base = observed
                units += self.target - observed
            elif observed > base:
                units = 8 + round((units - 8) * (self.target - base) / (observed - base))
            else:
                units += self.target - observed
            if not 1 <= units <= 131072:
                break
        raise ValueError(f'输入校准未命中 {self.target} Token，最后一次为 {observed}，请调整目标或检查分词器')

    def send(self, http, units, number):
        prompt = _prompt(units, f'{self.ident}/{self.index}/{number}')
        with self.lock:
            if self.stopped.is_set():
                return None
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            return _request(http, self.model, prompt, self.limit)
        finally:
            with self.lock:
                self.active -= 1

    def collect(self, result, number):
        if result is None:
            return
        self.request_input = add_usage(self.request_input, result, 'input')
        self.request_output = add_usage(self.request_output, result, 'output')
        if isinstance(result, str):
            self.errors[result] += 1
        elif result['input'] != self.target:
            self.errors['实际输入 Token 与目标不符'] += 1
        elif result['ttft'] is None:
            self.errors['未收到有效输出'] += 1
        else:
            self.samples.append(dict(result, index=number))

    def run(self, http, pool, units):
        self.ledger['loads'] += 1
        self.publish('running')
        if self.stopped.is_set():
            return
        self.start = time.perf_counter()
        pending = {}
        sent = 0
        next_update = self.start + 1
        while True:
            while not self.stopped.is_set() and sent < self.total and len(pending) < self.width:
                sent += 1
                pending[pool.submit(self.send, http, units, sent)] = sent
            if not pending:
                break
            done, _ = wait(pending, timeout=0.25, return_when=FIRST_COMPLETED)
            for job in done:
                self.collect(job.result(), pending.pop(job))
            if pending and time.perf_counter() >= next_update:
                self.publish('running')
                next_update = time.perf_counter() + 1
        self.end = time.perf_counter()
        done = len(self.samples) + sum(self.errors.values())
        row = self.snapshot('completed' if done == self.total else 'cancelled')
        row.update(
            samples=sorted(self.samples, key=lambda r: r['index']),
            dataset_id='benchmark',
            task_id=str(self.index),
            model_id=self.model['id'],
            repeat=0,
        )
        self.exp['results'].append(row)
        s.save_trial(self.ident, row, progress(self.exp['results']))


def run(exp):
    stopped = threading.Event()
    with s.LOCK:
        if s.cancel_requested(exp['id']):
            return
        _stops[exp['id']] = stopped
    try:
        _run_levels(exp, stopped)
    finally:
        with s.LOCK:
            _stops.pop(exp['id'], None)


def _run_levels(exp, stopped):
    import httpx

    cfg = exp['config']
    model = exp['models'][0]
    url = providers.endpoint(model.get('provider', 'custom'), model['base_url'])
    headers = {
        'Authorization': 'Bearer ' + s.model_key(model),
        'Accept': 'text/event-stream',
        'Accept-Encoding': 'identity',
    }
    capacity = max(cfg['levels'])
    with (
        httpx.Client(
            base_url=url + '/',
            headers=headers,
            limits=httpx.Limits(max_connections=capacity, max_keepalive_connections=capacity),
            timeout=120,
            trust_env=False,
            follow_redirects=False,
            verify=providers._tls(),
        ) as http,
        ThreadPoolExecutor(max_workers=capacity, thread_name_prefix='inference') as pool,
    ):
        index = 0
        for target in cfg['targets']:
            units = None
            for width in cfg['levels']:
                index += 1
                if index <= len(exp['results']):
                    continue
                if s.cancel_requested(exp['id']):
                    return
                stage = Stage(exp, target, width, index, stopped)
                if units is None:
                    units = stage.calibrate(http)
                    if units is None:
                        return
                stage.run(http, pool, units)
                if stopped.is_set():
                    return
    if not any(row['success'] for row in exp['results']):
        raise ValueError('所有请求均失败，请查看各档失败原因。')
