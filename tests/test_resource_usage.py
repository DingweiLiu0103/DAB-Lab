"""Resource rollups by project, subject and creation window, without prompt or blob exports."""

import importlib.util
import json
import unittest
from unittest.mock import patch

from dataforge import storage
from dataforge.assets import files
from dataforge.platform import projects, usage
from dataforge.web.auth import Denied
from tests import test_project_files


class ResourceUsage(unittest.TestCase):
    request = test_project_files.ProjectFiles.request
    reviewed = test_project_files.ProjectFiles.reviewed

    def setUp(self):
        test_project_files.ProjectFiles.setUp(self, training=True)
        self.when = '2026-01-03T12:00:00+00:00'
        self.batch = 'b' * 32

    def view(self, **kw):
        return usage.report(self.ctx, self.q, self.pid, **kw)

    @unittest.skipUnless(importlib.util.find_spec('torch') and importlib.util.find_spec('skops'), 'trainer')
    def test_process_cpu_measured_on_actual_child_entry(self):
        from dataforge.training import run
        from tests.test_training import JOB

        self.q.heartbeat('cpu', dict(gpu=None, torch='test'))
        key = self.q.submit(JOB)['id']
        self.assertEqual(self.q.claim('cpu'), key)
        with patch.object(run, 'configured', return_value=self.q):
            run.main(key)
        report = self.view()
        self.assertEqual(report['entries'][0]['status'], 'done')
        self.assertGreater(report['totals']['cpu_seconds'], 0)
        self.assertIsNone(report['totals']['gpu_seconds'])

    def test_benchmark_duplicate_stage_and_interrupted_retry(self):
        stage = dict(stage=1, success=2, failed=0, request_input=20, request_output=10)
        exp = dict(
            id='load',
            created_at=self.when,
            grading_kind='benchmark',
            status='interrupted',
            models=[dict(id='m', price_configured=True, input_price=1, output_price=2)],
            calibration={'1': dict(probes=1, probe_input=10, probe_output=1, loads=1)},
            results=[stage, stage],
        )
        storage.put('experiments', exp)
        total = self.view()['totals']
        self.assertEqual(total['calls'], 3)
        self.assertAlmostEqual(total['cost'], 0.000052)
        exp['calibration']['1']['loads'] = 2
        storage.put('experiments', exp)
        total = self.view()['totals']
        self.assertTrue(total['incomplete'])
        self.assertIsNone(total['cost'])
        self.assertAlmostEqual(total['known_cost'], 0.000012)

    def test_duplicate_trial_budget_reservation_and_price_unknown(self):
        known = dict(
            id='trial',
            task_id='a',
            dataset_id='d',
            model_id='m',
            repeat=1,
            request_intervals=[[0, 1, True], [1, 2, True]],
            usage_known=True,
            tokens=12,
            cost=0.05,
            answer='private-answer',
        )
        exp = dict(
            id='one',
            models=[dict(id='m', price_configured=True)],
            created_at=self.when,
            status='done',
            results=[known],
            batch_id=self.batch,
        )
        storage.put('experiments', exp)
        storage.put(
            'experiments',
            dict(
                exp,
                id='two',
                status='cancelled',
                models=[dict(id='m', price_configured=False)],
                results=[dict(known, id='second', request_intervals=[[0, 1, True]], cost=0)],
            ),
        )
        with storage.connect() as db:
            db.execute('INSERT INTO trials VALUES(?,?,?,?,?,?)', ('one', 'd', 'a', 'm', 1, json.dumps(known)))
            db.execute('INSERT INTO call_budgets VALUES(?,?,?)', (self.batch, 4, 10))
        report = self.view(start='2026-01-03', end='2026-01-03')
        total = report['totals']
        self.assertEqual(total['calls'], 4)
        self.assertEqual(total['unknown_cost_calls'], 2)
        self.assertAlmostEqual(total['known_cost'], 0.05)
        self.assertIsNone(total['cost'])
        self.assertNotIn('private-answer', str(report))
        self.assertFalse(self.view(start='2026-01-04')['entries'])
        with self.assertRaises(ValueError):
            self.view(start='2026-01-04', end='2026-01-03')

    def test_training_attempts_storage_versions_cancel_and_missing_gpu(self):
        version = files.save(self.ctx, self.reviewed())['version_id']
        with storage.connect() as db:
            size = db.execute(
                'SELECT length(original)+length(normalized) FROM project_files WHERE version=?', (version,)
            ).fetchone()[0]
        self.q.heartbeat('worker', dict(test=True))
        with self.q.open(True) as db:
            for key, status in [('first', 'queued'), ('cancel', 'cancelled'), ('interrupt', 'failed')]:
                db.execute(
                    'INSERT INTO jobs(id,created,started,status,config) VALUES(?,?,?,?,?)',
                    (
                        key,
                        1234,
                        1235 if key == 'interrupt' else None,
                        status,
                        json.dumps(dict(batch_id='same', device='cuda')),
                    ),
                )
        self.assertEqual(self.q.claim('worker'), 'first')
        self.q.finish('first', 'ok', b'1234', {}, cpu_seconds=1.25, gpu_seconds=0.25)
        self.q.finish('first', 'ignored', cpu_seconds=77)
        report = self.view()
        self.assertEqual(report['totals']['bytes'], size + 4)
        self.assertEqual(report['totals']['attempts'], 2)
        self.assertEqual(report['totals']['known_cpu'], 1.25)
        self.assertIsNone(report['totals']['gpu_seconds'])
        self.assertEqual(report['totals']['known_gpu'], 0.25)
        self.assertIsNone(report['totals']['cpu_seconds'])
        self.assertNotIn('secretperson', str(report))
        self.assertEqual(self.view(end='1970-01-01')['totals']['bytes'], 4)
        with self.assertRaises(Denied):
            usage.report(self.member, self.q, self.pid)

    def test_team_scope_and_member_does_not_include_private_jobs(self):
        team = projects.write(self.ctx, self.q, 'create', dict(name='Usage team'))['project_id']
        with storage.connect() as db:
            actor = projects._subject(self.member, db)
        with self.q.open(True) as db:
            db.execute(
                "INSERT INTO jobs(id,owner,created,status,artifact) VALUES('private','alice',1,'done',X'0102')"
            )
            db.execute(
                """INSERT INTO project_jobs(id,project,actor,owner,source,dataset,submission,created,config,status,artifact)
                VALUES('team-a',?,?,'alice','src','set','key',1,'{}','done',X'01')""",
                (team, actor),
            )
        result = usage.report(self.ctx, self.q, team, member='alice')
        self.assertEqual(result['totals']['bytes'], 1)
        self.assertNotIn('private', str(result))
        self.assertEqual(usage.report(self.ctx, self.q, team, member='admin')['totals']['bytes'], 0)
        self.assertNotIn('team-a', str(self.view()))
