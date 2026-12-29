"""Daily native deliveries and explicitly confirmed holes in an isolated scheduler."""

import json
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from dataforge import storage
from dataforge.etl import backfill, dolphin, ledger, worker
from tests import test_etl


class Backfill(unittest.TestCase):
    setUpBase = test_etl.ETL.setUp
    setup_dag = test_etl.ETL.setup_dag
    native_flow = test_etl.ETL.native_flow
    call = test_etl.ETL.call
    safe = test_etl.ETL.safe
    file = test_etl.ETL.file
    reload_bridge = test_etl.ETL.reload_bridge

    def setUp(self):
        self.setUpBase()
        self.workflow = self.native_flow()
        self.marker.unlink()
        self.rule = dict(
            project=123,
            code=456,
            version=2,
            zone='Asia/Shanghai',
            due='01:00',
            window=7,
            parallel=2,
            upstream=[],
        )
        self.calendar = self.root / 'calendar.json'
        self.enterContext(patch.dict(os.environ, DATAFORGE_ETL_CALENDARS_FILE=str(self.calendar)))
        self.save()
        self.clock = self.enterContext(
            patch.object(backfill, 'now', return_value=datetime(2026, 2, 3, 17, 30, tzinfo=timezone.utc))
        )
        self.query = dict(
            action='gaps', workflow=self.workflow, version=2, first='2026-02-01', last='2026-02-04'
        )

    def save(self, **changes):
        self.rule.update(changes)
        self.calendar.write_text(json.dumps([self.rule]))

    def approve(self, review):
        return dict(self.query, action='backfill', proof=review['proof'], confirmed=True)

    def states(self):
        return [d['state'] for d in self.call(self.query)['days']]

    def posts(self):
        return sum(m == 'POST' for m, _, _ in self.mock.calls)

    def test_cross_midnight_native_restart_and_only_missing(self):
        self.marker.touch()
        worker.reconcile(self.reload_bridge(), lambda name: name == 'admin')
        self.assertEqual(self.states(), ['missing', 'ready', 'missing', 'missing'])
        plan = self.call(self.query)
        self.assertEqual(plan['selected'], ['2026-02-01', '2026-02-03'])
        request = self.approve(plan)
        with self.assertRaises(ValueError):
            self.call(dict(request, confirmed=False))
        self.assertEqual(self.posts(), 0)
        self.assertEqual(len(self.call(request)['runs']), 2)
        self.bridge = self.reload_bridge()
        with self.assertRaises(ValueError):
            self.call(request)
        self.assertFalse(self.call(self.query)['selected'])
        self.assertEqual(self.posts(), 2)
        with self.assertRaises(ValueError):
            self.call(dict(self.start, workflow=self.workflow, date='2026-02-04'))

    def test_timezone_cutoff_window_and_stale_plan(self):
        plan = self.call(self.query)
        self.save(zone='America/New_York')
        with self.assertRaises(ValueError):
            self.call(self.approve(plan))
        self.assertEqual(self.states()[-1], 'early')
        self.clock.return_value = datetime(2026, 2, 4, 5, 59, tzinfo=timezone.utc)
        self.assertEqual(self.states()[-1], 'early')
        self.clock.return_value = datetime(2026, 2, 4, 6, 0, tzinfo=timezone.utc)
        self.assertEqual(self.states()[-1], 'missing')
        self.save(window=2)
        self.assertEqual(self.states()[:2], ['expired', 'expired'])
        self.assertEqual(self.posts(), 0)

    def test_late_upstream_and_changed_input(self):
        upstream = dict(self.flow, code=789, id='input')
        self.bridge.fixed.append(upstream)
        self.save(upstream=[dict(code=789, version=2)])
        self.assertEqual(self.states(), ['waiting'] * 4)
        day = self.query['first']
        row = dict(
            id='a' * 32,
            workflow='input',
            code=789,
            project=123,
            version=2,
            date=day,
            binding=storage.digest([self.bridge.origin, upstream]),
            batch=storage.digest([self.bridge.origin, 789, 2, day]),
            revision=1,
            attempt=1,
            state='ready',
            sha256='a' * 64,
        )
        ledger.reserve(row)
        plan = self.call(self.query)
        self.assertEqual(plan['selected'], [day])
        row.update(sha256='b' * 64)
        ledger.update(row)
        with self.assertRaises(ValueError):
            self.call(self.approve(plan))
        self.assertEqual(self.posts(), 0)
        self.assertEqual(len(self.call(self.approve(self.call(self.query)))['runs']), 1)

    def test_version_conflict_and_old_snapshot(self):
        self.marker.touch()
        worker.reconcile(self.bridge, lambda actor: True)
        old = self.bridge.status()['runs'][0]
        flow = self.bridge.flows[0]
        ledger.bind(self.bridge.origin, dict(flow, version=3), flow['id'])
        self.save(version=3)
        self.query.update(version=3)
        self.assertEqual(self.states()[1], 'conflict')
        self.assertTrue(self.call(dict(action='read', id=old['id']))['historical'])
        self.assertEqual(ledger.read(old), self.data)

    def test_only_preflight_retries_and_unknown_blocks_replay(self):
        self.mock.drop = True
        self.save(parallel=1)
        plan = self.call(self.query)
        with patch.object(
            self.bridge.client, 'check', side_effect=[dolphin.Unavailable('timeout'), (678, 1)]
        ):
            result = self.call(self.approve(plan))
        self.assertEqual(result['runs'][0]['state'], 'unknown')
        self.assertEqual(self.posts(), 1)
        view = self.call(self.query)
        self.assertFalse(view['selected'])
        self.assertEqual([a['result'] for a in view['checks']], ['unavailable', 'verified'])
        with self.assertRaises(ValueError):
            self.call(self.approve(plan))
        self.assertEqual(self.posts(), 1)

    def test_revocation_and_remote_version_change(self):
        request = self.approve(self.call(self.query))

        def revoked():
            raise PermissionError

        with self.assertRaises(PermissionError):
            self.bridge.dispatch(request, 'admin', revoked)
        self.mock.definition['workflowDefinition']['version'] = 9
        with self.assertRaises(ValueError):
            self.call(request)
        self.assertEqual(self.posts(), 0)
        self.assertEqual(self.call(self.query)['checks'][-1]['result'], 'changed')

    def test_native_marker_arrives_during_confirmation(self):
        request = self.approve(self.call(self.query))
        real = self.bridge.client.check

        def late(flow):
            self.marker.touch()
            return real(flow)

        with patch.object(self.bridge.client, 'check', late), self.assertRaises(ValueError):
            self.call(request)
        self.assertEqual(self.states()[1], 'conflict')
        self.assertEqual(self.posts(), 1)
        self.assertFalse(self.call(self.query)['selected'])

    def test_revoke_before_reserved_submission(self):
        request = self.approve(self.call(self.query))
        count = len(self.mock.calls)

        def revoke():
            if len(self.mock.calls) > count:
                raise PermissionError

        with self.assertRaises(PermissionError):
            self.bridge.dispatch(request, 'admin', revoke)
        self.assertEqual(self.posts(), 0)

    def test_duplicate_and_cycles_fail_closed(self):
        self.calendar.write_text(json.dumps([self.rule, self.rule]))
        with self.assertRaises(ValueError):
            self.call(self.query)
        self.save(upstream=[dict(code=456, version=2)])
        with self.assertRaises(ValueError):
            self.call(self.query)
        self.assertEqual(self.posts(), 0)
