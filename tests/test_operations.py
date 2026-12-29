"""Local control boundary and Linux target helper tests. No network or real credentials."""

import base64
import importlib.util
import os
import shutil
import stat
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from dataforge.web import auth, operations


class ContainerCPU(unittest.TestCase):
    def test_quota_usage_and_missing_intervals(self):
        from dataforge.training.worker import CpuSampler

        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'cpu.stat'
        sample = CpuSampler(path)
        with patch('time.monotonic', side_effect=range(0, 40, 2)):

            def read(value, cores=2):
                path.write_text(f'usage_usec {value}\nuser_usec 4\n')
                return sample.percent(cores)

            self.assertIsNone(read(1_000_000))
            self.assertEqual(read(2_000_000), 25)
            self.assertEqual(read(2_000_000), 0)
            self.assertIsNone(read(100))
            self.assertIsNone(read(200, 0.5))
            self.assertEqual(read(500_200, 0.5), 50)
            self.assertIsNone(read('invalid'))
            self.assertIsNone(read(800_000))
            self.assertIsNone(read(900_000, None))
            self.assertIsNone(read(1_000_000))
            path.unlink()
            self.assertIsNone(sample.percent(2))


class Access(unittest.TestCase):
    def setUp(self):
        self.bridge = operations.Bridge()
        self.bridge.path = '/private'
        self.bridge.request = MagicMock(return_value={})
        self.accounts = MagicMock()
        self.accounts.principal.return_value = ('admin', True)

    def test_disabled_and_member(self):
        for path, role in [('', True), ('/private', False)]:
            self.bridge.path = path
            self.accounts.principal.return_value = ('user', role)
            with self.assertRaises(auth.Denied):
                self.bridge.dispatch(self.accounts, '', {'action': 'connect', 'password': 'temporary'})
        self.bridge.request.assert_not_called()

    def test_no_password_forwarding_or_target_override(self):
        body = dict(action='connect', password='temporary')
        with self.assertRaises(ValueError):
            self.bridge.dispatch(self.accounts, '', dict(body, host='other'))
        self.bridge.dispatch(self.accounts, '', body)
        self.accounts.verify_admin.assert_called_once_with('', 'temporary')
        self.bridge.request.assert_called_once_with(self.accounts.key.return_value, 'admin', 'connect', {})

    def test_revoke_if_access_changed_in_flight(self):
        self.accounts.principal.side_effect = [('user', True), ('', False)]
        with self.assertRaises(auth.Denied):
            self.bridge.dispatch(self.accounts, '', dict(action='list'))
        self.assertEqual(self.bridge.request.call_args.args[2], 'revoke')


@unittest.skipUnless(sys.platform == 'linux', 'Linux target helper')
class Target(unittest.TestCase):
    def setUp(self):
        from ops import files, probe

        self.files = files
        self.probe = probe
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'work'
        self.root.mkdir()
        self.fd = os.open(self.root, files.DIRECTORY)
        self.addCleanup(os.close, self.fd)

    def op(self, action, path='', **kwargs):
        return self.files.operate(self.fd, action, dict(path=path, **kwargs))

    def test_file_roundtrip_and_confirm(self):
        self.op('mkdir', '子目录')
        path = '子目录/test'
        data = base64.b64encode('样本'.encode()).decode()
        self.op('write', path, content=data)
        version = self.op('read', path)['version']
        self.assertEqual(self.op('read', path)['content'], data)
        with self.assertRaises(FileExistsError):
            self.op('write', path, content='')
        with self.assertRaises(ValueError):
            self.op('write', path, content='', version=version)
        (self.root / path).chmod(0o750)
        self.op('write', path, content='', version=version, confirm=path)
        self.assertEqual(stat.S_IMODE((self.root / path).stat().st_mode), 0o750)
        with self.assertRaises(ValueError):
            self.op('write', path, content=data, version=version, confirm=path)
        self.op('rename', path, name='moved')
        with self.assertRaises(ValueError):
            self.op('delete', '子目录/moved')
        self.op('delete', '子目录/moved', confirm='子目录/moved')
        self.assertEqual(self.op('list', '子目录')['entries'], [])

    def test_path_boundaries(self):
        (self.root / 'link').symlink_to(self.root.parent)
        outside = self.root.parent / 'note'
        outside.write_text('fixture')
        os.link(outside, self.root / 'hard')
        os.mkfifo(self.root / 'fifo')
        for path in ('/tmp', '../note', './note', 'link/note', 'hard', 'fifo', 'a//b', 'a\\b'):
            with self.subTest(path=path), self.assertRaises((ValueError, OSError)):
                self.op('read', path)
        self.assertEqual(self.op('list')['entries'], [])
        self.assertEqual(outside.read_text(), 'fixture')

    def test_interrupted_and_oversize(self):
        file = self.root / 'first'
        file.write_bytes(b'original')
        version = self.op('read', 'first')['version']
        with patch.object(os, 'fsync', side_effect=OSError), self.assertRaises(OSError):
            self.op('write', 'first', content='', confirm='first', version=version)
        with self.assertRaises(ValueError):
            self.op('write', 'first', content=base64.b64encode(bytes(self.files.MAX + 1)))
        self.assertEqual(list(self.root.iterdir()), [file])
        self.assertEqual(file.read_bytes(), b'original')

    def test_archive(self):
        path = self.root / 'demo.zip'
        link = zipfile.ZipInfo('link')
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for name, body in [('../outside', b'x'), (link, b'target'), ('large', bytes(self.files.MAX + 1))]:
            with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED) as z:
                z.writestr('nested/first', b'good')
                z.writestr(name, body)
            with self.assertRaises(ValueError):
                self.op('extract', path.name)
            self.assertEqual(list(self.root.iterdir()), [path])
            self.assertFalse((self.root.parent / 'outside').exists())
        with zipfile.ZipFile(path, 'w') as z:
            z.writestr('nested/test', b'ok')
        self.op('extract', path.name)
        self.assertEqual((self.root / 'demo.zip.unpacked/nested/test').read_bytes(), b'ok')
        with self.assertRaises(FileExistsError):
            self.op('extract', path.name)

    def test_diagnostic_faults(self):
        with (
            patch.object(self.probe, 'run', return_value=None),
            patch.object(os, 'access', return_value=False),
            patch.object(self.probe, 'sample', return_value=dict(disk=[10, 100], free=3, gpus=[])),
        ):
            checks = self.probe.diagnose(str(self.root), 'python3')['checks']
        self.assertEqual(len(checks), 8)
        self.assertTrue(all(not c['ok'] and c['advice'] for c in checks))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_training_device_identity(self):
        from dataforge.training.worker import resources

        card = 'GPU-12345678-aaaa-bbbb-cccc-123456789000'
        torch = MagicMock()
        torch.cuda.mem_get_info.return_value = (512, 2048)
        torch.cuda.device_count.return_value = 1
        torch.cuda.get_device_properties.return_value.uuid = card
        with patch.dict(sys.modules, torch=torch), patch('subprocess.check_output') as smi:
            smi.return_value = card + ', 73'
            reading = resources(dict(gpu='Test'))
            self.assertEqual((reading['gpu_uuid'], reading['utilization']), (card, 73))
            smi.return_value = card + ', N/A'
            self.assertNotIn('utilization', resources(dict(gpu='Test')))
            smi.return_value = card + ', 11\n' + card + ', 90'
            self.assertNotIn('gpu_uuid', resources(dict(gpu='Test')))

    def test_metrics(self):
        with patch.object(
            self.probe,
            'run',
            return_value=(
                '0, GPU-12345678-aaaa-bbbb-cccc-123456789000, Test, 1, 73, 256, 2048\n'
                '1, N/A, Other, 2, N/A, N/A, 1024'
            ),
        ):
            stats = self.probe.sample(self.root)
        self.assertEqual(stats['disk'][1], shutil.disk_usage(self.root).total)
        self.assertGreater(stats['memory'][1], 0)
        self.assertEqual(stats['gpus'][0]['uuid'], 'GPU-12345678-aaaa-bbbb-cccc-123456789000')
        self.assertIsNone(stats['gpus'][1]['uuid'])
        self.assertEqual(stats['gpus'][0]['memory'][0], 256 * 1024**2)
        self.assertIsNone(stats['gpus'][1]['load'])
        self.assertIsNone(stats['gpus'][1]['memory'])


@unittest.skipUnless(importlib.util.find_spec('asyncssh'), 'operations container dependency')
class Leases(unittest.IsolatedAsyncioTestCase):
    async def test_interrupted_sftp_upload_never_replaces_original(self):
        from unittest.mock import AsyncMock

        from ops import sftp_files

        client = AsyncMock()
        with patch.object(sftp_files, 'create', side_effect=ConnectionResetError):
            with self.assertRaises(ConnectionResetError):
                await sftp_files.publish(client, '/work', '/work/original', b'new', 'version')
        client.posix_rename.assert_not_called()
        client.rename.assert_not_called()
        client.remove.assert_awaited_once()
        self.assertTrue(client.remove.await_args.args[0].startswith('/work/.dab-'))

    async def test_expiry(self):
        from ops import service

        conn = MagicMock()
        conn.is_closed.return_value = False
        session = service.Session(conn, 'owner', 'actor')
        self.assertFalse(session.expired())
        for field, elapsed in [('active', 601), ('started', 3601), ('contact', 61)]:
            with self.subTest(field=field), patch.object(session, field, getattr(session, field) - elapsed):
                self.assertTrue(session.expired())
        conn.is_closed.return_value = True
        self.assertTrue(session.expired())

    async def test_revoke_across_logins(self):
        from ops import service

        first = service.Session(MagicMock(), 'one', 'operator')
        second = service.Session(MagicMock(), 'two', 'operator')
        with patch.dict(service.SESSIONS, {'a': first, 'b': second}, clear=True):
            await service.dispatch('one', 'operator', 'revoke_account', {})
            self.assertFalse(service.SESSIONS)
            first.conn.close.assert_called_once()
            second.conn.close.assert_called_once()
