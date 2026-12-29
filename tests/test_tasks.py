"""Read-only history over the original domain records, including lost replies."""

import json
import unittest
from unittest.mock import patch

from dataforge import storage
from dataforge.etl import ledger
from dataforge.evaluation import engine, experiments
from dataforge.platform import audit, commands, projects, tasks
from dataforge.training.queue import Queue
from dataforge.web.auth import Denied
from tests import test_commands, test_etl_projects


class History(unittest.TestCase):
    setUp = test_commands.CommandTests.setUp
    submit = test_commands.CommandTests.submit

    def listing(self):
        return tasks.listing(self.ctx, self.q, self.pid)['tasks']

    def test_receipts_rebuild_and_cancel(self):
        imported = self.submit('import', self.file)
        body = dict(
            name='job', algorithm='ridge_classifier', source='sample', device='cpu', submission_id=self.token
        )
        job = self.submit('train', body)
        with storage.connect() as db:
            db.execute("UPDATE command_results SET ids='corrupt',state='deleted'")
        self.q = Queue(self.q.path.parent)
        first = {r['kind']: r for r in self.listing()}
        self.assertEqual(first['import']['id'], imported['id'])
        self.assertEqual(first['train']['id'], job['id'])
        self.assertEqual(first['train']['status'], 'queued')
        self.assertNotIn(self.token, str(first))
        self.assertNotEqual(first['train']['receipt'], first['import']['receipt'])
        self.q.change(job['id'], 'cancel')
        with self.q.open() as db:
            db.execute("UPDATE jobs SET message='raw failure', metrics='[{}]'")
        item = next(x for x in self.listing() if x['kind'] == 'train')
        self.assertEqual(item['status'], 'cancelled')
        self.assertNotIn('raw failure', str(item))
        self.q.change(job['id'], 'delete')
        self.assertEqual(next(x for x in self.listing() if x['kind'] == 'train')['status'], 'deleted')
        with storage.connect() as db:
            self.assertEqual(
                db.execute("SELECT DISTINCT ids FROM command_results").fetchall()[0][0], 'corrupt'
            )
        with self.assertRaises(Denied):
            tasks.listing(self.member, self.q, self.pid)
        other = projects.index(self.member)['projects'][0]['id']
        self.assertEqual(tasks.listing(self.member, self.q, other)['tasks'], [])

    def test_unknown_late_receipt_and_owner_boundary(self):
        command, _ = commands._reserve(self.ctx, 'import', self.file, self.token)
        with patch.object(commands, '_deliver', side_effect=AssertionError):
            self.assertEqual(self.listing()[0]['status'], 'unknown')
            self.assertEqual(self.listing()[0]['receipt'], command['id'])
        commands._deliver(self.ctx, self.q, 'import', self.file, command)
        commands.submit(self.member, self.q, 'import', dict(self.file, name='Member only'))
        self.assertEqual(len(self.listing()), 1)
        self.assertEqual(self.listing()[0]['status'], 'done')
        self.assertNotIn('Member only', str(self.listing()))

    def test_legacy_benchmark_and_batch_no_replay(self):
        storage.patch('models', 'default', dict(secret=storage.protect('synthetic')))
        body = dict(
            name='batch',
            model_ids=['default'],
            dataset_ids=['demo-retail'],
            architectures=['single', 'react'],
            max_batch_calls=8,
            submission_id=self.token,
        )
        with patch.object(engine.WAKE, 'set') as wake:
            result = self.submit('batch', body)
        ident = result['experiments'][0]['id']
        experiments.cancel(ident)
        with storage.connect() as db:
            db.execute(
                "INSERT INTO objects VALUES('experiments','legacy',?)",
                (
                    json.dumps(
                        dict(
                            id='legacy',
                            grading_kind='benchmark',
                            models=[{'secret': 'sensitive'}],
                            status='completed',
                            stats={'completed': 3},
                            calibration={'1': {'loads': 2}},
                            results=[
                                {'prompt': 'sensitive', 'stage': 1, 'status': 'completed', 'seconds': 4}
                            ],
                        )
                    ),
                ),
            )
        with patch.object(engine.WAKE, 'set', side_effect=AssertionError):
            items = tasks.listing(self.ctx, None, self.pid)['tasks']
        self.assertEqual(wake.call_count, 1)
        self.assertNotIn('sensitive', str(items))
        batch = next(r for r in items if r['kind'] == 'batch')
        self.assertEqual({x['status'] for x in batch['children']}, {'queued', 'cancelled'})
        self.assertTrue(batch['receipt'])
        bench = next(x for x in items if x['kind'] == 'benchmark')
        self.assertEqual(bench['completed'], 3)
        self.assertEqual(bench['stages'], [dict(stage=1, status='completed', seconds=4, attempts=2)])


class Delivery(unittest.TestCase):
    setUp = test_etl_projects.ScopedETL.setUp
    reload_bridge = test_etl_projects.ScopedETL.reload_bridge
    file = test_etl_projects.ScopedETL.file
    grant = test_etl_projects.ScopedETL.grant
    release = test_etl_projects.ScopedETL.release
    write = test_etl_projects.ScopedETL.write

    def test_delivery_state_redaction_and_revoke(self):
        release = self.release()
        run = self.write(self.alice, **self.start, proof=release['proof'])
        self.file(run)
        self.mock.tasks[0].update(startTime='2026-01-01 03:02:01', endTime='2026-01-01 03:02:04')
        self.mock.instance['state'] = 'SUCCESS'
        self.write(self.admin, 'refresh', id=run['id'])
        with storage.connect() as db:
            db.execute("""UPDATE etl_runs SET record=json_set(record,'$.message','private log')""")
        before = len(self.mock.calls)

        def read():
            return tasks.listing(self.alice, None, self.first)['tasks'][0]

        self.assertNotIn('rows', read())
        self.grant('data', 'etl_read')
        item = read()
        self.assertEqual((item['status'], item['remote']), ('ready', 'SUCCESS'))
        self.assertGreater(item['bytes'], 0)
        self.assertGreater(item['rows'], 0)
        self.assertTrue(item['children'][0]['instance'])
        self.assertEqual(item['children'][0]['seconds'], 3)
        self.assertIsNotNone(item['seconds'])
        self.assertNotIn('private log', str(item))
        self.assertEqual(tasks.listing(self.admin, None, self.other)['tasks'], [])
        self.assertEqual(len(self.mock.calls), before)
        self.grant()
        with self.assertRaises(Denied):
            read()

    def test_late_and_invalid_never_project_delivery_bytes(self):
        run = dict(
            id='example',
            remote_state='SUCCESS',
            rows=20,
            size=123,
            task=10,
            task_instance=99,
            attempt=2,
            message='private debug text',
            state='discarded',
        )
        for state, reason in [('invalid', 'validation'), ('discarded', 'late_success')]:
            projected = tasks._delivery(dict(run, state=state), True)
            self.assertEqual(projected['reason'], reason)
            self.assertEqual(projected['attempt'], 2)
            self.assertNotIn('bytes', str(projected))
            self.assertNotIn('private', str(projected))

    def test_alerts_deduplicate_by_condition_and_recover(self):
        def sample():
            with patch('dataforge.platform.alerts.sample', return_value=({}, [])):
                audit.check()
                audit.check()
            with storage.connect() as db:
                return [
                    tuple(r)
                    for r in db.execute(
                        "SELECT action,target FROM platform_audit WHERE action LIKE 'alert.%' ORDER BY id"
                    )
                ]

        ledger.init()

        def add(i, state, binding='one'):
            with storage.connect() as db:
                db.execute(
                    "INSERT INTO etl_runs VALUES(?,?,?,?,?)",
                    (
                        str(i),
                        str(i),
                        1,
                        1,
                        json.dumps(
                            dict(
                                state=state,
                                binding=binding,
                                created_at='2020-01-01T00:00:00+00:00',
                                updated_at=storage.now(),
                            )
                        ),
                    ),
                )

        for i in range(10):
            add(i, 'pending')
        add(10, 'failed')
        add(11, 'failed')
        add(12, 'failed', 'two')
        self.assertEqual(len(sample()), 2)
        add(13, 'failed')
        add(14, 'ready', 'two')
        codes = {'etl_failures', 'etl_overdue', 'etl_backlog'}
        self.assertCountEqual(sample(), [('alert.open', c) for c in codes])
        with storage.connect() as db:
            db.execute("""UPDATE etl_runs SET record=json_set(record,'$.state','cancelled')
                           WHERE json_extract(record,'$.state')='pending'""")
        add(15, 'ready')
        self.assertCountEqual(sample(), [(a, c) for a in ('alert.open', 'alert.recover') for c in codes])
