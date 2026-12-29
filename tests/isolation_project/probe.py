"""Fixed synthetic probe only. No workbench imports, user source, data or credentials."""

import errno
import hashlib
import os
import socket
import sys
from pathlib import Path


def check():
    assert os.getuid() == os.getgid() == 10001
    assert not any(key.startswith(('DATAFORGE_', 'DAB_', 'PG', 'AWS_')) for key in os.environ)
    assert sys.flags.isolated and sys.flags.no_site
    assert not Path('/var/run/docker.sock').exists()
    assert [name for _, name in socket.if_nameindex()] == ['lo']
    status = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines())
    assert int(status['CapEff'], 16) == 0
    assert int(status['NoNewPrivs']) == 1 and int(status['Seccomp']) == 2
    group = Path('/sys/fs/cgroup')
    assert (group / 'cpu.max').read_text().split() == ['50000', '100000']
    assert int((group / 'pids.max').read_text()) == 16
    assert int((group / 'memory.max').read_text()) == 128 * 1024**2
    assert os.statvfs('/').f_flag & os.ST_RDONLY
    tmp = os.statvfs('/tmp')
    assert tmp.f_blocks * tmp.f_frsize <= 8 * 1024**2
    assert tmp.f_flag & os.ST_NOEXEC
    marker = Path('/tmp/one-run')
    with marker.open('xb') as handle:
        try:
            handle.write(bytes(9 * 1024**2))
        except OSError as exc:
            assert exc.errno == errno.ENOSPC
        else:
            raise AssertionError('scratch limit missing')
    rows = b'100\n200\n700'
    total = str(sum(map(int, rows.splitlines()))).encode()
    assert total == b'1000'
    print('input', hashlib.sha256(rows).hexdigest(), 'output', hashlib.sha256(total).hexdigest())
    swap = group / 'memory.swap.max'
    print('swap', swap.read_text().strip() if swap.exists() else 'unknown')


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Assertions required')
    check()
