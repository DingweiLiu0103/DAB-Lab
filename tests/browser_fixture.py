"""Start a disposable DataForge and local OpenAI-compatible fixture for browser_smoke.cjs."""

import base64
import io
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def answer_workbook():
    from openpyxl import Workbook

    book = Workbook()
    book.active.append(['文件名', '车次', '票价'])
    book.active.append(['本地-PNG.png', 'G001', 38.5])
    data = io.BytesIO()
    book.save(data)
    return base64.b64encode(data.getvalue()).decode()


def assistant_reply(body):
    """Scripted tool choices only. DSH, validation, approvals and experiments run unmocked."""
    messages = body['messages']
    assert not any(x in str(body) for x in ('private-row', 'private-file', 'local-fixture', 'setup-code.txt'))
    assert 'DeepSeek Harness' in messages[0]['content']
    tools = [t['function']['name'] for t in body.get('tools', [])]
    assert not set(tools) & {'bash', 'read_file', 'python', 'import_table', 'import_scenario', 'approve'}
    user = max(i for i, m in enumerate(messages) if m['role'] == 'user')
    prompt, context = messages[user]['content'].rsplit('\n', 1)
    ctx = json.loads(context)
    replies = [json.loads(m['content']) for m in messages[user + 1 :] if m['role'] == 'tool']
    step = len(replies)

    def call(operation, **args):
        assert operation in tools
        return {
            'tool_calls': [
                {
                    'id': f'step-{step}',
                    'type': 'function',
                    'function': {'name': operation, 'arguments': json.dumps(args, ensure_ascii=False)},
                }
            ]
        }

    if '展示对比表' in prompt:
        return {
            'content': (
                '## 工单分流对比\n\n**Reader A** 的通过率更高，Reader B 的平均响应更快。\n\n'
                '| 模型 | 通过率 | 平均耗时 | 样本量 |\n|:---|---:|---:|---:|\n'
                '| Reader A | 95% | 1.2 秒 | 20 |\n| Reader B | 90% | 0.8 秒 | 20 |\n\n'
                '> 同一份题集上，两个模型相差 1 道题。\n\n'
                '```sql\nSELECT category, COUNT(*) AS total\nFROM records\nGROUP BY category;\n```\n\n'
                '下一步可以按类别查看误判。'
            )
        }
    if '断线重连' in prompt:
        return {'content': '\n\n'.join(f'检查序号 {i}。' for i in range(1, 141))}
    if '演示滚动' in prompt:
        return {'content': '\n\n'.join(f'第 {i} 组的示例结果已就绪。' for i in range(1, 57))}
    if '安全渲染测试' in prompt:
        return {
            'content': (
                '### 输入检查\n\n1. 先看 **中文**标点。\n2. 再看行内 `x < 1` 和 $x^2$。\n\n'
                '[示例](https://example.org/) [错误协议](javascript:alert(0)) [本地](file:///example)\n\n'
                '![不要加载](https://example.invalid/pixel) ![不要加载本地图片](/api/state)\n\n'
                '<button data-action="assistant-reset">不能点击</button>\n\n'
                '```json\n{"value": "<img src=x>"}\n```\n\n检查完成。'
            )
        }
    if '兼容测试' in prompt:
        assert ctx['references'][0]['id'] == 'demo-retail'
        assert set(ctx['references'][0]) == {'name', 'id', 'kind'}
        assert not body.get('stream')
    if any(marker in prompt for marker in ('停止测试', '断流测试', '兼容测试')):
        return {'content': '完整响应'}
    if '分析实验' in prompt:
        if not replies:
            return call(
                'compare_models', experiment_id=ctx['recent_actions'][-1]['result']['experiment_ids'][0]
            )
        result = replies[0]['data']
        assert [m['pass1'] for m in result['models']] == [1, 0.5]
        if step == 1:
            return call(
                'question_outcomes',
                experiment_id=result['experiment_id'],
                model_id=result['models'][1]['model_id'],
                focus='loss',
            )
        items = replies[1]['data']['questions']
        assert len(items) == 1 and items[0]['task_id'] == 'case-02'
        assert items[0]['delta'] == -1 and items[0]['wrong'] == 1 and items[0]['errors'] == 0
        assert set(items[0]) == {
            'dataset_id',
            'task_id',
            'tags',
            'scored',
            'passed',
            'wrong',
            'errors',
            'paired',
            'delta',
        }
        return {
            'content': 'Reader A 两题都通过，Reader B 通过一题。两题只能用来验证流程，建议扩大样本后再选型。'
        }
    if '刚发布' in prompt:
        if not step:
            return call('lab_catalog')
        if step == 1:
            return call(
                'request_experiment',
                name='售后工单 · 模型对比',
                model_ids=['default', 'second'],
                dataset_id=ctx['recent_actions'][-1]['result']['dataset_id'],
            )
        assert replies[-1]['data']['status'] == 'pending'
        return {'content': '已准备 Reader A 和 Reader B 的对比实验。共 2 道题、4 次请求，请核对后启动。'}
    if '针对弱项补题' in prompt:
        assert [r['kind'] for r in ctx['references']] == ['experiment', 'model', 'model']
        assert 'case-02' in prompt and 'case-01' not in prompt
        if not step:
            return call('get_draft', draft_id=ctx['selected']['draft_id'], task_ids=['case-02'])
        data = replies[-1]['data']
        if step == 1:
            assert [q['id'] for q in data['tasks']] == ['case-02']
            return call(
                'write_questions',
                draft_id=data['draft_id'],
                version=data['version'],
                mode='append',
                tasks=[
                    dict(
                        question='包裹有破损，用户要求换货或退款。按换货优先，选择退款或换货。',
                        validator='exact',
                        expected='换货',
                        tags=['多重诉求'],
                    )
                ],
            )
        if step == 2:
            assert data['task_count'] == 3
            return call('request_publish', draft_id=data['draft_id'], version=data['version'])
        assert data['status'] == 'pending'
        return {'content': '已追加 1 题，请检查题目和答案。'}
    if ctx['selected']:
        if not step:
            return call('get_draft', draft_id=ctx['selected']['draft_id'])
        info = replies[0]['data']
        if step == 1 and info['kind'] == 'table' and not info['tasks']:
            assert 'amount' in info['schema']
            return call(
                'write_questions',
                draft_id=info['draft_id'],
                version=info['version'],
                mode='replace',
                tasks=[{'question': '全部记录有多少行？', 'sql': 'SELECT COUNT(*) FROM records'}],
            )
        return {'content': '已检查所选资料。'}
    if step == 0:
        return call('create_draft', kind='text', title='售后工单分流', brief='根据业务规则选择退款或换货。')
    data = replies[-1]['data']
    if step == 1:
        return call(
            'write_questions',
            draft_id=data['draft_id'],
            version=data['version'],
            mode='replace',
            tasks=[
                dict(
                    question='客户说“钱还没退到账”。在退款、换货中选择一项。',
                    validator='exact',
                    expected='退款',
                ),
                dict(
                    question='同时申请退款和换货时，按换货优先处理。请选择退款或换货。',
                    validator='exact',
                    expected='换货',
                ),
            ],
        )
    if step == 2:
        return call('request_publish', draft_id=data['draft_id'], version=data['version'])
    assert data['status'] == 'pending'
    return {'content': '已生成 2 道工单分类题，分别覆盖单一诉求和多重诉求。请核对答案，确认后即可对比模型。'}


def assistant_stream(handler, body):
    """OpenAI-compatible fragmented SSE, sent without external model traffic."""
    assert body['stream_options']['include_usage']
    latest = next(m['content'] for m in reversed(body['messages']) if m['role'] == 'user')
    if '拒绝流式参数' in latest:
        handler.server.declined += 1
        handler.send_error(422)
        return
    if '断线重连' in latest:
        handler.server.reconnected += 1
    message = assistant_reply(body)
    handler.send_response(200)
    handler.send_header('Content-Type', 'text/event-stream')
    handler.end_headers()

    def emit(delta, reason=None):
        payload = {'choices': [{'index': 0, 'delta': delta, 'finish_reason': reason}]}
        handler.wfile.write(('data: ' + json.dumps(payload, ensure_ascii=False) + '\r\n\r\n').encode())
        handler.wfile.flush()

    try:
        emit({'role': 'assistant', 'reasoning_content': 'fixture-hidden-reasoning'})
        emit({'content': '<thi'})
        emit({'content': 'nk>private-thinking</thi'})
        emit({'content': 'nk>'})
        detailed = any(marker in latest for marker in ('展示对比表', '演示滚动', '断线重连'))
        if '停止测试' in latest:
            emit({'content': '这是保留的部分回复'})
            for _ in range(75):
                time.sleep(0.06)
                emit({'content': '。'})
        if '断流测试' in latest:
            emit({'content': '只收到半段'})
            return
        content = message.get('content', '')
        if detailed:
            for i in range(0, len(content), 19):
                emit({'content': content[i : i + 19]})
                time.sleep(0.085)
        elif content:
            emit({'content': content})
        for index, call in enumerate(message.get('tool_calls', [])):
            name, args = call['function']['name'], call['function']['arguments']
            emit({'tool_calls': [dict(index=index, id=call['id'], function=dict(name=name, arguments=''))]})
            emit({'tool_calls': [dict(index=index, function=dict(arguments=args[:6]))]})
            emit({'tool_calls': [dict(index=index, function=dict(arguments=args[6:]))]})
        interrupted = '测试已保存的工单中断恢复' in latest and any(
            c['function']['name'] == 'request_publish' for c in message.get('tool_calls', [])
        )
        emit({}, 'length' if interrupted else 'tool_calls' if 'tool_calls' in message else 'stop')
        handler.wfile.write(
            b'data: {"choices":[],"usage":{"prompt_tokens":15,"completion_tokens":20}}\n\ndata: [DONE]\n\n'
        )
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
        pass


class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path != '/v1/chat/completions' or self.headers.get('Authorization') != 'Bearer local-fixture':
            self.send_error(400)
            return
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        content = body['messages'][1 if not body.get('stream') else 0]['content']
        self.server.calls += 1
        if body.get('stream') and 'DATAFORGE_ASSISTANT' in body['messages'][0]['content']:
            return assistant_stream(self, body)
        if body.get('stream'):
            tokens = len(content.splitlines()[0].split()) - 1 + 24
            events = [
                {'choices': [{'delta': {'content': 'x'}}]},
                {'choices': [{'delta': {'content': 'y'}, 'finish_reason': 'stop'}]},
                {'usage': {'prompt_tokens': tokens, 'completion_tokens': 2}, 'choices': []},
            ]
            raw = ''.join('data: ' + json.dumps(e) + '\n\n' for e in events) + 'data: [DONE]\n\n'
            mime = 'text/event-stream'
            time.sleep(0.04)
        else:
            system = body['messages'][0]['content']
            assistant = isinstance(system, str) and 'DATAFORGE_ASSISTANT' in system
            if assistant:
                message = assistant_reply(body)
            elif isinstance(system, str) and system.startswith('DAB_SCENARIO_AUTHOR'):
                request = json.loads(content)
                assert 'private-file' not in content and 'private-row' not in content
                if request['instruction'] == '先问清规则':
                    proposal = {'clarify': '退款和同时催货时，哪一类优先？'}
                elif request['kind'] == 'text':
                    tasks = [
                        {
                            'question': '将“钱还没退到账”归为退款、换货、物流或其他。只返回分类。',
                            'expected': '退款',
                            'tags': ['意图分类'],
                        },
                        {
                            'question': '顾客申请换货，同时催配送，换货优先。从退款、换货、物流、其他中选一项。',
                            'expected': '换货',
                            'tags': ['意图分类', '优先级'],
                        },
                    ]
                    proposal = {'tasks': tasks, 'message': '已覆盖单一诉求和多重诉求。请核对标签优先级。'}
                else:
                    proposal = {
                        'tasks': [
                            {
                                'question': '表内记录了多少笔订单？',
                                'sql': 'SELECT COUNT(*) FROM records',
                                'tags': ['统计'],
                            },
                            {
                                'question': '全部订单的金额总和是多少元？',
                                'sql': 'SELECT sum("金额") FROM records',
                                'tags': ['聚合'],
                            },
                        ],
                        'message': '两道题都按全部订单计算。',
                    }
                    if request.get('synthesize'):
                        proposal['data'] = {
                            'columns': ['门店', '金额'],
                            'rows': [['虚构店' + str(i), 20 * i] for i in range(5)],
                        }
                text = json.dumps(proposal)
            elif isinstance(system, str) and system.startswith('DAB_TEXT_V1'):
                assert 'private-note' not in content
                text = '换货' if '优先' in content and body['model'] == 'reader-a' else '退款'
            elif isinstance(content, list):
                if any(s in content[0]['text'] for s in ['000048', '1123.50', '本地-PDF']):
                    self.send_error(400)
                    return
                changed = '核对号码' in content[0]['text']
                text = json.dumps(
                    {
                        '票号': '000048' if changed else '48',
                        '日期': '2024-02-29',
                        '总额': '1123.50' if not changed or len(content) == 3 else '1.00',
                    }
                )
            else:
                sql = "SELECT SUM(amount) FROM orders WHERE status='paid'"
                if body['model'] == 'reader-b':
                    sql = 'SELECT SUM(amount) FROM orders'
                database = content.split('Database names: ', 1)[1].splitlines()[0].split(', ')[0]
                if database == 'main' and 'records (' in content:
                    assert 'private-row' not in content and 'SELECT COUNT(*) FROM records' not in content
                    sql = 'SELECT COUNT(*) FROM records'
                    if '金额总和' in content and body['model'] == 'reader-a':
                        sql = 'SELECT SUM("金额") FROM records'
                elif database != 'retail':
                    sql = 'SELECT 1'
                text = json.dumps({'query': sql, 'database': database})
            raw = json.dumps(
                {
                    'choices': [
                        {'message': message if assistant else {'role': 'assistant', 'content': text}}
                    ],
                    'usage': {'prompt_tokens': 15, 'completion_tokens': 20},
                }
            )
            mime = 'application/json'
        data = raw.encode()
        self.send_response(200)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    data = os.environ.get('DATAFORGE_TEST_FILES')
    first_run = os.environ.get('DATAFORGE_TEST_FIRST_RUN') == '1'
    for var in tuple(os.environ):
        if var.startswith(('DATAFORGE_', 'DAB_')):
            os.environ.pop(var)
    with tempfile.TemporaryDirectory() as folder, ThreadingHTTPServer(('127.0.0.1', 0), Model) as model:
        os.environ['DATAFORGE_DATA_DIR'] = folder
        if not first_run:
            os.environ['DATAFORGE_API_KEY'] = 'local-fixture'
        if data:
            os.environ['DATAFORGE_OFFICIAL_DATA_DIR'] = str(Path(data).resolve())
        from dataforge import storage
        from dataforge.datasets import official_dab
        from dataforge.evaluation import engine
        from dataforge.reports import demo
        from dataforge.web import server
        from tests.test_invoice_import import sample

        # Exercising the installer in this fixture never fetches a missing database.
        official_dab._urls = lambda entry: []
        storage.seed()
        preview = Path(folder) / 'demo.html'
        preview.write_text(demo.standalone(), encoding='utf-8')
        model.calls = model.declined = model.reconnected = 0
        url = f'http://127.0.0.1:{model.server_port}/v1'
        reader = storage.patch('models', 'default', dict(name='Reader A', model='reader-a', base_url=url))
        if not first_run:
            storage.put('models', dict(reader, id='second', name='Reader B', model='reader-b'))
        with server.Server(('127.0.0.1', 0), server.Handler) as app:
            for http in (model, app):
                threading.Thread(target=http.serve_forever, args=(0.05,), daemon=True).start()
            engine.start_worker()
            print(
                json.dumps(
                    dict(
                        port=app.server_port,
                        code=app.accounts.code.read_text().strip(),
                        ocr=sample(),
                        answer_book=answer_workbook(),
                        preview=preview.as_uri(),
                    )
                ),
                flush=True,
            )
            sys.stdin.readline()
            app.shutdown()
            model.shutdown()
            verified = 0
            if data:
                from dataforge.reports import offline_report, verify_report

                for run in storage.history():
                    if run.get('grading_kind') == 'official-dab' and run['status'] == 'completed':
                        prefix = Path(folder) / 'test-report'
                        doc = offline_report.export(run['batch_id'], prefix, Path(folder))
                        assert doc['groups'][0]['question_scope']['key'] == 'starter'
                        verified += verify_report.verify(json.loads(prefix.with_suffix('.json').read_bytes()))
            stats = dict(requests=model.calls, verified=verified)
            if model.declined or model.reconnected:
                stats.update(declined=model.declined, reconnected=model.reconnected)
            print(json.dumps(stats), flush=True)


if __name__ == '__main__':
    main()
