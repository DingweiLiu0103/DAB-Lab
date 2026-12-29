"""ETL contract using a real HTTP boundary, a temporary workspace and synthetic CSV."""

import concurrent.futures
import hashlib
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from dataforge import storage
from dataforge.scenarios import workshop
from dataforge.training.queue import Queue


class Scheduler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.do_GET()

    def do_GET(self):
        mock = self.server
        url = urlsplit(self.path)
        form = parse_qs(
            self.rfile.read(int(self.headers.get('Content-Length', 0))).decode(), keep_blank_values=True
        )
        params = {k: v[0] for k, v in form.items()}
        mock.calls.append((self.command, url.path, params))
        if mock.redirect:
            self.send_response(302)
            self.send_header('Location', '/not-allowed')
            self.end_headers()
            return
        base = f'/dolphinscheduler/projects/{getattr(mock, "project", 123)}/'
        route = url.path.removeprefix(base)
        failure = dict(code=42, msg='jdbc:private never-display-token')
        if self.headers.get('token') != getattr(mock, 'token', 'never-display-token'):
            result = failure
        elif url.path == '/dolphinscheduler/users/get-user-info':
            identity = dict(userName='service_a', tenantCode='isolated', state=1, userType='GENERAL_USER')
            result = dict(code=0, data=dict(identity, **getattr(mock, 'identity', {})))
        elif not url.path.startswith(base):
            result = failure
        elif route == 'workflow-definition/simple-list':
            result = dict(code=0, data=[mock.definition['workflowDefinition']])
        elif route == 'workflow-definition/456':
            result = dict(code=0, data=mock.definition)
        elif route == 'executors/start-workflow-instance':
            args = json.loads(params['startParams'])
            mock.params = args
            mock.instance['globalParams'] = json.dumps([dict(prop=k, value=v) for k, v in args.items()])
            if mock.drop:
                self.close_connection = True
                return
            result = dict(code=0, data=[91])
        elif route == 'workflow-instances':
            result = dict(code=0, data=dict(totalList=[dict(id=99), dict(id=91)], total=2))
        elif route == 'workflow-instances/99':
            result = dict(code=0, data=dict(mock.instance, id=99, globalParams='[]'))
        elif route == 'workflow-instances/91':
            result = dict(code=0, data=mock.instance)
        elif route == 'workflow-instances/91/tasks':
            result = dict(code=0, data=dict(taskList=mock.tasks))
        elif route == 'executors/execute':
            result = dict(code=0)
        else:
            result = failure
        raw = json.dumps(failure if mock.error else result).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class ETL(unittest.TestCase):
    def setUp(self):
        from dataforge.etl import Integration

        self.Integration = Integration
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        data = patch.object(storage, 'DATA', self.root / 'workspace')
        data.start()
        self.addCleanup(data.stop)
        storage.init()
        self.training = Queue(self.root / 'training')
        self.landing = self.root / 'landing'
        self.landing.mkdir()
        self.mock = mock = ThreadingHTTPServer(('127.0.0.1', 0), Scheduler)
        self.addCleanup(mock.server_close)
        mock.calls = []
        mock.redirect = mock.error = mock.drop = False
        mock.definition = dict(
            workflowDefinition=dict(
                code=456,
                projectCode=123,
                releaseState='ONLINE',
                version=2,
                globalParams=json.dumps(
                    [dict(prop=k, direct='IN', type='VARCHAR') for k in ('dab_date', 'dab_run_id')]
                ),
            ),
            taskDefinitionList=[dict(code=678, version=1, taskType='SEATUNNEL', taskParams='jdbc:private')],
        )
        mock.instance = dict(
            id=91,
            workflowDefinitionCode=456,
            workflowDefinitionVersion=2,
            projectCode=123,
            state='RUNNING_EXECUTION',
            host='private',
            commandParam='{}',
        )
        mock.tasks = [
            dict(
                id=7,
                taskCode=678,
                taskDefinitionVersion=1,
                workflowInstanceId=91,
                taskType='SEATUNNEL',
                state='SUCCESS',
                logPath='/private',
            )
        ]
        threading.Thread(target=mock.serve_forever, args=(0.03,), daemon=True).start()
        self.addCleanup(mock.shutdown)
        self.flow = dict(
            id='orders',
            name='订单',
            code=456,
            version=2,
            columns=['order_id', 'region', 'label'],
            header=False,
            key='order_id',
            min_rows=2,
            max_rows=10,
        )
        self.config = dict(
            url=f'http://127.0.0.1:{mock.server_port}/dolphinscheduler',
            project=123,
            token='never-display-token',
            workflows=[self.flow],
        )
        self.path = self.root / 'config.json'
        self.bridge = self.reload_bridge()
        self.start = dict(action='start', workflow='orders', version=2, date='2026-01-03')
        self.csv = '001,东区,0\n002,北区,1\n'.encode()
        self.data = b'order_id,region,label\n' + self.csv

    def reload_bridge(self):
        self.path.write_text(json.dumps(self.config), encoding='utf8')
        return self.Integration(self.path, self.landing, self.training)

    def call(self, body):
        result = self.bridge.dispatch(body, 'admin')
        self.safe(result)
        return result

    def safe(self, result):
        rendered = json.dumps(result, ensure_ascii=False)
        for secret in ['private', 'never-display-token', self.config['url'], str(self.root)]:
            self.assertNotIn(secret, rendered)

    def file(self, run, content=None):
        directory = self.landing / run['id']
        directory.mkdir(exist_ok=True)
        path = directory / 'result.csv'
        path.write_bytes(self.csv if content is None else content)
        return path

    def successful(self):
        run = self.call(self.start)
        self.file(run)
        self.mock.instance['state'] = 'SUCCESS'
        return self.call(dict(action='refresh', id=run['id']))

    def test_binding_pages(self):
        from dataforge.etl import ledger

        run = self.successful()
        original = ledger.load(run['id'])
        for i in range(21):
            other = dict(original, id=f'{i:032x}', batch=f'other-{i}', binding='previous')
            self.assertTrue(ledger.reserve(other))
        history = self.bridge.status()
        self.assertTrue(history['more'])
        self.assertTrue(all(r['historical'] for r in history['runs']))
        previous = history['runs'][0]
        self.assertEqual(self.call(dict(action='read', id=previous['id'])), previous)
        self.assertNotIn(run['id'], [r['id'] for r in history['runs']])
        self.assertEqual(self.bridge.status(20)['runs'][-1], run)
        page = self.bridge.status(0, workflow='orders', version=2)
        self.assertEqual(page['runs'], [run])
        self.assertFalse(page['more'])
        self.assertNotIn('binding', page['runs'][0])
        self.assertEqual(page['workflows'][0]['code'], '456')
        self.assertEqual(page['workflows'], history['workflows'])
        self.assertEqual(
            page['workflows'][0]['latest'], {k: run[k] for k in ('id', 'date', 'state', 'instance')}
        )
        self.safe(page)
        with self.assertRaises(ValueError):
            self.bridge.status(0, workflow='orders', version=1)

        for i in range(20):
            newer = dict(original, id=f'{i + 21:032x}', batch=f'new-{i}')
            self.assertTrue(ledger.reserve(newer))
        self.assertTrue(self.bridge.status(workflow='orders', version=2)['more'])
        second = self.bridge.status(20, workflow='orders', version=2)
        self.assertEqual(second['runs'], [run])
        self.assertFalse(second['more'])
        self.assertEqual(second['workflows'][0]['latest']['id'], newer['id'])

        self.flow['max_rows'] += 1
        changed = self.reload_bridge().status(workflow='orders', version=2)
        self.assertEqual(changed['runs'], [])
        self.assertIsNone(changed['workflows'][0]['latest'])

    def test_batch_search_before_paging(self):
        from dataforge.etl import ledger

        run = self.successful()
        original = ledger.load(run['id'])
        failure = dict(original, id='f' * 32, batch='attention-day', date='2026-03-01', state='failed')
        self.assertTrue(ledger.reserve(failure))
        for i in range(21):
            self.assertTrue(ledger.reserve(dict(original, id=f'{100 + i:032x}', batch=f'noise-{i}')))
        page = self.bridge.status(workflow='orders', version=2, day='2026-03-01', group='attention')
        self.assertEqual([r['id'] for r in page['runs']], [failure['id']])
        self.assertFalse(page['more'])
        self.assertEqual(self.bridge.status(day='2026-03-01', group='ready')['runs'], [])
        self.assertEqual(page['workflows'], self.bridge.status()['workflows'])
        opts = dict(workflow='orders', version=2, day=original['date'], group='ready')
        first, second = self.bridge.status(**opts), self.bridge.status(20, **opts)
        self.assertTrue(first['more'])
        self.assertFalse(second['more'])
        self.assertEqual((len(first['runs']), len(second['runs'])), (20, 2))
        self.assertEqual(
            [r['id'] for r in first['runs'] + second['runs']],
            [f'{i:032x}' for i in range(120, 99, -1)] + [run['id']],
        )

    def test_batch_search_groups_and_previous_bindings(self):
        from dataforge.etl import ledger

        original = ledger.load(self.successful()['id'])
        groups = {
            'active': {'pending', 'running', 'stopping'},
            'attention': {'unknown', 'paused', 'invalid', 'failed', 'conflict'},
            'ready': {'ready'},
            'closed': {'cancelled', 'discarded'},
        }
        for i, state in enumerate(sorted(set.union(*groups.values()))):
            row = dict(original, id=f'{i:032x}', batch=state, date='2024-02-29', state=state)
            self.assertTrue(ledger.reserve(row))
        for group, expected in groups.items():
            page = self.bridge.status(day='2024-02-29', group=group)
            self.assertCountEqual([r['state'] for r in page['runs']], expected)
        self.assertEqual(len(self.bridge.status(day='2024-02-29')['runs']), 11)
        self.assertEqual(len(self.bridge.status(group='ready')['runs']), 2)

        for key in ('max_rows', 'version'):
            self.flow[key] += 1
            bridge = self.reload_bridge()
            page = bridge.status(
                workflow='orders', version=self.flow['version'], day='2024-02-29', group='ready'
            )
            self.assertEqual(page['runs'], [])
            (previous,) = bridge.status(day='2024-02-29', group='ready')['runs']
            self.assertTrue(previous['historical'])
            self.flow[key] -= 1

    def test_end_to_end_and_immutable_fanout(self):
        self.safe(self.bridge.status())
        self.assertEqual(self.bridge.status()['runs'], [])
        self.assertTrue(self.call(dict(action='check', workflow='orders', version=2))['ok'])
        run = self.call(self.start)
        self.assertRegex(run['id'], r'^[0-9a-f]{32}$')
        self.assertEqual(run['instance'], 91)
        self.assertEqual(self.mock.params, dict(dab_date=self.start['date'], dab_run_id=run['id']))
        self.assertEqual(self.mock.calls[-1][2]['workflowDefinitionCode'], '456')
        self.assertEqual(self.call(dict(action='refresh', id=run['id']))['state'], 'running')
        path = self.file(run)
        self.mock.instance['state'] = 'SUCCESS'
        run = self.call(dict(action='refresh', id=run['id']))
        self.assertEqual((run['state'], run['rows'], run['columns']), ('ready', 2, self.flow['columns']))
        self.assertEqual((run['project'], run['task_instance']), (123, 7))
        self.assertEqual(run['sha256'], hashlib.sha256(self.data).hexdigest())
        path.write_text('replaced')
        self.bridge = self.reload_bridge()
        self.assertEqual(self.call(self.start)['id'], run['id'])
        self.assertEqual(self.call(dict(action='preview', id=run['id']))['sample'][0], ['001', '东区', '0'])
        for action, key in [('training', 'dataset_id'), ('scenario', 'scenario_id')]:
            save = dict(action=action, id=run['id'], sha256=run['sha256'])
            with self.assertRaises(ValueError):
                self.call(dict(save, sha256='0' * 64))
            item = self.call(save)
            self.assertTrue(item[key])
            self.assertEqual(self.call(save)[key], item[key])
        self.assertFalse(self.training.state('member')['datasets'])
        self.assertEqual(len(self.training.state()['datasets']), 1)
        draft = workshop.get(item['scenario_id'])
        self.assertFalse(draft['share_examples'])
        self.assertEqual(draft['tasks'], [])
        self.assertEqual(len(self.bridge.status()['runs']), 1)
        self.assertEqual(sum(p.endswith('start-workflow-instance') for _, p, _ in self.mock.calls), 1)

    def test_disabled_and_untrusted_fields_do_not_contact_scheduler(self):
        disabled = self.Integration(None, None, None)
        self.assertFalse(disabled.status()['enabled'])
        with self.assertRaises(ValueError):
            disabled.dispatch(self.start, 'admin')
        for extra in [
            dict(url='http://example.com'),
            dict(script='foo'),
            dict(version=1),
            dict(workflow='../orders'),
            dict(date='2026-02-30'),
            dict(date='20260102'),
            dict(date='2026-01-02;pwd'),
            dict(token='x'),
        ]:
            with self.assertRaises(ValueError):
                self.call(dict(self.start, **extra))
        for bad in [
            'http://user:pw@host',
            'file:///tmp',
            'https://x/?password=x',
            'https://x/#token',
            'http://x\\test',
        ]:
            self.config['url'] = bad
            invalid = self.reload_bridge()
            self.assertFalse(invalid.status()['enabled'])
            self.safe(invalid.status())
        self.assertFalse(self.mock.calls)

    def test_version_offline_or_other_task_refused(self):
        definition = self.mock.definition['workflowDefinition']
        for field, bad in [
            ('version', 3),
            ('code', 457),
            ('projectCode', 124),
            ('releaseState', 'OFFLINE'),
            ('globalParams', '[]'),
        ]:
            previous = definition[field]
            definition[field] = bad
            with self.assertRaises(ValueError):
                self.call(self.start)
            definition[field] = previous
        self.mock.definition['taskDefinitionList'].append(dict(taskType='SHELL', code=800))
        with self.assertRaises(ValueError):
            self.call(self.start)
        self.assertTrue(all(method == 'GET' for method, _, _ in self.mock.calls))
        self.assertEqual(self.bridge.status()['runs'], [])

    def test_unknown_submission_recovers_exact_instance_after_restart(self):
        self.mock.drop = True
        run = self.call(self.start)
        self.assertEqual(run['state'], 'unknown')
        self.bridge = self.reload_bridge()
        self.assertEqual(self.call(self.start)['id'], run['id'])
        self.mock.drop = False
        updated = self.call(dict(action='refresh', id=run['id']))
        self.assertEqual((updated['instance'], updated['state']), (91, 'running'))
        self.assertEqual(sum(m == 'POST' for m, _, _ in self.mock.calls), 1)

    def test_concurrent_start_has_one_remote_side_effect(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            ids = list(pool.map(lambda _: self.call(self.start)['id'], range(4)))
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(sum(m == 'POST' for m, _, _ in self.mock.calls), 1)

    def test_stop_is_confirmed_remotely_and_cannot_publish(self):
        run = self.call(self.start)
        cancel = dict(action='cancel', id=run['id'])
        self.assertEqual(self.call(cancel)['state'], 'stopping')
        self.assertEqual(self.mock.calls[-1][2], dict(executeType='STOP', workflowInstanceId='91'))
        self.call(cancel)
        self.assertEqual(sum(path.endswith('/execute') for _, path, _ in self.mock.calls), 1)
        self.file(run)
        self.mock.instance['state'] = 'STOP'
        self.assertEqual(self.call(dict(action='refresh', id=run['id']))['state'], 'cancelled')
        with self.assertRaises(ValueError):
            self.call(dict(action='preview', id=run['id']))

    def test_remote_mismatch_or_forged_instance_cannot_be_stopped(self):
        run = self.call(self.start)
        real = self.mock.instance.copy()
        for k, bad in [
            ('workflowDefinitionCode', 1),
            ('workflowDefinitionVersion', 3),
            ('projectCode', 777),
            ('id', 92),
            ('globalParams', '[]'),
            ('dryRun', 1),
        ]:
            self.mock.instance[k] = bad
            with self.assertRaises(ValueError):
                self.call(dict(action='cancel', id=run['id']))
            self.mock.instance = real.copy()
        with self.assertRaises(ValueError):
            self.call(dict(action='cancel', id=run['id'], instance=123))
        self.assertFalse(any(path.endswith('/execute') for _, path, _ in self.mock.calls))

    def test_bad_file_or_failed_task_cannot_be_published(self):
        for day, content in enumerate(
            [
                b'1,a,1\n',
                b'1,a,1\n1,b,2\n',
                b'1,a,1\n2,3\n',
                b'1,\xff,1\n2,b,0\n',
                b'1,hi,1\n2,there,0\n',
                b'1,a,1\n2,b,0\n',
            ],
            1,
        ):
            run = self.call(dict(self.start, date=f'2026-02-{day:02}'))
            path = self.file(run, content)
            if day == 5:
                (path.parent / 'other.csv').write_bytes(content)
            if day == 6:
                self.mock.tasks[0]['state'] = 'FAILURE'
            self.mock.instance['state'] = 'SUCCESS'
            item = self.call(dict(action='refresh', id=run['id']))
            self.assertEqual(item['state'], 'invalid')
            with self.assertRaises(ValueError):
                self.call(dict(action='preview', id=run['id']))

    def test_late_success_after_stop_does_not_import(self):
        run = self.call(self.start)
        self.call(dict(action='cancel', id=run['id']))
        self.file(run)
        self.mock.instance['state'] = 'SUCCESS'
        updated = self.call(dict(action='refresh', id=run['id']))
        self.assertEqual(updated['state'], 'discarded')
        self.assertEqual(updated['remote_state'], 'SUCCESS')
        self.assertFalse(updated.get('sha256'))

    def test_external_redirect_and_errors_are_not_forwarded(self):
        for name in ('redirect', 'error'):
            setattr(self.mock, name, True)
            with self.assertRaises(ValueError) as exc:
                self.call(self.start)
            self.safe(str(exc.exception))
            setattr(self.mock, name, False)
        self.assertEqual(len(self.mock.calls), 2)

    def test_contract_cannot_be_changed_in_flight(self):
        run = self.call(self.start)
        self.file(run)
        self.mock.instance['state'] = 'SUCCESS'
        self.flow['columns'][1] = 'altered'
        self.bridge = self.reload_bridge()
        with self.assertRaises(ValueError):
            self.call(dict(action='refresh', id=run['id']))
        self.assertNotEqual(self.bridge.status()['runs'][0]['state'], 'ready')

    def test_header_and_source_integrity_without_trainer(self):
        self.flow['header'] = True
        self.path.write_text(json.dumps(self.config), encoding='utf8')
        self.bridge = self.Integration(self.path, self.landing, None)
        run = self.call(self.start)
        self.mock.instance['state'] = 'SUCCESS'
        self.file(run, b'order_id,wrong,label\n' + self.csv)
        self.assertEqual(self.call(dict(action='refresh', id=run['id']))['state'], 'invalid')
        run = self.call(dict(self.start, date='2026-02-02'))
        self.file(run, self.data)
        ready = self.call(dict(action='refresh', id=run['id']))
        self.assertEqual(ready['state'], 'ready')
        with self.assertRaises(ValueError):
            self.call(dict(action='training', id=run['id'], sha256=ready['sha256']))
        result = self.call(dict(action='scenario', id=run['id'], sha256=ready['sha256']))
        self.assertTrue(result['scenario_id'])

    def test_link_to_external_data_fails_closed(self):
        run = self.call(self.start)
        directory = self.landing / run['id']
        directory.mkdir()
        original = self.root / 'outside.csv'
        original.write_bytes(self.csv)
        os.link(original, directory / 'result.csv')
        self.mock.instance['state'] = 'SUCCESS'
        self.assertEqual(self.call(dict(action='refresh', id=run['id']))['state'], 'invalid')

    def test_rejected_recheck_cannot_start_or_stop(self):
        def revoked():
            raise PermissionError

        with self.assertRaises(PermissionError):
            self.bridge.dispatch(self.start, 'admin', revoked)
        self.assertEqual(self.bridge.status()['runs'], [])
        self.assertEqual([m for m, _, _ in self.mock.calls], ['GET'])
        run = self.call(self.start)
        with self.assertRaises(PermissionError):
            self.bridge.dispatch(dict(action='cancel', id=run['id']), 'admin', revoked)
        self.assertEqual(sum(method == 'POST' for method, _, _ in self.mock.calls), 1)
        self.assertFalse(self.bridge.status()['runs'][0].get('stop_requested'))

    def test_retry_is_explicit_and_bound_to_one_attempt(self):
        run = self.call(self.start)
        retry = dict(action='retry', id=run['id'])
        with self.assertRaises(ValueError):
            self.call(retry)
        self.mock.instance['state'] = 'FAILURE'
        self.call(dict(action='refresh', id=run['id']))
        self.assertEqual(self.call(self.start)['state'], 'failed')
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            retries = list(pool.map(lambda _: self.call(retry), range(4)))
        self.assertEqual(len({r['id'] for r in retries}), 1)
        self.assertNotEqual(retries[0]['id'], run['id'])
        self.assertEqual(sum(m == 'POST' for m, _, _ in self.mock.calls), 2)
        self.assertEqual([r['attempt'] for r in self.bridge.status()['runs']], [2, 1])

    def test_task_receipt_must_match_and_use_a_real_node_instance(self):
        original = self.mock.tasks[0]
        for day, change in enumerate(
            [
                dict(id=0),
                dict(taskCode=100),
                dict(taskDefinitionVersion=2),
                dict(taskType='SHELL'),
                dict(workflowInstanceId=101),
                dict(projectCode=124),
                dict(dryRun=1),
            ],
            1,
        ):
            self.start['date'] = f'2026-03-{day:02}'
            self.mock.tasks = [dict(original, **change)]
            run = self.successful()
            self.assertEqual(run['state'], 'invalid')
            self.assertNotIn('sha256', run)

    def test_lost_response_can_only_attach_an_exact_match(self):
        self.mock.drop = True
        run = self.call(self.start)
        query = dict(action='refresh', id=run['id'])
        for bad in (99, True, 0, '91', '../91'):
            with self.assertRaises(ValueError):
                self.call(dict(query, instance=bad))
        found = self.call(dict(query, instance=91))
        self.assertEqual(found['instance'], 91)
        self.assertEqual(found['state'], 'running')
        with self.assertRaises(ValueError):
            self.call(dict(query, instance=91))
        self.assertEqual(sum(m == 'POST' for m, _, _ in self.mock.calls), 1)

    def test_disabled_without_an_explicit_landing_directory(self):
        for root in ('', None, self.root / 'missing'):
            bridge = self.Integration(self.path, root, self.training)
            self.assertFalse(bridge.status()['enabled'])
        self.config['url'] = 'http://scheduler.internal:12345/dolphinscheduler'
        self.assertFalse(self.reload_bridge().status()['enabled'])
        self.config['allow_http'] = True
        self.assertTrue(self.reload_bridge().status()['enabled'])
        self.assertEqual(self.mock.calls, [])

    def test_tampered_snapshot_is_not_reused(self):
        run = self.successful()
        with storage.connect() as db:
            db.execute('UPDATE etl_snapshots SET data=?', (self.csv,))
        for action in ('scenario', 'training'):
            with self.assertRaisesRegex(ValueError, '校验失败'):
                self.call(dict(action=action, id=run['id'], sha256=run['sha256']))
        self.assertFalse(self.training.state()['datasets'])
        self.assertFalse(workshop.summaries())

    def test_recreate_deleted_dataset_only_on_explicit_request(self):
        run = self.successful()
        save = dict(action='training', id=run['id'], sha256=run['sha256'])
        original = self.call(save)['dataset_id']
        self.training.change(original, 'remove-dataset')
        self.bridge.status()
        self.assertFalse(self.training.state()['datasets'])
        new_id = self.call(save)['dataset_id']
        self.assertNotEqual(new_id, original)
        self.assertEqual(self.training.state()['datasets'][0]['id'], new_id)
        self.assertEqual(self.call(save)['dataset_id'], new_id)

    def test_same_content_reuses_snapshot_and_admin_dataset_only(self):
        import base64

        encoded = base64.b64encode(self.data).decode('ascii')
        member = self.training.save_dataset(dict(name='member', kind='csv', data=encoded), owner='member')
        datasets = []
        for day in ('2026-01-12', '2026-01-13'):
            self.start['date'] = day
            run = self.successful()
            datasets.append(
                self.call(dict(action='training', id=run['id'], sha256=run['sha256']))['dataset_id']
            )
        self.assertEqual(datasets[0], datasets[1])
        self.assertNotEqual(datasets[0], member['id'])
        self.assertEqual(len(self.bridge.status()['runs']), 2)
        with storage.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM etl_snapshots').fetchone()[0], 1)

    def test_changed_binding_or_missing_instance_does_not_replay(self):
        self.mock.drop = True
        run = self.call(self.start)
        self.mock.instance['globalParams'] = '[]'
        with self.assertRaises(ValueError):
            self.call(dict(action='refresh', id=run['id']))
        self.assertEqual(self.call(self.start)['state'], 'unknown')
        self.assertEqual(sum(m == 'POST' for m, _, _ in self.mock.calls), 1)

    def setup_dag(self):
        self.config.update(allow_bindings=True, workflows=[])
        self.bridge = self.reload_bridge()
        self.mock.definition['workflowDefinition']['name'] = 'DAG'
        self.mock.definition['taskDefinitionList'] = [
            dict(
                code=k,
                name=str(k),
                projectCode=123,
                version=1,
                flag='YES',
                failRetryTimes=0,
                taskType='SEATUNNEL',
                taskParams='private',
            )
            for k in (677, 678)
        ]
        self.mock.definition['workflowTaskRelationList'] = [
            dict(
                projectCode=123,
                workflowDefinitionCode=456,
                workflowDefinitionVersion=2,
                conditionType='NONE',
                preTaskCode=677,
                postTaskCode=678,
                preTaskVersion=1,
                postTaskVersion=1,
            )
        ]
        self.mock.tasks.append(dict(self.mock.tasks[0], id=6, taskCode=677))
        desc = self.call(dict(action='definition', code='456'))
        self.bind = dict(
            action='bind',
            code='456',
            version=2,
            output='678',
            previous='',
            fingerprint=desc['fingerprint'],
            rules={k: self.flow[k] for k in ('key', 'columns', 'header', 'min_rows', 'max_rows')},
        )

    def test_binding_lifecycle(self):
        with self.assertRaises(ValueError):
            self.call(dict(action='catalog'))
        self.setup_dag()
        self.assertEqual(self.call(dict(action='catalog'))['items'], [dict(code='456', name='DAG')])
        for bad in (
            dict(path='/bad'),
            dict(output='677'),
            dict(version=3),
            dict(rules=dict(self.bind['rules'], key='x')),
        ):
            with self.assertRaises(ValueError):
                self.call(dict(self.bind, **bad))
        workflow = self.call(self.bind)['workflow']
        self.bridge = self.reload_bridge()
        self.assertEqual(self.bridge.status()['workflows'][0]['id'], workflow)
        self.safe(self.bridge.status())
        with self.assertRaises(ValueError):
            self.call(self.bind)
        self.call(dict(action='unbind', workflow=workflow))
        with self.assertRaises(ValueError):
            self.call(dict(self.start, workflow=workflow))
        self.assertFalse(any(m == 'POST' for m, _, _ in self.mock.calls))

    def test_changed_dag_cannot_start(self):
        self.setup_dag()
        workflow = self.call(self.bind)['workflow']
        for change in (
            dict(name='677'),
            dict(flag='NO'),
            dict(version=3),
            dict(projectCode=124),
            dict(failRetryTimes=1),
        ):
            with patch.dict(self.mock.definition['taskDefinitionList'][1], change):
                with self.assertRaises(ValueError):
                    self.call(dict(self.start, workflow=workflow))
        self.mock.definition['taskDefinitionList'].pop()
        with self.assertRaises(ValueError):
            self.call(dict(self.start, workflow=workflow))
        self.assertFalse(any(m == 'POST' for m, _, _ in self.mock.calls))

    def test_multi_node_handoff_and_previous_binding(self):
        self.setup_dag()
        workflow = self.call(self.bind)['workflow']
        run = self.call(dict(self.start, workflow=workflow))
        self.call(dict(action='unbind', workflow=workflow))
        self.bridge = self.reload_bridge()
        with self.assertRaises(ValueError):
            self.bridge.status(workflow=workflow, version=2)
        self.assertEqual(self.bridge.status()['runs'], [dict(run, historical=True)])
        self.mock.instance['state'] = 'SUCCESS'
        self.file(run)
        refresh = dict(action='refresh', id=run['id'])
        result = self.call(refresh)
        self.assertEqual(result['state'], 'ready')
        self.assertEqual(result['task_instance'], 7)
        self.assertEqual([r['instance'] for r in result['receipts']], [6, 7])
        self.assertEqual(result, self.call(refresh))
        self.assertNotIn('contract', result)

    def test_multi_node_requires_every_receipt_and_exact_output(self):
        self.setup_dag()
        workflow = self.call(self.bind)['workflow']
        run = self.call(dict(self.start, workflow=workflow))
        self.mock.instance['state'] = 'SUCCESS'
        refresh = dict(action='refresh', id=run['id'])
        self.file(run)
        for node in self.mock.tasks:
            for change in (
                dict(state='SKIPPED'),
                dict(state='FAILURE'),
                dict(taskDefinitionVersion=2),
                dict(retryTimes=1),
                dict(workflowInstanceId=90),
            ):
                with patch.dict(node, change):
                    self.assertEqual(self.call(refresh)['state'], 'invalid')
        output = self.mock.tasks.pop(0)
        self.assertEqual(self.call(refresh)['state'], 'invalid')
        self.mock.tasks.append(output)
        self.file(run, b'001,a,0')
        self.assertEqual(self.call(refresh)['state'], 'invalid')
        with storage.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM etl_snapshots').fetchone()[0], 0)

    def test_unknown_recovers_beyond_first_page_and_refuses_ambiguity(self):
        from dataforge.etl import worker

        self.mock.drop = True
        run = self.call(self.start)
        self.mock.drop = False
        self.mock.instance['state'] = 'SUCCESS'
        self.file(run)

        def candidates(route, timeout):
            if '?' in route:
                ids = range(1, 11) if 'pageNo=1&' in route else [91]
                return dict(total=11, totalList=[dict(id=i) for i in ids])
            i = int(route.split('/')[-1])
            return dict(
                self.mock.instance,
                id=i,
                globalParams=self.mock.instance['globalParams'] if i == 91 or ambiguous and i == 1 else '[]',
            )

        with patch.object(self.bridge.client, '_request', side_effect=candidates):
            ambiguous = True
            with self.assertRaises(ValueError):
                self.call(dict(action='refresh', id=run['id']))
            ambiguous = False
            self.assertEqual(self.bridge.client.inspect(run), (91, 'SUCCESS'))
        with storage.connect() as db:
            db.execute("UPDATE etl_runs SET record=json_set(record,'$.created_at','2026-01-01')")
        worker.reconcile(self.reload_bridge(), lambda actor: actor == 'admin')
        self.assertEqual(self.call(dict(action='read', id=run['id']))['state'], 'ready')
        self.assertEqual(sum(m == 'POST' for m, _, _ in self.mock.calls), 1)

    def test_background_recovery_and_two_workers(self):
        from dataforge.etl import worker

        run = self.call(self.start)
        bridge = self.reload_bridge()
        self.mock.error = True
        worker.reconcile(bridge, lambda actor: True)
        read = dict(action='read', id=run['id'])
        self.assertIn('check_error', self.call(read))
        self.mock.error = False
        self.mock.instance['state'] = 'SUCCESS'
        worker.reconcile(bridge, lambda actor: True)
        self.assertEqual(self.call(read)['state'], 'invalid')
        self.file(run)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda b: worker.reconcile(b, lambda actor: True), [self.bridge, bridge]))
        self.assertEqual(self.call(read)['state'], 'ready')
        self.assertEqual(sum(m == 'POST' for m, _, _ in self.mock.calls), 1)
        with storage.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM etl_snapshots').fetchone()[0], 1)

    def test_reconciliation_pauses_after_revocation_or_missing_files(self):
        from dataforge.etl import worker

        run = self.call(self.start)
        worker.reconcile(self.bridge, lambda actor: False)
        self.assertTrue(self.call(dict(action='read', id=run['id']))['suspended'])
        self.mock.instance['state'] = 'SUCCESS'
        self.call(dict(action='refresh', id=run['id']))
        for _ in range(5):
            worker.reconcile(self.bridge, lambda actor: True)
        self.assertEqual(self.call(dict(action='read', id=run['id']))['checks'], 4)
        self.file(run)
        self.assertEqual(self.call(dict(action='refresh', id=run['id']))['state'], 'ready')

    def native_flow(self):
        self.setup_dag()
        definition = self.mock.definition['workflowDefinition']
        definition['globalParams'] = json.dumps(
            [dict(prop='dab_run_id', value='native'), dict(prop='dab_date', value='$[yyyy-MM-dd]')]
        )
        for task in self.mock.tasks:
            task['projectCode'] = 123
        self.mock.instance.update(
            runTimes=1,
            startTime='2026-02-03 00:01:00',
            scheduleTime='2026-02-02 23:59:58',
            globalParams=definition['globalParams'],
            state='SUCCESS',
        )
        desc = self.call(dict(action='definition', code='456'))
        original = self.bridge.client._request
        with patch.object(
            self.bridge.client,
            '_request',
            side_effect=lambda route: dict(totalList=[]) if '?' in route else original(route),
        ):
            workflow = self.call(dict(self.bind, native=True, fingerprint=desc['fingerprint']))['workflow']
        ident = hashlib.sha256(b'123.456.91').hexdigest()[:32]
        self.file(dict(id=ident))
        self.marker = self.landing / f'dab.123.456.91.6.2026-02-02.{ident}'
        self.marker.touch()
        return workflow

    def test_native_schedule_replay_and_disabled_binding(self):
        from dataforge.etl import worker

        workflow = self.native_flow()

        def tick():
            worker.reconcile(self.reload_bridge(), lambda actor: actor == 'admin')
            return self.bridge.status()['runs']

        (run,) = tick()
        self.assertEqual((run['date'], run['state'], run['trigger']), ('2026-02-02', 'ready', 'schedule'))
        page = self.bridge.status(workflow=workflow, version=2)
        self.assertEqual(page['runs'], [run])
        flow = page['workflows'][0]
        self.assertEqual(flow['latest']['id'], run['id'])
        self.assertNotIn('after', flow)
        self.assertNotIn('approved_by', flow)
        self.assertEqual(tick(), [run])
        self.call(dict(action='unbind', workflow=workflow))
        self.assertEqual(tick(), [dict(run, historical=True)])
        self.assertFalse(any(m == 'POST' for m, _, _ in self.mock.calls))

    def test_native_requires_approved_instance_and_exact_reservation(self):
        from dataforge.etl import worker

        self.native_flow()

        def check():
            worker.reconcile(self.bridge, lambda actor: True)
            self.assertFalse(self.bridge.status()['runs'])

        for change in (
            dict(projectCode=1),
            dict(workflowDefinitionVersion=1),
            dict(runTimes=2),
            dict(scheduleTime='2026-02-01 08:00:00'),
            dict(globalParams='[]'),
        ):
            with patch.dict(self.mock.instance, change):
                check()
        with patch.dict(self.mock.tasks[1], id=5):
            check()
        self.marker.unlink()
        for name in (
            'wrong',
            'dab.123.456.91.6.2026-02-02.' + '0' * 32,
            self.marker.name.replace('456', '455'),
        ):
            (self.landing / name).touch()
        check()

    def test_native_collision_keeps_the_original_and_does_not_publish_twice(self):
        from dataforge.etl import ledger, worker

        workflow = self.native_flow()
        original = self.call(dict(self.start, workflow=workflow, date='2026-02-02'))
        self.file(original)
        self.mock.instance['state'] = 'SUCCESS'
        self.call(dict(action='refresh', id=original['id']))
        self.mock.instance.update(globalParams=self.mock.definition['workflowDefinition']['globalParams'])
        worker.reconcile(self.bridge, lambda actor: True)
        worker.reconcile(self.bridge, lambda actor: True)
        conflict, ready = self.bridge.status()['runs']
        self.assertEqual((conflict['state'], conflict['conflict']), ('conflict', ready['id']))
        self.assertFalse(conflict.get('sha256'))
        self.assertEqual(ledger.latest(ledger.load(ready['id'])['batch'])['id'], original['id'])
        self.assertEqual(ready['state'], 'ready')

    def test_wait_for_master_to_populate_parameters_after_submission(self):
        from dataforge.etl import worker

        run = self.call(self.start)
        with patch.dict(self.mock.instance, state='SUBMITTED_SUCCESS', globalParams='[]'):
            worker.reconcile(self.bridge, lambda actor: True)
            current = self.call(dict(action='read', id=run['id']))
            self.assertFalse(current['suspended'])
            self.assertEqual(current['state'], 'pending')
            with self.assertRaises(ValueError):
                self.call(dict(action='cancel', id=run['id']))
        worker.reconcile(self.bridge, lambda actor: True)
        self.assertEqual(self.call(dict(action='read', id=run['id']))['state'], 'running')
        self.assertEqual(sum(m == 'POST' for m, _, _ in self.mock.calls), 1)
