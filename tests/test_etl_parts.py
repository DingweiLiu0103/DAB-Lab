"""A synthetic SeaTunnel landing directory, never a real Worker or user file."""

import hashlib
import json
import sqlite3
import unittest
from unittest.mock import patch

from dataforge import storage
from dataforge.etl import config, ledger, parts
from tests import test_etl


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


class Parts(unittest.TestCase):
    reload_bridge = test_etl.ETL.reload_bridge
    call = test_etl.ETL.call
    safe = test_etl.ETL.safe

    def setUp(self):
        test_etl.ETL.setUp(self)
        self.flow.update(header=True, format='parts-v1', max_rows=100000)
        self.bridge = self.reload_bridge()
        self.run = self.call(self.start)
        self.mock.instance.update(state='SUCCESS')
        self.directory = self.landing / self.run['id']
        self.directory.mkdir()
        self.manifest = dict(run=self.run['id'], columns=self.flow['columns'], parts=[])
        self.one = self.append(b'order_id,region,label\n001,E,0\n')
        self.two = self.append(b'order_id,region,label\n002,W,1\n')
        self.seal()

    def append(self, raw, n=1, kind='csv'):
        index = len(self.manifest['parts'])
        name = f'part-{index:05d}-v37.{kind}'
        self.manifest['parts'].append(
            dict(name=name, version='37', size=len(raw), rows=n, sha256=digest(raw))
        )
        path = self.directory / name
        path.write_bytes(raw)
        return path

    def seal(self):
        raw = json.dumps(self.manifest).encode()
        (self.directory / 'manifest.json').write_bytes(raw)
        (self.directory / '_SUCCESS').write_text(digest(raw), encoding='ascii')

    def refresh(self):
        return self.call(dict(action='refresh', id=self.run['id']))

    def unpublished(self):
        self.assertNotEqual(ledger.load(self.run['id'])['state'], 'ready')
        with storage.connect() as db:
            self.assertFalse(db.execute('SELECT 1 FROM etl_snapshots').fetchone())

    def test_above_both_limits_atomic_slice_and_replay(self):
        self.manifest['parts'].clear()
        header = b'order_id,region,label\n'
        expected = hashlib.sha256(header)
        for part in range(5):
            body = b''.join(
                f'{i:06d},{"a" * 450},{i % 2}\n'.encode() for i in range(part * 8000, (part + 1) * 8000)
            )
            self.append(header + body, 8000)
            expected.update(body)
        self.seal()
        ready = self.refresh()
        self.assertEqual(ready['state'], 'ready', ready.get('message'))
        self.assertEqual(ready['rows'], 40000)
        self.assertGreater(ready['size'], 16 * 1024**2)
        self.assertEqual(ready['sha256'], expected.hexdigest())
        self.assertEqual(len(ready['parts']), 5)
        base = dict(id=ready['id'], sha256=ready['sha256'])
        for action in ('training', 'scenario'):
            with self.assertRaises(ValueError):
                self.call(dict(base, action=action))
        self.one.unlink()
        self.assertEqual(len(self.call(dict(action='preview', id=base['id']))['sample']), 5)
        body = dict(base, action='slice', first=7999, count=5, columns=['order_id', 'label'], confirmed=True)
        for change in [
            dict(sha256='bad'),
            dict(confirmed=False),
            dict(count=20001),
            dict(first=40000),
            dict(columns=['other']),
        ]:
            with self.assertRaises(ValueError):
                self.call(dict(body, **change))
        child = self.call(body)
        self.assertEqual(self.call(body)['id'], child['id'])
        self.assertEqual(child['parent'], ready['id'])
        self.assertEqual(
            ledger.read(child), b'order_id,label\n007998,0\n007999,1\n008000,0\n008001,1\n008002,0\n'
        )
        self.assertTrue(
            self.call(dict(action='training', id=child['id'], sha256=child['sha256']))['dataset_id']
        )
        self.assertEqual(len(self.bridge.status()['runs']), 2)

    def test_parquet_parts_preserve_types_and_leading_zero(self):
        import duckdb

        self.one.unlink()
        self.two.unlink()
        self.manifest['parts'].clear()
        with duckdb.connect(config={'threads': '1'}) as db:
            for i in (1, 2):
                target = self.root / f'{i}.parquet'
                db.execute(
                    f"copy (select '00{i}' as order_id,'E' as region,1 as label) to ? (format parquet)",
                    [str(target)],
                )
                self.append(target.read_bytes(), kind='parquet')
        self.seal()
        ready = self.refresh()
        self.assertEqual(ready['state'], 'ready', ready.get('message'))
        self.assertEqual(ledger.read(ready), b'order_id,region,label\n001,E,1\n002,E,1\n')
        self.assertEqual(ready['types'], ['VARCHAR', 'VARCHAR', 'INTEGER'])

    def test_missing_marker_then_retry_missing_part_and_changed_manifest(self):
        (self.directory / '_SUCCESS').unlink()
        self.assertEqual(self.refresh()['state'], 'invalid')
        self.seal()
        self.two.unlink()
        self.assertEqual(self.refresh()['state'], 'invalid')
        self.manifest['parts'].pop()
        self.append(b'order_id,region,label\n009,W,1\n')
        self.seal()
        self.assertEqual(self.refresh()['state'], 'invalid')
        self.unpublished()

    def test_wrong_digest_and_interrupted_transfer(self):
        self.two.write_bytes(b'order_id,region,label\n003,W,1\n')
        self.assertEqual(self.refresh()['state'], 'invalid')
        self.two.write_bytes(b'short')
        self.assertEqual(self.refresh()['state'], 'invalid')
        self.unpublished()

    def test_manifest_validation(self):
        a, b = self.manifest['parts']
        for altered in (
            dict(b, name='../other.csv'),
            dict(b, version='36'),
            dict(b, size=90000000),
            dict(b, rows=20001),
            dict(b, sha256=a['sha256']),
            a,
        ):
            with self.assertRaises(ValueError):
                parts.validate(dict(self.manifest, parts=[a, altered]), self.run['id'], self.flow)
        with self.assertRaises(ValueError):
            parts.validate(self.manifest, self.run['id'], dict(self.flow, max_rows=1))
        with self.assertRaises(ValueError):
            config._workflow(dict(self.flow, format='other'))
        with self.assertRaises(ValueError):
            config._workflow(dict(self.flow, format='parts-v1'), scoped=True)

    def test_cross_part_key_and_schema(self):
        self.manifest['parts'].pop()
        self.append(b'order_id,region,label\n001,W,1\n')
        self.seal()
        self.assertEqual(self.refresh()['state'], 'invalid')
        self.unpublished()

    def test_schema_drift(self):
        self.manifest['parts'].pop()
        self.append(b'order_id,label,region\n002,1,W\n')
        self.seal()
        self.assertEqual(self.refresh()['state'], 'invalid')
        self.unpublished()

    def test_disk_full_mid_publish_rolls_back_and_recovers(self):
        def fail(db, run, stream):
            db.execute("INSERT INTO etl_snapshots VALUES('partial',X'00')")
            raise sqlite3.OperationalError('disk full')

        with patch.object(parts, 'publish', fail):
            self.assertEqual(self.refresh()['state'], 'invalid')
        self.unpublished()
        self.assertEqual(self.refresh()['state'], 'ready')

    def test_replacement_during_read(self):
        original = parts.Landing.recheck

        def overwrite(landing):
            self.one.write_bytes(b'replaced')
            original(landing)

        with patch.object(parts.Landing, 'recheck', overwrite):
            self.assertEqual(self.refresh()['state'], 'invalid')
        self.unpublished()

    def test_link_to_external_file_rejected(self):
        target = self.root / 'elsewhere.csv'
        self.two.rename(target)
        self.two.hardlink_to(target)
        self.assertEqual(self.refresh()['state'], 'invalid')
        self.unpublished()

    def test_corruption_blocks_derivation(self):
        ready = self.refresh()
        with storage.connect() as db:
            saved = ledger.read(ready)
            db.execute('UPDATE etl_snapshots SET data=?', (saved[:-2] + b'2\n',))
        with self.assertRaises(ValueError):
            self.call(
                dict(
                    action='slice',
                    first=1,
                    count=1,
                    columns=['order_id'],
                    sha256=ready['sha256'],
                    id=ready['id'],
                    confirmed=True,
                )
            )
        self.assertEqual(len(self.bridge.status()['runs']), 1)

    def test_unlisted_file(self):
        (self.directory / 'other').touch()
        self.assertEqual(self.refresh()['state'], 'invalid')
        self.unpublished()
