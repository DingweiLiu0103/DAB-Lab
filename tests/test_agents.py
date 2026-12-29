"""Agent protocol, session boundaries, shared approval queue and the real DSH loop."""

import json
import os
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from dataforge import storage as s
from dataforge.agents import harness, registry, runtime, workspace
from dataforge.models import client
from dataforge.scenarios import workshop
from tests import test_auth
from tests.fixtures import experiment
from tests.test_scenarios import COUNT, LABEL, TABLE


def ref(doc):
    return dict(draft_id=doc['draft_id'], version=doc['version'])


class AgentTests(unittest.TestCase):
    request = test_auth.LoginTests.request

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {'DATAFORGE_API_KEY': 'never-disclose-key'}))
        test_auth.LoginTests.setUp(self)
        self.cookie = test_auth.LoginTests.create(self)
        s.put('models', {**s.get('models', 'default'), 'id': 'second', 'name': 'B', 'model': 'candidate'})

    def web(self, path='', body=None, status=200, cookie=None):
        response = self.request('/api/agents' + path, body, cookie or self.cookie, status=status)[0]
        return json.loads(response)

    def issue(self, *scopes):
        return self.web(
            '/connections', dict(label='测试连接', scopes=list(scopes or ('catalog',)), minutes=15)
        )

    def invoke(self, grant, name, args=None, status=200):
        headers = {'Authorization': 'Bearer ' + grant['token']}
        data = self.request(
            '/api/v1/tools/' + name, {} if args is None else args, headers=headers, status=status
        )[0]
        self.assertNotIn(b'never-disclose-key', data)
        self.assertNotIn(b'base_url', data)
        return json.loads(data)

    def approve(self, action, **options):
        return self.web('/decide', dict(action_id=action['action_id'], approve=True), **options)

    def test_cookie_is_not_a_tool_grant_and_bearer_is_not_a_login(self):
        grant = self.issue('catalog')
        auth = {'Authorization': 'Bearer ' + grant['token']}
        self.request('/api/v1/tools', cookie=self.cookie, status=401)
        self.request('/api/v1/openapi.json', cookie=self.cookie, status=401)
        self.request('/api/agents/decide', {}, headers=auth, status=401)
        self.request('/api/state', headers=auth, status=401)
        self.request('/api/agents/chat', {}, self.cookie, {'X-DAB-Client': 'agent'}, 403)
        self.request('/mcp/lab', {}, cookie=self.cookie, status=401)
        self.request('/mcp/lab', headers=auth, status=405)
        for hdr in (
            {'Host': 'foreign.invalid'},
            {'Origin': 'https://foreign.invalid'},
            {'Sec-Fetch-Site': 'cross-site'},
        ):
            self.request('/mcp/lab', {}, headers={**auth, **hdr}, status=403)
            self.request('/api/v1/tools', headers={**auth, **hdr}, status=403)
        self.request('/mcp/lab', {}, headers={**auth, 'MCP-Protocol-Version': 'invalid'}, status=400)
        self.request('/mcp/lab', {}, headers={**auth, 'Content-Type': 'text/plain'}, status=415)
        for path in ('/api/v1/tools', '/api/v1/openapi.json'):
            text = self.request(path, headers=auth)[0]
            self.assertIn(b'lab_catalog', text)
            self.assertNotIn(b'write_questions', text)
            self.assertNotIn(b'request_experiment', text)
            self.assertNotIn(b'question_outcomes', text)
        self.invoke(grant, 'create_draft', status=403)
        self.invoke(grant, 'list_experiments', status=403)
        self.invoke(grant, 'approve', status=403)
        self.invoke(grant, 'lab_catalog', dict(offset=True), 400)
        self.invoke(grant, 'lab_catalog', dict(verbose=True), 400)
        self.assertNotIn(grant['token'], str(self.web()))
        self.web('/revoke', dict(grant_id=grant['grant_id']))
        self.invoke(grant, 'lab_catalog', status=401)

    def test_expiry_logout_password_and_account_reset(self):
        grant = self.issue()
        # HTTP requests use the server's private hub. Expire that grant by advancing its clock.
        with patch('dataforge.agents.workspace.time.time', return_value=time.time() + 1000):
            self.invoke(grant, 'lab_catalog', status=401)
        grant = self.issue()
        self.request('/api/auth/logout', {}, self.cookie)
        self.invoke(grant, 'lab_catalog', status=401)
        self.cookie = self.request('/api/auth/login', self.login)[1].split(';')[0]
        grant = self.issue()
        new_password = 'New-password-812'
        self.cookie = self.request(
            '/api/auth/password', {**self.login, 'new_password': new_password}, self.cookie
        )[1].split(';')[0]
        self.invoke(grant, 'lab_catalog', status=401)
        grant = self.issue()
        self.accounts.reset('other', 'Other-password-261')
        self.invoke(grant, 'lab_catalog', status=401)

    def test_recover_requires_interrupted_saved_write_and_separate_approval(self):
        hub = workspace.Hub(self.accounts)
        key = self.accounts.key(self.cookie)
        grant = hub.chat(key)
        doc = hub.dispatch(grant, 'create_draft', dict(title='工单', brief='核对', kind='text'))
        doc = hub.dispatch(grant, 'write_questions', {**ref(doc), 'mode': 'replace', 'tasks': [LABEL]})
        turn = harness.Turn('恢复', 'default', 'A', 4)
        grant.turns.append(turn)
        turn.trace.append(dict(name='write_questions', ok=True, **ref(doc)))
        with self.assertRaises(ValueError):
            hub.recover(key, ref(doc))
        turn.status = 'error'
        with self.assertRaises(ValueError):
            hub.recover(key, {**ref(doc), 'version': 99})
        with patch.object(client, 'api_call') as call:
            receipt = hub.recover(key, ref(doc))
            self.assertEqual(receipt['status'], 'pending')
            with self.assertRaises(ValueError):
                hub.recover(key, ref(doc))
            call.assert_not_called()
        self.assertEqual(turn.trace[-1]['action_id'], receipt['action_id'])
        decision = hub.decide(key, dict(action_id=receipt['action_id'], approve=True))
        self.assertIn('dataset_id', decision['result'])

    def test_browser_revisions_require_a_new_approval_without_sharing_corrections(self):
        hub = workspace.Hub(self.accounts)
        key = self.accounts.key(self.cookie)
        grant = hub.chat(key)
        doc = hub.dispatch(grant, 'create_draft', dict(title='工单', brief='文本分类', kind='text'))
        initial = dict(question='我的钱还没到', expected='催货', validator='exact')
        doc = hub.dispatch(grant, 'write_questions', {**ref(doc), 'mode': 'replace', 'tasks': [initial]})
        action = hub.dispatch(grant, 'request_publish', ref(doc))
        corrected = {**initial, 'expected': '仅供平台核对的退款答案'}
        revision = dict(action_id=action['action_id'], version=doc['version'], tasks=[corrected])
        external = self.issue('datasets')
        self.request(
            '/api/agents/revise',
            revision,
            headers={'Authorization': 'Bearer ' + external['token']},
            status=401,
        )
        self.invoke(external, 'revise', revision, 403)
        for change in ({'version': 444}, {'tasks': [initial, initial]}, {'approve': True}):
            with self.assertRaises(ValueError):
                hub.revise(key, {**revision, **change})
        self.assertEqual(hub.pending(key), 1)
        new = hub.revise(key, revision)
        self.assertNotEqual(new['action_id'], action['action_id'])
        self.assertEqual(new['status'], 'pending')
        self.assertNotIn(corrected['expected'], str(hub.state(key)))
        self.assertNotIn('published', workshop.get(doc['draft_id']))
        self.assertEqual(hub.pending(key), 1)
        with self.assertRaises(ValueError):
            hub.revise(key, revision)
        with self.assertRaises(ValueError):
            hub.decide(key, dict(action_id=action['action_id'], approve=True))
        with self.assertRaises(ValueError):
            hub.dispatch(grant, 'get_draft', dict(draft_id=doc['draft_id']))
        decision = dict(action_id=new['action_id'], approve=True)
        result = hub.decide(key, decision)['result']
        self.assertEqual(
            s.get('datasets', result['dataset_id'])['tasks'][0]['expected'], corrected['expected']
        )
        with self.assertRaises(ValueError):
            hub.decide(key, decision)
        self.assertEqual(hub.pending(key), 0)

    def test_import_ownership_privacy_and_optimistic_updates(self):
        a, b = self.issue('datasets'), self.issue('datasets')
        table = self.invoke(a, 'import_table', dict(title='商店', brief='统计订单', file=TABLE['file']))
        self.assertIn('records', table['schema'])
        self.invoke(b, 'get_draft', dict(draft_id=table['draft_id']), 400)
        self.invoke(
            a,
            'write_questions',
            {**ref(table), 'mode': 'append', 'tasks': [{'question': '违规', 'sql': 'DELETE FROM records'}]},
            400,
        )
        request = {**ref(table), 'mode': 'replace', 'tasks': [COUNT]}
        saved = self.invoke(a, 'write_questions', request)
        self.assertEqual(saved['version'], 2)
        self.invoke(a, 'write_questions', request, 400)
        data = self.invoke(a, 'get_draft', dict(draft_id=saved['draft_id']))
        self.assertEqual(data['tasks'][0]['id'], 'case-01')
        self.invoke(a, 'get_draft', dict(draft_id=saved['draft_id'], task_ids=['case-02']), 400)
        for token in ['path', 'expected', 'private-row', 'private-file', '2017', 'sample']:
            self.assertNotIn(token, str(data))
        self.invoke(b, 'request_publish', ref(saved), 400)
        self.invoke(a, 'request_publish', {**ref(saved), 'reviewed': True}, 400)
        pending = self.invoke(a, 'request_publish', ref(saved))
        self.assertEqual(self.invoke(a, 'request_publish', ref(saved)), pending)
        local = workshop.edit(dict(id=saved['draft_id'], version=2, title='人审已修改'))
        self.invoke(a, 'get_draft', dict(draft_id=local['id']), 400)
        self.approve(pending, status=400)
        failed = self.invoke(a, 'get_action', dict(action_id=pending['action_id']))
        self.assertEqual(failed['status'], 'failed')
        self.assertNotIn('published', local)

    def test_synthetic_table_and_package(self):
        grant = self.issue('datasets')
        doc = self.invoke(grant, 'create_draft', dict(kind='table', title='合成', brief='生成订单'))
        self.assertTrue(doc['needs_data'])
        matrix = dict(columns=['id', 'price'], rows=[[i, 1 + i] for i in range(5)])
        data = self.invoke(
            grant, 'write_questions', {**ref(doc), 'mode': 'replace', 'tasks': [COUNT], 'data': matrix}
        )
        published = self.approve(self.invoke(grant, 'request_publish', ref(data)))
        uid = published['result']['dataset_id']
        self.assertEqual(s.get('datasets', uid)['tasks'][0]['expected'], 5)
        package = dict(format='dab-scenario-v1', kind='text', title='工单', tasks=[LABEL])
        doc = self.invoke(grant, 'import_scenario', dict(package=package))
        self.assertEqual(doc['task_count'], 1)
        self.invoke(grant, 'import_scenario', dict(package=package, path='private/path'), 400)

    def test_approval_bound_to_preview_and_issuing_browser(self):
        grant = self.issue('experiments')
        body = dict(name='单轮对比', dataset_id='demo-retail', model_ids=['default', 'second'])
        for change in [
            dict(max_batch_calls=0),
            dict(architectures=['plan'], task_ids=['revenue'], max_batch_calls=2),
            dict(
                architectures=['single', 'react', 'plan'],
                task_ids=['revenue'],
                repeats=2,
                thinking_mode='compare',
                max_batch_calls=31,
            ),
            dict(python_tool=True),
            dict(task_ids=['other']),
            dict(concurrency=50),
            dict(architectures=['vision']),
            dict(model_ids=['default', 'default']),
        ]:
            self.invoke(grant, 'request_experiment', {**body, **change}, 400)
        pending = self.invoke(grant, 'request_experiment', body)
        self.assertEqual(pending['status'], 'pending')
        self.assertNotIn('destinations', pending)
        self.assertEqual(self.web()['actions'][0]['destinations'][0], s.get('models', 'default')['base_url'])
        self.assertEqual(json.loads(self.request('/api/state', cookie=self.cookie)[0])['agent_pending'], 1)
        self.assertEqual(pending['preview']['max_batch_calls'], pending['preview']['trials'])
        self.assertEqual(pending['preview']['architectures'], ['single'])
        self.assertFalse(s.history())
        self.web('/decide', dict(action_id=pending['action_id'], approve=True, config={}), 400)
        other = self.request('/api/auth/login', self.login)[1].split(';')[0]
        self.assertEqual(self.web(cookie=other)['actions'], [])
        self.approve(pending, cookie=other, status=400)
        s.patch('models', 'second', {'base_url': 'http://127.0.0.1:1234/v1'})
        self.approve(pending, status=400)
        self.assertFalse(s.history())
        pending = self.invoke(grant, 'request_experiment', body)
        self.web('/decide', dict(action_id=pending['action_id'], approve=False))
        self.approve(pending, status=400)
        pending = self.invoke(grant, 'request_experiment', body)
        with patch('dataforge.agents.workspace.time.time', return_value=time.time() + 610):
            self.approve(pending, status=400)
        self.approve(pending, status=400)
        self.assertFalse(s.history())

    def test_concurrent_approval_is_single_use_and_results_are_scoped(self):
        actor = self.issue('experiments')
        other = self.issue('experiments')
        request = dict(
            name='重放',
            dataset_id='demo-retail',
            task_ids=['revenue'],
            model_ids=['default', 'second'],
            architectures=['single', 'react', 'plan'],
            max_steps=3,
            repeats=2,
            thinking_mode='compare',
            thinking_api='direct',
        )
        plan = self.invoke(actor, 'request_experiment', request)
        self.assertEqual(plan['preview']['thinking_api'], 'direct')
        self.assertEqual(plan['preview']['trials'], 24)
        self.assertEqual(plan['preview']['max_batch_calls'], 64)
        self.invoke(other, 'get_action', dict(action_id=plan['action_id']), 400)

        def approve(_):
            conn = test_auth.LocalClient('127.0.0.1', self.port, timeout=12)
            try:
                payload = json.dumps(dict(action_id=plan['action_id'], approve=True))
                headers = {'Cookie': self.cookie, 'Content-Type': 'application/json', 'X-DAB-Client': 'web'}
                conn.request('POST', '/api/agents/decide', body=payload, headers=headers)
                response = conn.getresponse()
                response.read()
                return response.status
            finally:
                conn.close()

        with ThreadPoolExecutor(max_workers=4) as pool:
            outcomes = list(pool.map(approve, range(4)))
        self.assertCountEqual(outcomes, [200, 400, 400, 400])
        self.assertEqual(len(s.history()), 6)
        target = dict(experiment_id=s.history()[0]['id'])
        for row in s.history():
            self.assertEqual(row['config']['thinking_api'], 'direct')
            self.assertEqual(row['config']['max_batch_calls'], 64)
            self.assertFalse(row['config']['python_tool'])
        for method in ('experiment_status', 'compare_models', 'request_cancel'):
            self.invoke(other, method, target, 400)
        self.assertEqual(self.invoke(actor, 'experiment_status', target)['status'], 'queued')
        history = self.issue('reports')
        self.assertEqual(self.invoke(history, 'list_experiments')['total'], 6)
        response = self.invoke(history, 'compare_models', target)
        for sensitive in ('secret', 'manifest', 'trace', 'raw', 'results', 'api_key', 'expected'):
            self.assertNotIn(sensitive, str(response))
        self.assertEqual(len(response['models']), 2)
        query = dict(**target, model_id='second', limit=1)
        self.invoke(other, 'question_outcomes', query, 400)
        self.invoke(self.issue(), 'question_outcomes', query, 403)
        self.invoke(actor, 'question_outcomes', {**query, 'baseline_id': 'unrelated'}, 400)
        result = self.invoke(actor, 'question_outcomes', query)
        self.assertEqual(result, self.invoke(history, 'question_outcomes', query))
        self.assertEqual(len(result['questions']), 1)
        self.assertEqual(result['questions'][0]['scored'], 0)
        self.assertIsNone(result['questions'][0]['delta'])
        self.assertEqual(self.invoke(actor, 'question_outcomes', dict(**query, focus='wrong'))['total'], 0)
        self.approve(self.invoke(actor, 'request_cancel', target))
        self.assertEqual(self.invoke(actor, 'experiment_status', target)['status'], 'cancelled')

    def test_question_outcomes_distinguish_wrong_answers_from_errors_and_missing_trials(self):
        doc = experiment(sizes=(4,), repeats=2, source='dab-official')
        rows = doc['results']
        rows[0].update(status='failed', error='HTTP 503 private-service')
        rows[1]['validation_error'] = 'private-detail'
        rows[5] = dict(rows[4])
        rows[8].update(status='cancelled', passed=None, official_passed=None)
        rows[9]['question'] = 'different from snapshot'
        s.put('experiments', doc)
        actor = self.issue('reports')
        query = dict(experiment_id=doc['id'], model_id='a', baseline_id='b')
        result = self.invoke(actor, 'question_outcomes', query)
        for private in ('private-', 'question0', 'model_version', 'expected', 'secret', 'trace'):
            self.assertNotIn(private, str(result))
        stats = [(q['scored'], q['wrong'], q['errors'], q['paired']) for q in result['questions']]
        self.assertEqual(stats, [(1, 0, 2, 1), (0, 0, 1, 0), (0, 0, 0, 0), (2, 2, 0, 2)])
        self.assertEqual(self.invoke(actor, 'question_outcomes', dict(**query, focus='errors'))['total'], 2)
        wrong = self.invoke(actor, 'question_outcomes', dict(**query, focus='wrong'))
        self.assertEqual([q['task_id'] for q in wrong['questions']], ['3'])
        self.assertEqual(wrong['questions'][0]['delta'], -1)
        self.invoke(actor, 'question_outcomes', dict(**query, limit=51), 400)
        self.invoke(actor, 'question_outcomes', dict(**query, model='private'), 400)

    def test_grant_revoke_discards_pending_requests(self):
        actor = self.issue('experiments')
        plan = self.invoke(
            actor, 'request_experiment', dict(name='拒绝', dataset_id='demo-retail', model_ids=['default'])
        )
        self.web('/revoke', dict(grant_id=actor['grant_id']))
        self.approve(plan, status=400)
        self.assertFalse(s.history())

    def test_protocol_shapes_and_dsh_isolation(self):
        grant = self.issue('datasets', 'experiments', 'reports')
        headers = {'Authorization': 'Bearer ' + grant['token']}
        tools = json.loads(self.request('/api/v1/tools', headers=headers)[0])['tools']
        self.assertEqual(
            {tool['name'] for tool in tools},
            {n for n, t in registry.TOOLS.items() if t.scope not in ('projects', 'flows')},
        )
        self.assertTrue(all(tool['inputSchema']['additionalProperties'] is False for tool in tools))
        req = {
            'jsonrpc': '2.0',
            'method': 'tools/call',
            'id': 3,
            'params': {'name': 'request_experiment', 'arguments': {}},
        }
        res = json.loads(self.request('/mcp/lab', req, headers=headers)[0])
        self.assertTrue(res['result']['isError'])
        req['params']['name'] = 'read_file'
        res = json.loads(self.request('/mcp/lab', req, headers=headers)[0])
        self.assertEqual(res['error']['code'], -32602)
        self.request(
            '/mcp/lab', dict(jsonrpc='2.0', method='notifications/initialized'), headers=headers, status=202
        )
        self.assertFalse(self.web()['turns'])
        with patch.object(runtime, 'status', return_value={'ready': False}):
            self.web('/chat', dict(prompt='Hello', model_id='default'), 400)
        with (
            patch.dict(os.environ, {'NODE_OPTIONS': 'invalid', 'DEEPSEEK_API_KEY': 'unused'}),
            patch('shutil.which', return_value='node'),
        ):
            options = runtime._options()
            self.assertIn('--permission', options['args'])
            self.assertTrue(set(options['env']) <= {'SystemRoot', 'WINDIR'})

    def chat_turn(self, **kwargs):
        return self.web('/chat', {'prompt': '为工单分流设计题集', 'model_id': 'default', **kwargs}, 202)

    def wait_turn(self):
        for _ in range(120):
            value = self.web()
            if not value['busy']:
                return value['turns'][-1]
            time.sleep(0.05)
        self.fail('DSH did not settle')

    def need_runtime(self):
        if not runtime.status()['ready']:
            if os.environ.get('DATAFORGE_REQUIRE_DSH'):
                self.fail(runtime.MISSING)
            self.skipTest(runtime.MISSING)

    def test_real_dsh_session_replay_repair_and_private_thinking(self):
        self.need_runtime()
        calls = []

        def provider(model, messages, tools, **kwargs):
            calls.append(messages)
            counts = {'prompt_tokens': 11, 'completion_tokens': 6}
            if len(calls) == 1:
                self.assertIn('DeepSeek Harness', messages[0]['content'])
                self.assertEqual(
                    {tool['function']['name'] for tool in tools},
                    {
                        n
                        for n, t in registry.TOOLS.items()
                        if not t.external_only and t.scope not in ('projects', 'flows')
                    },
                )
                return {
                    'tool_calls': [{'id': 'bad', 'function': {'name': 'create_draft', 'arguments': '{}'}}],
                    'reasoning_content': 'transient-value',
                }, counts
            if len(calls) == 2:
                self.assertEqual(messages[-2]['reasoning_content'], 'transient-value')
                self.assertEqual(messages[-1]['role'], 'tool')
                return {
                    'tool_calls': [
                        {
                            'id': 'draft',
                            'function': {
                                'name': 'create_draft',
                                'arguments': json.dumps(dict(title='工单', kind='text', brief='核对标签')),
                            },
                        }
                    ]
                }, counts
            self.assertIn('draft_id', messages[-1]['content'])
            return {'content': '草稿已生成'}, counts

        with patch.object(client, 'api_call', side_effect=provider):
            self.chat_turn()
            first = self.wait_turn()
        self.assertEqual(first['status'], 'done', first)
        self.assertEqual(first['usage']['calls'], 3)
        self.assertEqual(first['usage']['input'], 33)
        self.assertEqual([event['ok'] for event in first['trace']], [False, True])
        self.assertIn('title', first['trace'][0]['error'])
        self.assertEqual(len(workshop.summaries()), 1)
        self.assertNotIn('transient-value', str(self.web()))
        self.web('/chat', dict(model_id='second', prompt='改用第二个模型'), 400)
        with patch.object(client, 'api_call', return_value=({'content': '好的'}, {})) as mock:
            self.chat_turn(prompt='继续')
            self.assertEqual(self.wait_turn()['status'], 'done')
            previous = mock.call_args.args[1]
            self.assertIn('草稿已生成', str(previous))
            self.assertNotIn('transient-value', str(previous))
        self.web('/reset', {})
        self.assertFalse(self.web()['turns'])
        self.assertEqual(len(workshop.summaries()), 1)

    def test_references_use_only_local_metadata_and_validate_before_sending(self):
        self.need_runtime()
        item = {'kind': 'model', 'id': 'default'}
        with patch.object(client, 'api_call', return_value=({'content': '已收到引用'}, {})) as mock:
            for refs in (
                [item] * 7,
                [{**item, 'name': 'spoof'}],
                [dict(kind='model', id='missing')],
                [dict(kind='files', id='default')],
            ):
                self.web('/chat', dict(prompt='试用', model_id='default', references=refs), 400)
            mock.assert_not_called()
            self.chat_turn(references=[item, item, {'kind': 'dataset', 'id': 'demo-retail'}])
            result = self.wait_turn()
            self.assertEqual(result['status'], 'done')
            self.assertEqual(len(result['references']), 2)
            self.assertEqual(result['references'][0], {**item, 'name': s.get('models', 'default')['name']})
            self.assertEqual(set(result['references'][1]), {'id', 'kind', 'name'})
            text = mock.call_args.args[1][-1]['content']
            self.assertNotIn('never-disclose-key', text)
            self.assertNotIn('base_url', text)
            self.assertIn('demo-retail', text)

    def test_turn_stream_authorization_snapshot_append_and_disposal(self):
        self.need_runtime()
        ready, resume = threading.Event(), threading.Event()

        def provider(*args, on_delta, **kwargs):
            on_delta('开头', 'answer')
            ready.set()
            resume.wait(8)
            on_delta('结尾', 'answer')
            return {'content': '开头结尾'}, {}

        with patch.object(client, 'api_call', side_effect=provider) as mock:
            turn = self.chat_turn()
            path = '/api/agents/events/' + turn['id']
            try:
                self.assertTrue(ready.wait(5))
                self.request(path, status=401)
                self.request(path, headers={'Authorization': 'Bearer ' + self.issue()['token']}, status=401)
                self.request(
                    path, cookie=self.cookie, headers={'Origin': 'https://other.invalid'}, status=403
                )
                _, other = self.request('/api/auth/login', self.login)
                self.request(path, cookie=other.split(';')[0], status=204)
                reader = test_auth.LocalClient('127.0.0.1', self.port, timeout=8)
                self.addCleanup(reader.close)
                reader.request('GET', path, headers={'Cookie': self.cookie})
                response = reader.getresponse()
                self.assertEqual(response.status, 200)
                self.assertIn('text/event-stream', response.getheader('Content-Type'))
                self.assertEqual(response.getheader('Cache-Control'), 'no-store')
                first = json.loads(response.readline().removeprefix(b'data: '))['turn']
                self.assertEqual(first['status'], 'running')
                self.assertEqual(first['text'], '开头')
                self.assertNotIn('never-disclose-key', repr(first))
            finally:
                resume.set()
            chunks = response.read().decode().splitlines()
            updates = [json.loads(line[6:]) for line in chunks if line.startswith('data: ')]
            self.assertEqual(updates[0]['base'], first['revision'])
            self.assertEqual(updates[0]['patch']['append'], '结尾')
            self.assertEqual(updates[-1]['patch']['status'], 'done')
            snap = self.request(path, cookie=self.cookie)[0]
            self.assertEqual(json.loads(snap[6:])['turn']['text'], '开头结尾')
            self.assertEqual(mock.call_count, 1)
            self.web('/reset', {})
            self.request(path, cookie=self.cookie, status=204)

    def test_stop_and_limit_prevent_more_calls_and_writes(self):
        self.need_runtime()
        release = threading.Event()
        busy = threading.Event()

        def provider(*args, **kw):
            busy.set()
            release.wait(5)
            return {
                'tool_calls': [
                    {
                        'id': 'go',
                        'function': {
                            'name': 'create_draft',
                            'arguments': json.dumps(dict(kind='text', title='无效', brief='不写入')),
                        },
                    }
                ]
            }, {}

        with patch.object(client, 'api_call', side_effect=provider) as mock:
            turn = self.chat_turn()
            try:
                self.assertTrue(busy.wait(4))
                self.web('/chat', dict(model_id='default', prompt='同时申请'), 400)
                self.web('/stop', {'id': turn['id']})
            finally:
                release.set()
            self.assertEqual(self.wait_turn()['status'], 'stopped')
            self.assertEqual(mock.call_count, 1)
            self.chat_turn(max_calls=1)
            limited = self.wait_turn()
            self.assertEqual(limited['status'], 'error')
            self.assertEqual(limited['usage']['calls'], 1)
            self.assertIsNone(mock.call_args.args[2])
        self.assertFalse(workshop.summaries())
