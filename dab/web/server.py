"""DAB Lab: unified workspace on loopback or behind an explicit HTTPS reverse proxy."""

import argparse
import csv
import getpass
import io
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from dab import etl
from dab import storage as s
from dab.agents import transport, workspace
from dab.datasets import catalog, databases, invoice, official_dab
from dab.datasets.catalog import public_dataset
from dab.evaluation import engine, python_runtime
from dab.evaluation.experiments import (
    cancel,
    create_batch,
    create_benchmark,
    create_experiment,
    delete_experiments,
    public_experiment,
    resume,
    unique_ids,
)
from dab.models import benchmark, connections, providers
from dab.reports import analysis_report, demo, history_report, retest, summary_report, trials
from dab.scenarios import agent, bridge, exchange, verification, workshop
from dab.training import assessments, checks, queue
from dab.training.catalog import public_catalog

from . import assets, auth, operations


def state():
    official = catalog.status()
    datasets = s.all_of('datasets')
    warning = s.fixed_invoice_warning(any(d['id'] == invoice.DATASET for d in datasets))
    experiments = s.history()
    return {
        'models': [dict(s.public_model(m), snapshot_id=s.digest(m)) for m in s.all_of('models')],
        'invoice_warning': warning,
        'datasets': [
            public_dataset(d)
            for d in datasets
            if d['id'] != 'invoice-zh-v1' and not (warning and d['id'] == invoice.DATASET)
        ],
        'recent_dataset_ids': s.recent_dataset_ids(experiments, datasets),
        'experiments': [public_experiment(e) for e in experiments],
        'protocol': engine.PROTOCOL,
        'official_dab': official,
        'capabilities': {
            'providers': providers.CATALOG,
            'max_concurrency': engine.MAX_CONCURRENCY,
            'ocr_prompt': invoice.default_prompt(),
            'ocr_type_rule': invoice.TYPE_RULE,
            'ocr_prompt_limit': invoice.PROMPT_LIMIT,
            'thinking_levels': True,
            'thinking': True,
            'python': python_runtime.AVAILABLE,
            'python_runtime': python_runtime.RUNTIME,
            'official_validator': bool(official.get('datasets')),
            'official_validator_scope': [
                d['name'] + '/' + q for d in official.get('datasets', []) for q in d['task_ids']
            ],
            'databases': ['sqlite', 'duckdb', 'postgres', 'mongodb'],
        },
    }


def https_origin(key):
    origin = os.getenv(key, '')
    if origin and not (
        re.fullmatch(r'https://[a-z0-9][a-z0-9.-]*(?::[1-9][0-9]{0,4})?', origin)
        and (urlparse(origin).port or 443) <= 65535
        and os.getenv('DAB_TRAINING_DIR')
    ):
        raise ValueError('请配置训练目录及单个 HTTPS 来源，例如 https://train.example.org')
    return origin


class Server(ThreadingHTTPServer):
    def __init__(self, address, handler):
        self.training_origin = https_origin('DAB_TRAINING_ORIGIN')
        self.platform_origin = https_origin('DAB_PLATFORM_ORIGIN')
        if self.training_origin and self.platform_origin:
            raise ValueError('只能配置一个 HTTPS 入口，请检查 DAB_PLATFORM_ORIGIN 和 DAB_TRAINING_ORIGIN')
        self.training = queue.configured()
        super().__init__(address, handler)
        self.accounts = auth.Accounts(s.DATA, self.server_port)
        self.operations = operations.Bridge()
        self.etl = etl.configured(self.training) if not self.training_origin else None
        self.scenario_grants = bridge.Grants()
        self.agents = workspace.Hub(self.accounts)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(
        self,
        code,
        payload,
        ctype='application/json; charset=utf-8',
        filename=None,
        cookie=None,
        retry_after=0,
    ):
        data = (
            json.dumps(payload, ensure_ascii=False, default=str).encode()
            if not isinstance(payload, bytes)
            else payload
        )
        self.send_response(code)
        if code == 405:
            self.send_header('Allow', 'POST')
        if retry_after:
            self.send_header('Retry-After', str(retry_after))
        if cookie:
            self.send_header('Set-Cookie', cookie)
        self.send_header('Content-Length', str(len(data)))
        self.common_headers(ctype)
        if filename:
            self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        try:
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # A tab can close while polling. Do not attempt a second response on a dead socket.
            self.close_connection = True

    def common_headers(self, ctype):
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        terminal = self.path == '/ops/terminal.html' and ctype.startswith('text/html')
        self.send_header('X-Frame-Options', 'SAMEORIGIN' if terminal else 'DENY')
        self.send_header('Content-Type', ctype)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header(
            'Content-Security-Policy',
            "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'"
            if terminal
            else "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        )

    def allowed(self, write=False):
        host = self.headers.get('Host', '')
        local = host in (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}')
        if len(self.headers.get_all('Host', [])) != 1 or len(self.headers.get_all('Origin', [])) > 1:
            return False
        origin = self.headers.get('Origin')
        public = self.server.training_origin or self.server.platform_origin
        if public:
            path = urlparse(self.path).path
            if local and path == '/healthz' and not write and origin is None:
                return True
            if 'https://' + host != public or ((write or origin is not None) and origin != public):
                return False
            if path in (transport.MCP, bridge.ROUTE) or path.startswith(transport.REST):
                return False
            # Keep existing training-only deployments restricted, even after an upgrade.
            if self.server.training_origin and not (
                path
                in (
                    '/',
                    '/training',
                    '/login.js',
                    '/retry.js',
                    '/app.js',
                    '/reports.js',
                    '/logo.png',
                    '/style.css',
                    '/api/training',
                    '/api/workspace',
                )
                or path.startswith(('/api/auth/', '/api/training/'))
            ):
                return False
        elif not local or (origin is not None and origin != 'http://' + host):
            return False
        if write and self.headers.get('Sec-Fetch-Site', 'same-origin') != 'same-origin':
            return False
        if write and (
            self.headers.get('X-DAB-Client') != 'web' or self.headers.get_content_type() != 'application/json'
        ):
            return False
        return True

    def do_GET(self):
        if not self.allowed():
            return self.send(403, {'error': '请通过工作台指定的地址同源访问'})
        path = urlparse(self.path).path
        try:
            if path == transport.MCP or path.startswith(transport.REST):
                return transport.handle(self)
            if path == bridge.ROUTE:
                return self.send(405, {'error': '请使用 POST'})
            if path == '/healthz':
                return self.send(200, {'status': 'ok'})
            accounts = self.server.accounts
            if path == '/training':
                self.send_response(302)
                self.send_header('Location', '/#training')
                self.send_header('Content-Length', '0')
                self.common_headers('text/plain')
                self.end_headers()
                return
            if path == "/":
                logged_in = accounts.session(self.headers.get("Cookie"))
                return self.send(200, *assets.read_asset("index.html" if logged_in else "login.html"))
            if path == '/demo':
                return self.send(200, *assets.read_asset('demo.html'))
            if path == '/demo/report.json':
                return self.send(200, demo.example())
            if path in assets.PUBLIC:
                return self.send(200, *assets.read_asset(assets.PUBLIC[path]))
            user, admin = accounts.principal(self.headers.get('Cookie'))
            if path == '/api/auth/status':
                setup = accounts.needs_setup()
                action = 'setup' if setup else 'password' if user else 'login'
                return self.send(
                    200,
                    {
                        'setup': setup,
                        'training_only': bool(self.server.training_origin),
                        **({'container': True} if getattr(self.server, 'container', False) else {}),
                        'username': user,
                        'min_password': auth.MIN_PASSWORD,
                        'retry_after': accounts.retry_after(action),
                    },
                )
            if not user:
                return self.send(401, {'error': '请先登录。'})
            scope = '' if admin else user
            full_access = admin and not self.server.training_origin
            if path in operations.ASSETS and full_access and self.server.operations.path:
                return self.send(200, *operations.asset(path))
            if path == '/api/workspace' or (path == '/api/state' and full_access):
                owner = accounts.key(self.headers.get('Cookie'))
                return self.send(
                    200,
                    {
                        **(state() if full_access else dict(models=[], datasets=[], experiments=[])),
                        'username': user,
                        'admin': admin,
                        'can_evaluate': full_access,
                        'ops_enabled': bool(full_access and self.server.operations.path),
                        'training_enabled': bool(self.server.training),
                        'agent_pending': self.server.agents.pending(owner) if full_access else 0,
                        'agent_busy': self.server.agents.busy(owner) if full_access else False,
                    },
                )
            if path == '/api/training/catalog':
                return self.send(200, public_catalog())
            match = re.fullmatch(r'/api/training/datasets/([a-f0-9]{32})/csv', path)
            if match and self.server.training:
                return self.send(
                    200,
                    self.server.training.prepared_csv(match[1], scope),
                    'text/csv; charset=utf-8',
                    f'dab-prepared-{match[1]}.csv',
                )
            if path == '/api/training/assessments' and self.server.training:
                return self.send(200, assessments.listing(self.server.training, scope))
            match = re.fullmatch(r'/api/training/assessments/([a-f0-9]{32})', path)
            if match and self.server.training:
                return self.send(200, assessments.read(self.server.training, match[1], scope))
            match = re.fullmatch(r'/api/training/checks/([a-f0-9]{32})', path)
            if match and self.server.training:
                return self.send(200, checks.get(self.server.training, match[1], scope))
            match = re.fullmatch(r'/api/training/compare/([a-f0-9]{32})/([a-f0-9]{32})', path)
            if match and self.server.training:
                return self.send(200, self.server.training.compare(match[1], match[2], scope))
            match = re.fullmatch(r'/api/training/submissions/([a-f0-9]{32})', path)
            if match and self.server.training:
                return self.send(200, self.server.training.submission(match[1], scope))
            match = re.fullmatch(r'/api/training(?:/([a-f0-9]{32}))?', path)
            if match:
                training = self.server.training
                result = (
                    training.state(scope, match[1])
                    if training
                    else {'worker': None, 'jobs': [], 'datasets': []}
                )
                return self.send(
                    200,
                    dict(
                        result,
                        enabled=bool(training),
                        username=user,
                        training_only=not full_access,
                    ),
                )
            match = re.fullmatch(r'/api/training/([a-f0-9]{32})/model', path)
            if match and self.server.training:
                artifact, filename = self.server.training.artifact(match[1], scope, download=True)
                return self.send(
                    200,
                    artifact,
                    'application/octet-stream',
                    filename,
                )
            if not full_access:
                return self.send(403, {'error': '当前账号或入口仅允许访问训练功能'})
            if path == '/api/etl':
                offset = parse_qs(urlparse(self.path).query).get('offset', ['0'])[0]
                if not re.fullmatch('[0-9]{1,9}', offset):
                    raise ValueError('无效的批次页码')
                return self.send(200, self.server.etl.status(int(offset)))
            if path == '/api/users':
                return self.send(200, accounts.users())
            if path.startswith('/api/agents/events/'):
                return transport.events(
                    self, accounts.key(self.headers.get('Cookie')), path.removeprefix('/api/agents/events/')
                )
            if path == '/api/agents':
                return self.send(200, self.server.agents.state(accounts.key(self.headers.get('Cookie'))))
            parts = path.strip('/').split('/')
            if len(parts) == 3 and parts[:2] == ['api', 'submissions']:
                receipt = s.get('submissions', parts[2], missing_ok=True)
                if not receipt:
                    return self.send(200, {'experiment_ids': []})
                ids = [
                    ident
                    for ident in receipt['experiment_ids']
                    if s.get('experiments', ident, detail=False, missing_ok=True)
                ]
                return self.send(200, {'id': receipt['id'], 'experiment_ids': ids})
            if path == '/api/scenarios':
                return self.send(200, workshop.summaries())
            if len(parts) == 3 and parts[:2] == ['api', 'scenarios']:
                return self.send(200, workshop.get(parts[2]))
            if len(parts) == 3 and parts[:2] == ['api', 'invoices']:
                return self.send(200, invoice.image(parts[2]), 'image/png')
            if len(parts) == 3 and parts[:2] == ['api', 'datasets']:
                return self.send(200, public_dataset(s.get('datasets', parts[2]), True))
            if len(parts) >= 3 and parts[:2] == ['api', 'experiments']:
                if len(parts) == 4 and parts[3] == 'progress':
                    query = parse_qs(urlparse(self.path).query, max_num_fields=4)
                    seen = query.get('seen', [None])[0]
                    if seen is not None:
                        if not re.fullmatch(r'[0-9]{1,10}', seen):
                            raise ValueError('无效的结果位置')
                        seen = int(seen)
                    return self.send(200, trials.progress(parts[2], seen, query.get('logs') == ['1']))
                if len(parts) == 4 and parts[3] == 'snapshot':
                    exp = s.get('experiments', parts[2], detail=False)
                    snapshot = public_experiment(exp, True)
                    for key in ('results', 'live_trace', 'live_trials', 'current', 'performance'):
                        snapshot.pop(key, None)
                    return self.send(200, snapshot)
                exp = s.get('experiments', parts[2])
                if len(parts) == 3:
                    return self.send(200, public_experiment(exp, True))
                if parts[3] == 'compare':
                    if exp.get('grading_kind') == 'benchmark':
                        return self.send(200, {})
                    return self.send(200, engine.compare(exp))
                if parts[3] == 'export':
                    return self.send(
                        200,
                        json.dumps(
                            public_experiment(exp, True), ensure_ascii=False, indent=2, default=str
                        ).encode(),
                        filename='experiment-' + exp['id'] + '.json',
                    )
                if parts[3] == 'csv':
                    out = io.StringIO()
                    if exp.get('grading_kind') == 'benchmark':
                        writer = csv.writer(out)
                        unit = '字符' if exp['config'].get('characters') else 'Token'
                        columns = [
                            '输入' + unit,
                            '输出上限 Token',
                            '并发数',
                            '实际峰值',
                            '计划请求数',
                            '成功',
                            '失败',
                            '单请求平均耗时（秒）',
                            '总耗时（秒）',
                            '平均首 Token 延迟（秒）',
                            '平均单请求输出（Token/秒）',
                            '成功请求/秒',
                            '总输出（Token/秒）',
                            '累计输出 Token',
                            '平均输出 Token',
                            '失败原因',
                            '成功率（%）',
                            '耗时 P50（秒）',
                            '耗时 P95（秒）',
                            '耗时 P99（秒）',
                            '首 Token P50（秒）',
                            '首 Token P95（秒）',
                            '首 Token P99（秒）',
                            '档位状态',
                        ]
                        writer.writerow([*columns, *benchmark.USAGE_FIELDS.values()])
                        levels = {r.get('stage', i): r for i, r in enumerate(exp['results'], 1)}
                        for usage in benchmark.request_usage(exp):
                            amounts = [
                                usage[k] if usage[k] is not None else '未知' for k in benchmark.USAGE_FIELDS
                            ]
                            row = levels.get(usage['stage'])
                            if row is None:
                                writer.writerow(
                                    [
                                        usage['target'],
                                        exp['config']['max_tokens'],
                                        usage['concurrency'],
                                        *([''] * (len(columns) - 4)),
                                        '未完成',
                                        *amounts,
                                    ]
                                )
                                continue
                            stage = benchmark.with_distribution(row)
                            writer.writerow(
                                [
                                    stage['target'],
                                    exp['config']['max_tokens'],
                                    stage['concurrency'],
                                    stage.get('peak'),
                                    stage['total'],
                                    stage['success'],
                                    stage['failed'],
                                    round(stage['mean_ms'] / 1000, 7)
                                    if stage.get('mean_ms') is not None
                                    else '',
                                    stage['seconds'],
                                    round(stage['mean_ttft_ms'] / 1000, 7)
                                    if stage.get('mean_ttft_ms') is not None
                                    else '',
                                    stage.get('mean_request_tps'),
                                    stage.get('rps'),
                                    stage.get('output_tps'),
                                    stage.get('output_tokens'),
                                    round(stage['output_tokens'] / stage['success'], 4)
                                    if stage.get('output_tokens') is not None and stage['success']
                                    else '',
                                    json.dumps(stage['errors'], ensure_ascii=False)
                                    if stage.get('errors')
                                    else '',
                                    round(stage['success_rate'] * 100, 5)
                                    if stage['success_rate'] is not None
                                    else '',
                                    *(
                                        round(stage[k] / 1000, 7) if stage[k] is not None else ''
                                        for k in (
                                            'p50_ms',
                                            'p95_ms',
                                            'p99_ms',
                                            'p50_ttft_ms',
                                            'p95_ttft_ms',
                                            'p99_ttft_ms',
                                        )
                                    ),
                                    stage['status'],
                                    *amounts,
                                ]
                            )
                        return self.send(
                            200,
                            out.getvalue().encode('utf-8-sig'),
                            'text/csv; charset=utf-8',
                            'benchmark-' + exp['id'] + '.csv',
                        )
                    fields = [
                        'model_id',
                        'model_name',
                        'model_version',
                        'thinking_mode',
                        'thinking_api',
                        'thinking_level',
                        'thinking_param',
                        'reasoning_tokens',
                        'reasoning_detected',
                        'dataset_name',
                        'task_id',
                        'tags',
                        'repeat',
                        'status',
                        'passed',
                        'official_passed',
                        'strict_passed',
                        'grading_kind',
                        'validation_error',
                        'answer',
                        'seconds',
                        'tokens',
                        'usage_known',
                        'cost',
                        'tool_calls',
                        'tool_errors',
                        'error',
                    ]
                    writer = csv.DictWriter(out, fieldnames=fields, extrasaction='ignore')
                    writer.writeheader()
                    for row in exp['results']:
                        row = {
                            k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
                            for k, v in row.items()
                        }
                        row = {
                            k: (
                                "'" + v
                                if isinstance(v, str) and v.startswith(('=', '+', '-', '@', '\t', '\r'))
                                else v
                            )
                            for k, v in row.items()
                        }
                        writer.writerow(row)
                    return self.send(
                        200,
                        out.getvalue().encode('utf-8-sig'),
                        'text/csv; charset=utf-8',
                        'results-' + exp['id'] + '.csv',
                    )
            self.send(404, {'error': '页面不存在'})
        except ValueError as e:
            self.send(400, {'error': str(e)})
        except Exception:
            self.send(500, {'error': '服务处理失败，请检查配置'})

    def do_POST(self):
        path = urlparse(self.path).path
        if (self.server.training_origin or self.server.platform_origin) and not self.allowed(True):
            return self.send(403, {'error': '请通过平台指定的地址同源访问'})
        if path == transport.MCP or path.startswith(transport.REST):
            return transport.handle(self)
        if path == bridge.ROUTE:
            return bridge.handle(self)
        if not self.allowed(True):
            return self.send(403, {'error': '仅允许本机同源请求'})
        try:
            accounts = self.server.accounts
            header = self.headers.get('Cookie')
            user, admin = accounts.principal(header)
            if (
                path
                not in (
                    '/api/auth/login',
                    '/api/auth/setup',
                    '/api/auth/logout',
                )
                and not user
            ):
                return self.send(401, {'error': '请先登录。'})
            if (
                user
                and not admin
                and not (
                    path.startswith('/api/auth/')
                    or path
                    in (
                        '/api/training',
                        '/api/training/cancel',
                        '/api/training/checks',
                        '/api/training/workbench',
                        '/api/training/prepared',
                        '/api/training/evaluate',
                        '/api/training/assessments',
                        '/api/training/remove-assessment',
                        '/api/training/threshold',
                        '/api/training/delete',
                        '/api/training/datasets',
                        '/api/training/remove-dataset',
                    )
                )
            ):
                return self.send(403, {'error': '需要管理员权限'})
            size = int(self.headers.get('Content-Length', '0'))
            if (path.startswith(('/api/auth/', '/api/users/')) or path == '/api/etl') and size > 4096:
                return self.send(413, {'error': '请求过大。'})
            limit = {
                '/api/operations': operations.LIMIT,
                '/api/scenarios/create': 6_000_000,
                '/api/scenarios/edit': 4_000_000,
                '/api/agents/revise': 4_000_000,
                '/api/scenarios/restore': 10_000_000,
                '/api/invoices/import': 48_000_000,
                '/api/training': 23_000_000,
                '/api/training/checks': 23_000_000,
                '/api/training/workbench': 23_000_000,
                '/api/training/prepared': 4096,
                '/api/training/evaluate': 23_000_000,
                '/api/training/datasets': 23_000_000,
                '/api/invoices/labels': 3_000_000,
            }.get(path, 2_000_000)
            if size < 1 or size > limit:
                raise ValueError(f'请求大小必须在 1 B–{limit // 1_000_000} MB 之间')
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError('请求需要 JSON 对象')
            if path == '/api/etl':
                if not self.headers.get('Origin') or self.server.training_origin or not admin:
                    return self.send(403, {'error': '需要管理员同源浏览器会话'})

                def authorize_etl():
                    if accounts.principal(header) != (user, True):
                        raise auth.Denied(403, '管理员会话已失效，请重新登录并同步原批次')

                result = self.server.etl.dispatch(body, user, authorize_etl)
                authorize_etl()
                return self.send(200, result)
            if path == '/api/operations':
                if not self.headers.get('Origin') or self.server.training_origin:
                    return self.send(403, {'error': '需要管理员同源浏览器会话'})
                return self.send(200, self.server.operations.dispatch(accounts, header, body))
            if path in ('/api/users/create', '/api/users/active'):
                return self.send(200, accounts.manage(path.rsplit('/', 1)[1], body))
            if path in (
                '/api/training',
                '/api/training/cancel',
                '/api/training/checks',
                '/api/training/workbench',
                '/api/training/prepared',
                '/api/training/evaluate',
                '/api/training/assessments',
                '/api/training/remove-assessment',
                '/api/training/threshold',
                '/api/training/delete',
                '/api/training/datasets',
                '/api/training/remove-dataset',
                '/api/training/schedule',
            ):
                training = self.server.training
                scope = '' if admin else user
                if not training:
                    return self.send(503, {'error': '未启用训练服务'})
                if path == '/api/training':
                    return self.send(202, training.submit(body, scope))
                if path == '/api/training/checks':
                    return self.send(202, training.preview(body, scope))
                if path == '/api/training/workbench':
                    return self.send(202, training.workbench(body, scope))
                if path == '/api/training/prepared':
                    return self.send(201, training.save_prepared(body, scope))
                if path == '/api/training/threshold':
                    return self.send(200, assessments.lock(training, body, scope))
                if path in ('/api/training/assessments', '/api/training/remove-assessment'):
                    if set(body) != {'id'} or not isinstance(body['id'], str):
                        raise ValueError('请选择测试报告')
                    operation = assessments.save if path.endswith('/assessments') else assessments.remove
                    return self.send(200, operation(training, body['id'], scope))
                if path == '/api/training/evaluate':
                    return self.send(202, training.evaluate(body, scope))
                if path == '/api/training/datasets':
                    return self.send(201, training.save_dataset(body, scope))
                if path == '/api/training/schedule':
                    return self.send(200, training.schedule(body))
                return self.send(200, training.change(body.get('id'), path.rsplit('/', 1)[1], scope))
            if path == '/api/auth/logout':
                if admin:
                    self.server.scenario_grants.clear()
                    self.server.agents.clear(accounts.key(header))
                key = accounts.key(header)
                accounts.logout(header)
                self.server.operations.revoke(key)
                return self.send(200, {'ok': True}, cookie=accounts.cookie())
            if path == '/api/auth/touch':
                if not accounts.session(header, touch=True):
                    return self.send(401, {'error': '登录已过期。'})
                return self.send(200, {'ok': True})
            if path in ('/api/auth/setup', '/api/auth/login', '/api/auth/password'):
                cookie = accounts.authenticate(path.split('/')[-1], body, header)
                if admin:
                    self.server.operations.revoke(
                        accounts.key(header), user if path == '/api/auth/password' else ''
                    )
                if path == '/api/auth/password' and admin:
                    self.server.scenario_grants.clear()
                    self.server.agents.clear()
                return self.send(200, {'ok': True}, cookie=cookie)
            if path.startswith('/api/agents/'):
                result = transport.web(self.server.agents, accounts.key(header), path, body)
                return self.send(202 if path == '/api/agents/chat' else 200, result)
            if path.startswith('/api/scenarios/'):
                handlers = {
                    '/api/scenarios/create': workshop.create,
                    '/api/scenarios/example': exchange.example,
                    '/api/scenarios/package': exchange.package,
                    '/api/scenarios/restore': exchange.restore,
                    '/api/scenarios/copy': exchange.duplicate,
                    '/api/scenarios/edit': workshop.edit,
                    '/api/scenarios/publish': workshop.publish,
                    '/api/scenarios/verify': verification.verify,
                    '/api/scenarios/preview': agent.preview,
                    '/api/scenarios/generate': agent.generate,
                    '/api/scenarios/link': self.server.scenario_grants.issue,
                    '/api/scenarios/unlink': lambda b: self.server.scenario_grants.revoke(
                        workshop.get(b.get('id'))['id']
                    ),
                }
                if path in handlers:
                    return self.send(200, handlers[path](body))
            if path == '/api/models':
                return self.send(200, connections.configure(body))
            if path == '/api/models/list':
                return self.send(200, connections.configure(body, list_only=True))
            if path == '/api/models/test':
                return self.send(200, connections.probe(body['id']))
            if path == '/api/models/benchmark':
                if body.get('action') != 'start':
                    raise ValueError('请刷新页面，前往实验记录查看或取消并发测试')
                return self.send(201, create_benchmark(body))
            if path in ('/api/invoices/labels', '/api/invoices/template'):
                from dab.datasets import invoice_labels

                handler = invoice_labels.read if path.endswith('/labels') else invoice_labels.template
                return self.send(200, handler(body))
            if path in ('/api/invoices/import', '/api/invoices/revise'):
                from dab.datasets import custom_invoices

                handler = custom_invoices.revise if path.endswith('/revise') else custom_invoices.create
                return self.send(201, public_dataset(handler(body)))
            if path == '/api/datasets/import':
                return self.send(200, catalog.import_json(body))
            if path == '/api/datasets/dab':
                return self.send(200, catalog.import_directory(body))
            if path == '/api/datasets/answers':
                return self.send(200, catalog.save_answers(body))
            if path == '/api/datasets/official':
                if body:
                    return self.send(202, catalog.install(body))
                ds = official_dab.prepare(progress=lambda message: None)
                return self.send(200, public_dataset(ds))
            if path == '/api/datasets/check':
                ds = s.get('datasets', body['id'])
                return self.send(200, databases.schema(ds['databases']))
            if path == '/api/experiments':
                return self.send(201, create_experiment(body))
            if path == '/api/batches':
                return self.send(201, create_batch(body))
            if path == '/api/batches/cancel':
                return self.send(200, cancel(body['id'], batch=True))
            if path == '/api/experiments/delete':
                return self.send(200, delete_experiments(body['ids']))
            if path == '/api/experiments/cancel':
                return self.send(200, cancel(body['id']))
            if path == '/api/experiments/resume':
                return self.send(200, resume(body['id']))
            if path == '/api/reports/trial':
                return self.send(200, trials.read(body))
            if path in ('/api/reports', '/api/reports/history', '/api/reports/share'):
                ids = unique_ids(body.get('experiment_ids'), '实验')
                exps = [public_experiment(s.get('experiments', i), True) for i in ids]
                if any(e.get('grading_kind') == 'benchmark' for e in exps):
                    raise ValueError('请从实验记录打开并发测试报告')
                if path == '/api/reports/history':
                    return self.send(200, history_report.build(exps, body))
                report = analysis_report.build_report(exps, body.get('baseline_id'))
                if path == '/api/reports/share':
                    summary = summary_report.build(report)
                    return self.send(200, {'html': summary_report.render(summary)})
                if rows := retest.build(exps):
                    report['retest'] = rows
                return self.send(200, report)
            self.send(404, {'error': '接口不存在'})
        except auth.Denied as e:
            response = {'error': str(e), 'retry_after': e.retry_after}
            if path == '/api/operations' and e.status == 409:
                response['stale'] = True
            self.send(e.status, response, retry_after=e.retry_after)
        except verification.StaleVerification as e:
            self.send(409, {'error': str(e)[:500], 'stale': True})
        except (ValueError, KeyError, TypeError) as e:
            self.send(
                400,
                {
                    'error': '账号请求格式错误'
                    if path.startswith(('/api/auth/', '/api/users/'))
                    else str(e)[:500]
                },
            )
        except Exception:
            self.send(500, {'error': '操作失败，请检查数据库驱动和配置'})


def main(after_bind=None):
    p = argparse.ArgumentParser()
    p.add_argument('--port', type=int)
    p.add_argument('--container', action='store_true', help='在容器内监听，宿主端口请仅发布到 127.0.0.1')
    p.add_argument('--configure-key', action='store_true')
    p.add_argument('--reset-admin', action='store_true')
    args = p.parse_args()
    if args.port is None:
        args.port = int(os.environ.get('DAB_PORT', '8770')) if args.container else 8770
    if args.container and not 1024 <= args.port <= 65535:
        p.error('容器端口应在 1024–65535 之间')
    if args.container:
        os.umask(0o077)
    s.seed()
    if args.reset_admin:
        user = input('New administrator username: ').strip()
        password = getpass.getpass(f'New password ({auth.MIN_PASSWORD}-128 characters): ')
        if password != getpass.getpass('Confirm password: '):
            raise SystemExit('Passwords do not match.')
        try:
            auth.Accounts(s.DATA, args.port).reset(user, password)
        except auth.Denied as e:
            raise SystemExit(str(e)) from None
        print('Administrator updated. Previous sessions revoked.')
        return
    if args.configure_key:
        key = getpass.getpass('API Key (hidden): ')
        s.patch('models', 'default', {'secret': s.protect(key)})
        print('Default model credential encrypted and saved.')
        return
    server = Server(('0.0.0.0' if args.container else '127.0.0.1', args.port), Handler)
    server.container = args.container
    if server.accounts.needs_setup():
        print('First sign-in requires the local code in', server.accounts.code, flush=True)
    if after_bind:
        after_bind()
    if not server.training_origin:
        engine.start_worker()
    print(f'DAB Lab ready: http://127.0.0.1:{server.server_port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
