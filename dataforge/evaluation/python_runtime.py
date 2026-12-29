"""Stateless, bounded Python subset for calculations on prior observations."""

import json

try:
    from pydantic_monty import Monty, __version__
except ImportError:
    Monty = None
    __version__ = None

AVAILABLE = Monty is not None and __version__ == '1.7.0'
RUNTIME = f'Monty {__version__} · Python 子集' if AVAILABLE else '需安装 pydantic-monty==1.7.0'
LIMITS = dict(
    max_feed_duration_secs=3,
    max_turn_duration_secs=3,
    max_memory=32_000_000,
    max_recursion_depth=100,
    max_total_sleep_secs=0,
)


def calculate(code, results):
    if not AVAILABLE:
        raise ValueError(RUNTIME)
    if not isinstance(code, str) or not code.strip() or len(code) > 20000:
        raise ValueError('Python 代码长度必须在 1–20000 字符之间')
    output = []
    count = 0

    def capture(stream, value):
        nonlocal count
        count += len(value)
        if count > 20000:
            raise ValueError('输出超过 20000 字符，请先汇总')
        output.append(value)

    # Fresh worker with no mounts, OS callbacks, or external functions.
    with Monty(max_processes=1, request_timeout=5) as pool:
        with pool.checkout(limits=LIMITS) as session:
            value = session.feed_run(code, inputs={'results': results}, print_callback=capture)
    encoded = json.dumps(value, ensure_ascii=False, default=str, allow_nan=False)
    if len(encoded) > 20000:
        raise ValueError('计算结果超过 20000 字符，请先汇总')
    return {'stdout': ''.join(output), 'value': json.loads(encoded)}
