"""Synthetic approved file projection across a real HTTP scheduler boundary."""

import base64
import json
import os
import unittest
from unittest.mock import patch

from dataforge import storage
from dataforge.assets import catalog, controls, files, quality, receipts, transforms
from dataforge.etl import delivery, ledger, scoped
from dataforge.ingestion import selection, sources
from dataforge.web.auth import Denied
from tests import test_etl_projects


class SelectedETL(unittest.TestCase):
    base = test_etl_projects.ScopedETL
    reload_bridge = base.reload_bridge
    file = base.file
    grant = base.grant
    write = base.write
    release = base.release

    def setUp(self):
        self.base.setUp(self)
        self.grant('data', 'source_view', 'source_use', 'etl_run', 'etl_read')
        raw = b'order_id,region,label,secret\n001,E,0,private\n002,W,1,private\n'
        upload = dict(
            project_id=self.first,
            revision=3,
            name='Orders',
            format='csv',
            content=base64.b64encode(raw).decode(),
        )
        review = files.preview(self.admin, upload)
        self.version = files.save(
            self.admin, dict(upload, review=review['review'], base_version=None, submission_id='2' * 32)
        )['version_id']
        ref = self.root / 'sources.json'
        cols = self.flow['columns']
        ref.write_text(
            json.dumps(
                dict(
                    endpoints={},
                    sources=[
                        dict(
                            id='test',
                            name='orders',
                            project=self.first,
                            connector='project_csv',
                            version=self.version,
                            kind='file',
                            tables=dict(records=cols),
                        )
                    ],
                )
            )
        )
        self.enterContext(patch.dict(os.environ, DATAFORGE_SOURCES_FILE=str(ref)))
        self.ref = ref
        source = sources.listing(self.alice, self.first)['sources'][0]
        self.query = dict(
            inputs=[dict(source='test', version=source['version'], table='records')],
            output=[dict(index=0, column=c, name=c) for c in cols],
            order='order_id',
        )
        self.result = selection.preview(self.alice, dict(self.query, project_id=self.first, revision=3))
        self.choice = dict(self.query, proof=self.result['proof'])
        self.stage = self.root / 'inputs'
        self.stage.mkdir()
        self.mapping['staging'] = str(self.stage)
        self.bindings.write_text(json.dumps({self.first: self.mapping}))
        self.flow['selection'] = self.result['template']
        self.path.write_text(json.dumps(self.config))
        raw_script = (
            '# DAB-SELECT '
            + self.result['template']
            + '\nsource { LocalFile { path = "/inputs/${dab_run_id}/0.csv" } }\nsink { LocalFile { path = "/exchange/${dab_run_id}" } }'
        )
        self.task = self.mock.definition['taskDefinitionList'][0]
        self.task['taskParams'] = json.dumps(dict(rawScript=raw_script, startupScript='seatunnel.sh'))
        self.output = b'001,E,0\n002,W,1\n'

    def start_plan(self):
        release = self.release()
        return self.write(self.alice, **self.start, proof=release['proof'], selection=self.choice)

    def test_manual_retry_revalidates_inputs_and_does_not_replay(self):
        batch = self.start_plan()
        with self.assertRaises(ValueError):
            self.write(self.alice, 'retry', id=batch['id'])
        self.mock.instance.update(state='FAILURE')
        self.assertEqual(self.write(self.alice, 'refresh', id=batch['id'])['state'], 'failed')
        self.assertTrue(scoped.listing(self.alice, self.first)['runs'][0]['can_retry'])
        self.assertFalse((self.stage / batch['id']).exists())
        previous = self.ref.read_bytes()
        self.ref.write_text(json.dumps(dict(endpoints={}, sources=[])))
        with self.assertRaises(Denied):
            self.write(self.alice, 'retry', id=batch['id'])
        self.ref.write_bytes(previous)
        retry = self.write(self.alice, 'retry', id=batch['id'])
        self.assertEqual(retry['attempt'], 2)
        self.assertNotEqual(retry['id'], batch['id'])
        self.assertTrue((self.stage / retry['id'] / '0.csv').exists())
        self.assertEqual(self.write(self.alice, 'retry', id=batch['id']), retry)
        self.assertFalse(scoped.listing(self.alice, self.first)['runs'][1].get('can_retry'))
        self.assertEqual(sum(m == 'POST' for m, *_ in self.mock.calls), 2)

    def test_pinned_receipt_projection_restart_and_cleanup(self):
        run = self.start_plan()
        self.assertNotIn('inputs', run)
        self.assertEqual(set(self.mock.params), {'dab_run_id', 'dab_date'})
        staged = self.stage / run['id'] / '0.csv'
        self.assertEqual(staged.read_bytes(), b'order_id,region,label\n' + self.output)
        saved = ledger.load(run['id'])
        self.assertEqual(saved['selection']['proof'], self.result['proof'])
        self.assertNotIn('private', str(saved))
        self.mock.instance.update(state='SUCCESS')
        self.file(run, self.output)
        self.assertEqual(self.write(self.alice, 'refresh', id=run['id'])['state'], 'ready')
        self.assertFalse(staged.exists())
        self.assertEqual(self.write(self.alice, 'preview', id=run['id'])['rows'], 2)
        self.ref.write_text(json.dumps(dict(endpoints={}, sources=[])))
        with self.assertRaises(Denied):
            self.write(self.alice, 'preview', id=run['id'])
        self.assertNotIn('sha256', scoped.listing(self.alice, self.first)['runs'][0])

    def test_registration_receipt_permissions_and_same_bytes_different_days(self):
        first = self.start_plan()
        self.mock.instance.update(state='SUCCESS')

        def register(run):
            self.file(run, self.output)
            self.assertEqual(self.write(self.alice, 'refresh', id=run['id'])['state'], 'ready')
            saved = self.write(self.alice, 'register', id=run['id'])
            self.assertEqual(saved, self.write(self.admin, 'register', id=run['id']))
            return saved['version_id']

        v1 = register(first)
        proof = scoped.listing(self.alice, self.first)['flows'][0]['proof']
        later = self.write(
            self.alice, **dict(self.start, date='2026-01-04'), proof=proof, selection=self.choice
        )
        v2 = register(later)
        self.assertNotEqual(v1, v2)

        def assets():
            return {
                a['version_id']: a for a in catalog.build(self.alice, self.training, self.first)['assets']
            }

        rows = assets()
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[v1]['content'], rows[v2]['content'])
        self.assertEqual(rows[v1]['parents'], [self.version])
        info = rows[v1]['delivery']
        self.assertEqual(info['run_id'], first['id'])
        self.assertEqual(info['workflow'], 'orders')
        self.assertEqual(info['instance'], 91)
        self.assertEqual(info['task_version'], 1)
        self.assertEqual(info['inputs'][0]['rows'], 2)
        self.assertTrue(info['inputs'][0]['read_at'])
        self.assertNotIn('private', str(rows))
        self.assertFalse(quality.report(self.admin, self.training, self.first, v1)['blocked'])
        self.assertEqual(files.read(self.alice, self.first, v1), b'order_id,region,label\n' + self.output)
        self.assertTrue(controls.inspect(self.admin, self.training, self.first, self.version)['locks'])
        original = self.ref.read_bytes()
        self.ref.write_text(json.dumps(dict(endpoints={}, sources=[])))
        self.assertNotIn(v1, assets())
        self.ref.write_bytes(original)
        self.grant('data', 'source_use', 'source_view')
        self.assertNotIn(v1, assets())
        self.assertNotIn(v1, str(transforms.options(self.alice, self.first)))
        with self.assertRaises(Denied):
            files.read(self.alice, self.first, v1)
        with self.assertRaises(Denied):
            self.write(self.alice, 'register', id=first['id'])
        with self.assertRaises(Denied):
            files.read(self.admin, self.other, v1)
        proof = controls.inspect(self.admin, self.training, self.first, v1)['proof']
        controls.remove(
            self.admin,
            self.training,
            dict(project_id=self.first, revision=4, version=v1, proof=proof, confirmed=True),
        )
        with self.assertRaises((Denied, ValueError)):
            self.write(self.admin, 'register', id=first['id'])
        self.assertEqual(self.write(self.admin, 'preview', id=later['id'])['rows'], 2)

    def test_lost_authority_during_registration_rolls_back_all_writes(self):
        run = self.start_plan()
        self.mock.instance.update(state='SUCCESS')
        self.file(run, self.output)
        self.assertEqual(self.write(self.alice, 'refresh', id=run['id'])['state'], 'ready')
        body = dict(project_id=self.first, revision=3, action='register', id=run['id'])
        record = quality.record
        original = self.ref.read_bytes()

        def assets():
            return catalog.build(self.alice, self.training, self.first)['assets']

        def counts():
            with storage.connect() as db:
                return (
                    db.execute('SELECT count(*) FROM asset_quality').fetchone()[0],
                    db.execute('SELECT count(*) FROM asset_controls').fetchone()[0],
                    db.execute("SELECT count(*) FROM platform_audit WHERE action='data.import'").fetchone()[
                        0
                    ],
                    db.execute('SELECT count(*) FROM asset_receipts').fetchone()[0]
                    if receipts.installed(db)
                    else 0,
                )

        before, baseline = assets(), counts()
        for reason in ('session', 'source'):
            live = True

            def expire(*args):
                nonlocal live
                record(*args)
                if reason == 'session':
                    live = False
                else:
                    self.ref.write_text(json.dumps(dict(endpoints={}, sources=[])))

            try:
                with patch.object(quality, 'record', side_effect=expire), self.assertRaises(Denied):
                    scoped.write(self.alice, body, current=lambda: live)
            finally:
                self.ref.write_bytes(original)
            self.assertEqual(assets(), before)
            self.assertEqual(counts(), baseline)
            self.assertEqual(ledger.load(run['id'])['state'], 'ready')
        saved = self.write(self.alice, 'register', id=run['id'])
        self.assertEqual(self.write(self.alice, 'register', id=run['id']), saved)
        self.assertEqual(len(assets()), len(before) + 1)
        self.assertEqual(counts(), tuple(n + 1 for n in baseline))
        self.assertEqual(sum(m == 'POST' for m, *_ in self.mock.calls), 1)

    def test_invalid_output_has_no_snapshot(self):
        run = self.start_plan()
        self.mock.instance.update(state='SUCCESS')
        self.file(run, b'001,E,0\n002,W,0\n')
        result = self.write(self.alice, 'refresh', id=run['id'])
        self.assertEqual(result['state'], 'invalid')
        self.assertNotIn('sha256', ledger.load(run['id']))
        self.assertFalse((self.stage / run['id']).exists())

    def test_cannot_bypass_review_or_change_fields(self):
        release = self.release()
        for fields in (
            {},
            dict(selection=dict(self.choice, proof='0' * 64)),
            dict(selection=dict(self.choice, order='region')),
        ):
            with self.assertRaises((ValueError, Denied)):
                self.write(self.alice, **self.start, proof=release['proof'], **fields)
        self.assertFalse(list(self.stage.iterdir()))
        self.assertFalse(any(m == 'POST' for m, *_ in self.mock.calls))

    def test_generated_worker_template_is_bound_to_the_review(self):
        script = delivery.render(self.result)
        self.assertIn('DabSelection {', script)
        self.assertIn('"/inputs/${dab_run_id}/0.csv"', script)
        self.assertNotIn('001,E', script)
        self.assertEqual(script, delivery.render(dict(self.result, rows=10, sha256='other', sample=[])))
        params = dict(rawScript=script, startupScript='seatunnel.sh')
        delivery.template(self.flow, params, self.result)
        with self.assertRaises(ValueError):
            delivery.template(
                self.flow,
                dict(params, rawScript=script.replace('parallelism = 1', 'parallelism = 2')),
                self.result,
            )

    def test_missing_jdbc_driver_and_revocation_after_staging(self):
        with self.assertRaisesRegex(ValueError, '驱动'):
            delivery.template(self.flow, self.task['taskParams'], dict(inputs=[dict(connector='postgres')]))
        stage = delivery.stage

        def revoke(*args):
            stage(*args)
            self.grant()

        with patch.object(delivery, 'stage', side_effect=revoke), self.assertRaises(Denied):
            self.start_plan()
        self.assertFalse(list(self.stage.iterdir()))
        self.assertFalse(any(m == 'POST' for m, *_ in self.mock.calls))

    def test_refuse_template_with_unrelated_marker_or_missing_driver(self):
        self.task['taskParams'] = '{}'
        with self.assertRaises(ValueError):
            self.release()
