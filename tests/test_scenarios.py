"""Scenario construction, review, scoped agent access and blind evaluation."""

import base64
import io
import json
import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook

from dataforge import storage as s
from dataforge.datasets import catalog
from dataforge.evaluation import engine, experiments, grading
from dataforge.models import client
from dataforge.reports import analysis_report
from dataforge.scenarios import agent, bridge, exchange, questions, tables, verification, workshop
from tests import test_auth

TEXT = dict(title='工单路由', kind='text', quantity=1, brief='private-note')
LABEL = dict(question='归类客户诉求', expected='private-label', tags=['归类'])
COUNT = dict(question='共有几行？', sql='SELECT count(*) FROM records')
USAGE = dict(prompt_tokens=11, completion_tokens=4)


def upload(data, name='private-file.csv'):
    if isinstance(data, str):
        data = data.encode('utf-8-sig')
    return dict(name=name, content=base64.b64encode(data).decode())


TABLE = {**TEXT, 'kind': 'table', 'file': upload('分店,数量,编码\nprivate-row,2017,001\n乙,21,002')}


def key(d):
    return dict(id=d['id'], version=d['version'])


def model_reply(data):
    return {'content': '~~~json\n'.replace('~', chr(96)) + json.dumps(data) + '\n' + chr(96) * 3}, USAGE


class ScenarioTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(s, 'DATA', Path(self.enterContext(tempfile.TemporaryDirectory()))))
        self.enterContext(patch.dict(os.environ, {'DATAFORGE_API_KEY': 'fixture-only'}))
        s.seed()
        s.put('models', {**s.get('models', 'default'), 'id': 'candidate', 'model': 'model-b', 'name': 'B'})

    def seed(self, body=TEXT, tasks=None):
        doc = workshop.create(body)
        return workshop.edit({**key(doc), 'tasks': tasks or [LABEL]})

    def publish(self, doc):
        return workshop.publish({**key(doc), 'reviewed': True})

    def test_just_published_dataset_can_be_run_without_reloading(self):
        dataset = self.publish(self.seed())['dataset']
        model = s.get('models', 'default')
        run = experiments.create_experiment(
            {
                'model_ids': ['default'],
                'architecture': 'text',
                'dataset_ids': [dataset['id']],
                'snapshots': {
                    'models': {'default': s.digest(model)},
                    'datasets': {dataset['id']: dataset.get('snapshot_id')},
                },
            }
        )
        self.assertEqual(run['status'], 'queued')
        self.assertEqual(run['total'], 1)

    def test_blind_check_has_no_answer_key_or_side_effects(self):
        doc = self.seed()
        model = s.get('models', 'candidate')
        body = dict(
            **key(doc),
            model_id=model['id'],
            model=model['model'],
            base_url=model['base_url'],
            task_id='case-01',
        )
        with patch.object(client, 'api_call', return_value=({'content': '另一答案'}, USAGE)) as call:
            self.assertEqual(verification.verify(body), {'status': 'conflict', 'answer': '另一答案'})
            sent = str(call.call_args.args[1])
            self.assertIn(LABEL['question'], sent)
            for private in (LABEL['expected'], TEXT['brief'], TEXT['title']):
                self.assertNotIn(private, sent)
            self.assertEqual(workshop.load(body), doc)
            for change in ({'version': 0}, {'task_id': 'bad'}, {'model': 'other'}, {'base_url': 'other'}):
                with self.assertRaises(ValueError):
                    verification.verify({**body, **change})
            call.assert_called_once()

        def concurrent_edit(*args, **kwargs):
            workshop.edit({**key(doc), 'tasks': [{**LABEL, 'expected': '新版'}]})
            return {'content': LABEL['expected']}, USAGE

        with patch.object(client, 'api_call', side_effect=concurrent_edit), self.assertRaises(ValueError):
            verification.verify(body)

    def test_connection_change_before_or_during_blind_check(self):
        doc = self.seed()
        model = s.get('models', 'candidate')
        body = dict(
            **key(doc),
            model_id=model['id'],
            model=model['model'],
            base_url=model['base_url'],
            snapshot_id=s.digest(model),
            task_id='case-01',
        )

        def update(*args, **kwargs):
            s.patch('models', 'candidate', {'version': 'changed'})
            return {'content': 'private'}, USAGE

        with patch.object(client, 'api_call', side_effect=update) as call:
            for _ in range(2):
                with self.assertRaises(verification.StaleVerification):
                    verification.verify(body)
            call.assert_called_once()
        self.assertEqual(workshop.load(body), doc)

    def test_blind_check_uses_strict_grading_and_rejects_partial_answers(self):
        doc = self.seed(tasks=[dict(question='一加一', expected=2, validator='numeric')])
        model = s.get('models', 'default')
        body = dict(
            **key(doc),
            model_id=model['id'],
            model=model['model'],
            base_url=model['base_url'],
            task_id='case-01',
        )
        for raw, finish, status in (
            ('2', 'length', 'incomplete'),
            ('', 'stop', 'incomplete'),
            ('是2', 'stop', 'incomplete'),
            ('2.0', 'stop', 'match'),
            ('1', 'stop', 'conflict'),
        ):
            reply = ({'content': raw}, {'finish_reason': finish})
            with patch.object(client, 'api_call', return_value=reply):
                self.assertEqual(verification.verify(body)['status'], status)

    def test_immutable_publication_and_revision_conflicts(self):
        doc = self.seed()
        with self.assertRaises(ValueError):
            workshop.publish(key(doc))
        bank = self.publish(doc)
        self.assertEqual(bank['dataset']['scored_count'], 1)
        self.assertNotIn('private-note', json.dumps(bank['dataset']))
        with self.assertRaisesRegex(ValueError, '已更新'):
            workshop.edit({**key(doc), 'tasks': []})
        same = self.publish(bank['draft'])
        self.assertEqual(bank['dataset']['id'], same['dataset']['id'])
        preferences = workshop.edit({**key(same['draft']), 'append': True})
        self.assertEqual(preferences['published'], same['dataset']['id'])
        new_doc = workshop.edit({**key(preferences), 'tasks': [dict(LABEL, expected='updated')]})
        self.assertNotIn('published', new_doc)
        self.assertIsNone(s.scenario_summaries()[0]['published'])
        updated = self.publish(new_doc)
        original = bank['dataset']['id']
        self.assertNotEqual(original, updated['dataset']['id'])
        self.assertEqual(s.get('datasets', original)['tasks'][0]['expected'], 'private-label')
        with self.assertRaises(ValueError):
            catalog.save_answers(dict(id=original, answers={'case-01': 'override'}))
        self.assertEqual(len(workshop.summaries()), 1)
        self.assertNotIn('tasks', workshop.summaries()[0])

    def test_copy_draft_and_frozen_snapshot_omit_history_and_grants(self):
        doc = workshop.create(TEXT)
        author = dict(id='default', model='author')
        draft = workshop.accept(doc, {'tasks': [LABEL]}, author, 'private-instruction')
        result = self.publish(draft)
        ds = result['dataset']
        updated = workshop.edit({**key(result['draft']), 'tasks': [dict(LABEL, expected='updated')]})
        copy = exchange.duplicate({'dataset_id': ds['id'], 'revision': ds['revision']})
        self.assertNotEqual(copy['id'], updated['id'])
        self.assertNotIn('published', copy)
        self.assertNotIn('private-instruction', json.dumps(copy))
        self.assertNotIn('private-note', json.dumps(copy))
        self.assertEqual(copy['authors'], [author])
        self.assertEqual(copy['tasks'][0]['expected'], LABEL['expected'])
        self.assertEqual(copy['version'], 1)
        self.assertEqual(copy['turns'], [])
        local = exchange.duplicate(key(updated))
        self.assertEqual(local['brief'], TEXT['brief'])
        self.assertEqual(local['tasks'], updated['tasks'])
        self.assertNotEqual(local['id'], updated['id'])
        self.assertEqual(workshop.get(updated['id']), updated)
        before = workshop.summaries()
        for payload in [
            key(draft),
            {'dataset_id': ds['id'], 'revision': 'stale'},
            {'dataset_id': 'demo-retail'},
            {'dataset_id': []},
            {**key(updated), 'dataset_id': ds['id']},
        ]:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                exchange.duplicate(payload)
        self.assertEqual(workshop.summaries(), before)

    def test_copied_tables_use_original_local_data_without_sharing_samples(self):
        for draft in [
            self.seed({**TABLE, 'share_examples': True}, [COUNT]),
            exchange.example({'kind': 'table'}),
        ]:
            ds = self.publish(draft)['dataset']
            copied = exchange.duplicate(dict(dataset_id=ds['id'], revision=ds['revision']))
            self.assertEqual(copied['table'], draft['table'])
            self.assertEqual(copied['tasks'], draft['tasks'])
            self.assertFalse(copied['share_examples'])
            self.assertNotIn('private-row', json.dumps(agent.preview(key(copied))))
            self.assertEqual(exchange.package(key(copied))['content_hash'], draft['table']['content_hash'])
            self.assertNotIn('private-row', json.dumps(ds))
            self.assertNotEqual(self.publish(copied)['dataset']['id'], ds['id'])

    def test_draft_picker_orders_by_last_edit_and_only_returns_summary(self):
        updated = self.seed()
        other = workshop.create(TEXT)
        changed = workshop.edit({**key(updated), 'title': '最新草稿'})
        latest, earlier = workshop.summaries()
        self.assertEqual(earlier['id'], other['id'])
        self.assertEqual(
            latest,
            {
                **key(changed),
                'kind': 'text',
                'title': '最新草稿',
                'task_count': 1,
                'updated_at': changed['updated_at'],
                'published': None,
            },
        )

    def test_structured_answer_contract_and_invalid_inputs(self):
        for value in (True, 0, 21, 1.5, '1'):
            with self.assertRaises(ValueError):
                workshop.create(dict(TEXT, quantity=value))
        for item in (
            dict(expected=''),
            dict(expected='nan', validator='numeric'),
            dict(expected=True, validator='numeric'),
            dict(validator='json', expected={'z': float('inf')}),
            dict(validator='set', expected=['a', 'a']),
            dict(validator='json', expected=[]),
            dict(question=''),
            dict(validator='judge'),
            dict(tags=['a'] * 6),
        ):
            with self.assertRaises(ValueError):
                questions.validate(TEXT, [{**LABEL, **item}])
        with self.assertRaisesRegex(ValueError, '重复'):
            questions.validate(TEXT, [LABEL, dict(LABEL, question='归 类客户诉求？')])
        for validator, value, ok, bad in (
            ('exact', '001', '001', '1'),
            ('numeric', 1.23, '1.230', '1.24'),
            ('set', ['红', '蓝'], '["蓝","红"]', '[1]'),
            ('json', {'a': True, 'b': 0}, '{"b":0,"a":true}', '{"a":1,"b":0}'),
        ):
            task = questions.validate(TEXT, [dict(LABEL, validator=validator, expected=value)])[0]
            self.assertTrue(grading.score(questions.parse_answer(ok, validator), task))
            self.assertFalse(grading.score(questions.parse_answer(bad, validator), task))
            self.assertFalse(grading.score(questions.parse_answer('oops', validator), task))

    def test_local_query_checks_and_private_projection(self):
        doc = self.seed(TABLE, [dict(COUNT, expected='incorrect', sql='SELECT sum("数量") FROM records')])
        self.assertEqual(doc['tasks'][0]['expected'], 2038)
        self.assertEqual(doc['table']['sample'][0][-1], '001')
        context = json.dumps(agent.preview(key(doc)))
        for secret in (
            'private-file',
            'private-row',
            '2038',
            '2017',
            doc['id'],
            'fixture-only',
            doc['table']['sha256'],
        ):
            self.assertNotIn(secret, context)
        doc = workshop.edit({**key(doc), 'share_examples': True})
        self.assertIn('private-row', json.dumps(agent.context(doc)))
        with closing(tables.Reference(doc['table'])) as ref:
            self.assertEqual(ref.value(COUNT['sql']), 2)
            self.assertEqual(ref.value('SELECT max("数量") FROM records'), 2017)
            for sql in (
                'select 1',
                'SELECT 1 FROM records LIMIT 1',
                'SELECT "分店" FROM records',
                'DELETE FROM records',
                'SELECT count(*) FROM records; SELECT 1',
                'SELECT random() FROM records',
                'SELECT NULL FROM records',
                'SELECT * FROM sqlite_master',
                'SELECT avg("错列") FROM records',
                'SELECT "分店" FROM records LIMIT 1',
                'SELECT max("分店"),max("数量") FROM records',
                'SELECT count(*) FROM records, sqlite_master',
                'select sum("数量") from records where 0',
            ):
                with self.subTest(sql=sql), self.assertRaises(ValueError):
                    ref.value(sql)
        ds = s.get('datasets', self.publish(doc)['dataset']['id'])
        self.assertNotIn('private-row', json.dumps(ds))
        self.assertTrue(engine.expected_fingerprints([ds]))
        path = tables.verified(doc['table'])
        path.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            engine.expected_fingerprints([ds])
        with self.assertRaises(ValueError):
            tables.verified(doc['table'])

    def test_portable_packages_only_include_questions_and_required_metadata(self):
        doc = self.seed()
        pack = exchange.package(key(doc))
        self.assertEqual(set(pack), {'format', 'title', 'tasks', 'kind'})
        self.assertNotIn('private-note', str(pack))
        self.assertNotIn(doc['id'], str(pack))
        restored = exchange.restore(dict(package=pack))
        self.assertNotEqual(restored['id'], doc['id'])
        self.assertTrue(restored['imported'])
        self.assertEqual(doc['tasks'], restored['tasks'])
        self.assertFalse(restored['share_examples'])
        doc = self.seed(TABLE, [COUNT])
        doc = workshop.edit(dict(key(doc), share_examples=True))
        pack = exchange.package(key(doc))
        for secret in (
            'private-file',
            'private-row',
            'private-note',
            'expected',
            'sample',
            'fixture-only',
            'path',
        ):
            self.assertNotIn(secret, str(pack))
        for bad in ({}, dict(package=pack), dict(package=pack, file=upload('x\n1234'))):
            with self.assertRaises(ValueError):
                exchange.restore(bad)
        pack['tasks'][0]['expected'] = 99
        pack['databases'] = {'main': {'path': 'fake'}}
        restored = exchange.restore(dict(package=pack, file=TABLE['file']))
        self.assertEqual(restored['tasks'][0]['expected'], 2)
        self.assertFalse(restored['share_examples'])
        self.assertNotIn('databases', restored)

    def test_append_preserves_reviewed_work_and_rejects_duplicates(self):
        doc = self.seed()
        doc = workshop.edit(dict(key(doc), append=True))
        prompt = agent.preview(key(doc))
        self.assertTrue(prompt['request']['append'])
        self.assertNotIn('private-label', str(prompt))
        with self.assertRaisesRegex(ValueError, '重复'):
            workshop.accept(doc, {'tasks': [LABEL]}, {}, '')
        doc = workshop.accept(doc, {'tasks': [dict(LABEL, question='新问题')]}, {}, '')
        self.assertEqual(len(doc['tasks']), 2)
        self.assertEqual(doc['tasks'][0]['expected'], LABEL['expected'])
        rows = [dict(LABEL, question='第' + str(i) + '条') for i in range(100)]
        doc = workshop.edit(dict(key(doc), tasks=rows))
        with patch.object(client, 'api_call') as call:
            with self.assertRaisesRegex(ValueError, '最多 100'):
                agent.generate(dict(key(doc), model_id='default'))
        call.assert_not_called()

    def test_bundled_examples_and_answer_keys(self):
        text = exchange.example({'kind': 'text'})
        self.assertEqual({t['validator'] for t in text['tasks']}, set(questions.FORMATS))
        sales = exchange.example({'kind': 'table'})
        self.assertEqual([t['expected'] for t in sales['tasks']], [8, 360, 3, 155, '北店', 40])
        self.assertTrue(self.publish(sales)['dataset']['synthetic'])
        with self.assertRaises(ValueError):
            exchange.example({'kind': '../other'})

    def test_synthetic_atomicity_and_frozen_source(self):
        with self.assertRaises(ValueError):
            workshop.create(dict(TABLE, synthesize=True))
        doc = workshop.create(dict(TEXT, kind='table', synthesize=True))
        args = dict(key(doc), model_id='default')
        self.assertTrue(agent.preview(args)['request']['synthesize'])
        self.assertNotIn('table', doc)
        data = dict(columns=['门店', '金额'], rows=[['虚构店' + str(i), 20 * i] for i in range(5)])
        for bad in (
            None,
            dict(data, columns=['a']),
            dict(data, rows=[['a', 5]] * 4),
            dict(data, rows=[['a']] * 7),
            dict(data, rows=[[None, '']] * 7),
            dict(data, rows=[['a', {}]] * 7),
            dict(data, rows=[['a', 1]] * 41),
        ):
            with self.assertRaises(ValueError):
                workshop.accept(doc, {'data': bad, 'tasks': [COUNT]}, {}, '')
        with self.assertRaises(ValueError):
            workshop.accept(doc, {'data': data, 'tasks': [dict(COUNT, sql='SELECT * FROM records')]}, {}, '')
        self.assertFalse(list((s.DATA / 'scenario-data').glob('*.sqlite')))
        self.assertEqual(doc, workshop.get(doc['id']))
        response = model_reply({'tasks': [dict(COUNT, expected=99)], 'data': data})
        with patch.object(client, 'api_call', return_value=response):
            doc = agent.generate(args)
        self.assertEqual(doc['tasks'][0]['expected'], 5)
        self.assertEqual(len(doc['table']['synthetic']['rows']), 5)
        restored = exchange.restore(dict(package=exchange.package(key(doc))))
        self.assertEqual(restored['tasks'], doc['tasks'])
        self.assertEqual(restored['table']['content_hash'], doc['table']['content_hash'])
        next_prompt = agent.preview(key(doc))
        self.assertNotIn('虚构店', str(next_prompt))
        self.assertNotIn('synthesize', next_prompt['request'])
        with self.assertRaises(ValueError):
            workshop.accept(doc, {'data': data, 'tasks': [COUNT]}, {}, '')
        bank = self.publish(doc)['dataset']
        self.assertTrue(bank['synthetic'])
        self.assertNotIn('虚构店', str(bank))

    def test_csv_and_excel_fail_closed(self):
        for data in (
            '',
            'a,A\n1,2',
            'a,\n1,2',
            '只有标题',
            'a\n1,2',
            'a\n' + 'b' * 2049,
            'a\n' + '1\n' * 5001,
        ):
            with self.assertRaises(ValueError):
                tables.prepare(upload(data))
        for value in (upload('x', 'bad.xlsx'), upload('a', 'a.exe'), {'name': 'a.csv', 'content': '?/!'}):
            with self.assertRaises(ValueError):
                tables.prepare(value)
        book = Workbook()
        book.active.append(['编号', '合计'])
        book.active.append([7, 2.5])
        book.active['A2'].number_format = '000'
        buf = io.BytesIO()
        book.save(buf)
        info = tables.prepare(upload(buf.getvalue(), 'test.xlsx'))
        self.assertEqual(info['sample'], [['007', 2.5]])
        book.active.append([8, '=1+1'])
        buf = io.BytesIO()
        book.save(buf)
        with self.assertRaisesRegex(ValueError, '公式'):
            tables.prepare(upload(buf.getvalue(), 'test.xlsx'))

    def test_clarify_follow_up_repair_usage_and_saved_trace(self):
        doc = workshop.create(TEXT)
        args = {**key(doc), 'model_id': 'default'}
        with patch.object(client, 'api_call', return_value=model_reply({'clarify': '如何定义退款？'})):
            doc = agent.generate(args)
        self.assertFalse(doc['tasks'])
        self.assertEqual(doc['turns'][0]['kind'], 'clarify')
        args.update(**key(doc), repair=True, instruction='仅受理已付款订单')
        with patch.object(
            client,
            'api_call',
            side_effect=[
                ({'content': 'broken', 'reasoning_content': 'secret-chain'}, USAGE),
                model_reply({'tasks': [LABEL]}),
            ],
        ) as mock:
            doc = agent.generate(args)
        self.assertEqual(mock.call_count, 2)
        content = mock.call_args.args[1][1]['content']
        for expected in ('如何定义退款', '已付款', 'correction'):
            self.assertIn(expected, content)
        self.assertNotIn('secret-chain', str(doc) + content)
        self.assertEqual(doc['turns'][-1]['usage'], dict(calls=2, prompt_tokens=22, completion_tokens=8))
        self.assertEqual(doc['authors'][0]['id'], 'default')
        self.assertEqual(doc['tasks'][0]['expected'], LABEL['expected'])
        with self.assertRaises(ValueError):
            agent.generate(args)

    def test_no_silent_retry_and_no_changed_draft(self):
        doc = self.seed()
        args = {**key(doc), 'model_id': 'default'}
        with patch.object(client, 'api_call', return_value=model_reply({'tasks': []})) as mock:
            with self.assertRaises(ValueError):
                agent.generate(args)
            self.assertEqual(mock.call_count, 1)
        with patch.object(client, 'api_call', side_effect=ValueError('HTTP 429')) as mock:
            with self.assertRaisesRegex(ValueError, '429'):
                agent.generate(dict(args, repair=True))
            self.assertEqual(mock.call_count, 1)
        with workshop.generating(args):
            with self.assertRaises(ValueError):
                agent.generate(args)
            with self.assertRaises(ValueError):
                workshop.edit(args)
            with self.assertRaises(ValueError):
                self.publish(doc)
        self.assertEqual(workshop.get(doc['id']), doc)

    def test_blind_multimodel_text_and_table_reports(self):
        for doc, arch, good, bad in (
            (self.seed(), 'text', LABEL['expected'], 'wrong'),
            (
                self.seed(TABLE, [COUNT]),
                'single',
                'SELECT count(*) FROM records',
                'SELECT max("数量") FROM records',
            ),
        ):
            did = self.publish(doc)['dataset']['id']
            body = dict(model_ids=['default', 'candidate'], dataset_ids=[did], architectures=[arch])
            with self.assertRaises(ValueError):
                experiments.create_batch(dict(body, architectures=['text', 'single']))
            if arch == 'text':
                for params in (
                    dict(python_tool=True),
                    dict(dataset_ids=[did, 'demo-retail']),
                    dict(architectures=['react']),
                ):
                    with self.assertRaises(ValueError):
                        experiments.create_batch({**body, **params})
            batch = experiments.create_batch(body)
            exp = s.get('experiments', batch['experiments'][0]['id'])
            ds = exp['manifest']['datasets'][0]
            self.assertEqual(exp['manifest']['tools'], [])
            for idx, model in enumerate(exp['models']):
                answer = (good, bad)[idx]
                if arch == 'single':
                    answer = json.dumps(dict(database='main', query=answer))
                with patch.object(client, 'api_call', return_value=({'content': answer}, USAGE)) as call:
                    row = engine.run_trial(exp, model, ds, ds['tasks'][0], 0, lambda trace: None)
                self.assertTrue(row['status'] == 'completed', row.get('error'))
                self.assertEqual(row['passed'], idx == 0)
                self.assertEqual(call.call_count, 1)
                sent = str(call.call_args.args[1])
                for secret in ('private-note', 'private-label', 'private-file', 'private-row', COUNT['sql']):
                    self.assertNotIn(secret, sent)
                exp['results'].append(row)
            exp.update(status='completed', stats=grading.stats(exp['results']))
            report = analysis_report.build_report([exp])
            self.assertEqual(len(report['groups'][0]['models']), 2)


class BridgeTests(unittest.TestCase):
    setUp = test_auth.LoginTests.setUp
    create = test_auth.LoginTests.create
    request = test_auth.LoginTests.request

    def test_only_issued_version_and_no_experiment_privileges(self):
        self.request('/api/scenarios', status=401)
        self.request('/api/scenarios/create', TEXT, status=401)
        cookie = self.create()
        doc = json.loads(self.request('/api/scenarios/create', TABLE, cookie)[0])
        token = json.loads(self.request('/api/scenarios/link', key(doc), cookie)[0])['token']
        headers = {'Authorization': 'Bearer ' + token, 'X-DAB-Client': ''}
        self.request('/api/state', headers=headers, status=401)
        self.request(
            '/api/scenarios/publish',
            dict(key(doc), reviewed=True),
            headers={'Authorization': 'Bearer ' + token},
            status=401,
        )
        self.request(bridge.ROUTE, status=405)
        msg = dict(jsonrpc='2.0', id=1, method='tools/call', params={'name': 'get_scenario'})
        self.request(bridge.ROUTE, msg, cookie, status=401)
        self.request(bridge.ROUTE, msg, headers={**headers, 'Origin': 'http://external.test'}, status=403)
        self.request(bridge.ROUTE, msg, headers={**headers, 'Host': 'external.test'}, status=403)
        result = self.request(bridge.ROUTE, msg, headers=headers)[0]
        for value in (token, doc['id'], 'private-row', 'private-file', '2038', '2017', 'local-fixture'):
            self.assertNotIn(value.encode(), result)
        msg['params'] = {'name': 'publish'}
        self.assertIn(b'error', self.request(bridge.ROUTE, msg, headers=headers)[0])
        msg['params'] = {'name': 'propose_questions', 'arguments': {'tasks': [dict(COUNT, expected=99)]}}
        self.assertTrue(
            json.loads(self.request(bridge.ROUTE, msg, headers=headers)[0])['result']['isError'] is False
        )
        self.request(bridge.ROUTE, msg, headers=headers, status=401)
        draft = json.loads(self.request('/api/scenarios/' + doc['id'], cookie=cookie)[0])
        self.assertEqual(draft['tasks'][0]['expected'], 2)
        self.assertNotIn('published', draft)
        self.assertFalse(s.history())
        token = json.loads(self.request('/api/scenarios/link', key(draft), cookie)[0])['token']
        self.request('/api/auth/logout', {}, cookie)
        self.request(bridge.ROUTE, msg, headers={'Authorization': 'Bearer ' + token}, status=401)

    def test_expiration_replacement_failure_and_manual_revocation(self):
        g = bridge.Grants()
        draft = workshop.create(TEXT)

        def issue():
            return g.issue(key(draft))['token']

        first = issue()
        token = issue()
        self.assertFalse(g.valid(first))
        self.assertTrue(g.valid(token))
        with patch.object(bridge.time, 'monotonic', return_value=1e20):
            self.assertFalse(g.valid(token))
        token = issue()
        g.revoke(draft['id'])
        self.assertFalse(g.valid(token))
        token = issue()
        msg = dict(
            jsonrpc='2.0',
            id=2,
            method='tools/call',
            params={'name': 'propose_questions', 'arguments': {'tasks': []}},
        )
        self.assertTrue(g.rpc(token, msg)[1]['result']['isError'])
        self.assertFalse(g.valid(token))
        token = issue()
        workshop.edit({**key(draft), 'title': '标题已变'})
        self.assertFalse(g.valid(token))
