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

from dab import storage
from dab.scenarios import workshop
from dab.training.queue import Queue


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
        base = '/dolphinscheduler/projects/123/'
        route = url.path.removeprefix(base)
        failure = dict(code=42, msg='jdbc:private never-display-token')
        if not url.path.startswith(base) or self.headers.get('token') != 'never-display-token':
            result = failure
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
        from dab.etl import Integration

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
