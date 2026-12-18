"""DAB Lab: loopback-only Web application, Python 3.12+."""

import argparse
import csv
import getpass
import io
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from dab import storage as s
from dab.datasets import catalog, databases, invoice, official_dab
from dab.datasets.catalog import public_dataset
from dab.evaluation import engine, python_runtime
from dab.evaluation.experiments import (
    cancel,
    create_benchmark,
    create_batch,
    create_experiment,
    delete_experiments,
    public_experiment,
    resume,
    unique_ids,
)
from dab.models import connections, providers
from dab.reports import analysis_report, history_report

from . import assets, auth


def state():
    official = catalog.status()
    return {
        'models': [s.public_model(m) for m in s.all_of('models')],
        'datasets': [public_dataset(d) for d in s.all_of('datasets')],
        'experiments': [public_experiment(e) for e in s.history()],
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


class Server(ThreadingHTTPServer):
    def __init__(self, address, handler):
        super().__init__(address, handler)
        self.accounts = auth.Accounts(s.DATA, self.server_port)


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
        if retry_after:
            self.send_header('Retry-After', str(retry_after))
        if cookie:
            self.send_header('Set-Cookie', cookie)
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header(
            'Content-Security-Policy',
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        )
        if filename:
            self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def allowed(self, write=False):
        host = self.headers.get('Host', '')
        if host not in (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'):
            return False
        origin = self.headers.get('Origin')
        if origin and origin != 'http://' + host:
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
            return self.send(403, {'error': '仅允许本机同源访问'})
        path = urlparse(self.path).path
        try:
            accounts = self.server.accounts
            if path == "/":
                logged_in = accounts.session(self.headers.get("Cookie"))
                return self.send(200, *assets.read_asset("index.html" if logged_in else "login.html"))
            if path in assets.PUBLIC:
                return self.send(200, *assets.read_asset(assets.PUBLIC[path]))
            user = accounts.session(self.headers.get('Cookie'))
            if path == '/api/auth/status':
                setup = accounts.needs_setup()
                action = 'setup' if setup else 'password' if user else 'login'
                return self.send(
                    200,
                    {
                        'setup': setup,
                        'username': user,
                        'min_password': auth.MIN_PASSWORD,
                        'retry_after': accounts.retry_after(action),
                    },
                )
            if not user:
                return self.send(401, {'error': '请先登录。'})
            if path == '/api/state':
                return self.send(200, {**state(), 'username': user})
            parts = path.strip('/').split('/')
            if len(parts) == 3 and parts[:2] == ['api', 'invoices']:
                return self.send(200, invoice.image(parts[2]), 'image/png')
            if len(parts) == 3 and parts[:2] == ['api', 'datasets']:
                return self.send(200, public_dataset(s.get('datasets', parts[2]), True))
            if len(parts) >= 3 and parts[:2] == ['api', 'experiments']:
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
                        writer.writerow([
                            '输入' + unit, '输出上限 Token', '并发数', '实际峰值', '计划请求数', '成功', '失败',
                            '单请求平均耗时（秒）', '总耗时（秒）', '平均首 Token 延迟（秒）',
                            '平均单请求输出（Token/秒）', '成功请求/秒', '总输出（Token/秒）', '累计输出 Token',
                            '平均输出 Token', '失败原因',
                        ])
                        for stage in exp['results']:
                            writer.writerow([
                                stage['target'], exp['config']['max_tokens'], stage['concurrency'],
                                stage.get('peak'), stage['total'], stage['success'], stage['failed'],
                                round(stage['mean_ms'] / 1000, 7) if stage.get('mean_ms') is not None else '',
                                stage['seconds'],
                                round(stage['mean_ttft_ms'] / 1000, 7) if stage.get('mean_ttft_ms') is not None else '',
                                stage.get('mean_request_tps'), stage.get('rps'), stage.get('output_tps'),
                                stage.get('output_tokens'),
                                round(stage['output_tokens'] / stage['success'], 4)
                                if stage.get('output_tokens') is not None and stage['success'] else '',
                                json.dumps(stage['errors'], ensure_ascii=False) if stage.get('errors') else '',
                            ])
                        return self.send(200, out.getvalue().encode('utf-8-sig'), 'text/csv; charset=utf-8',
                                         'benchmark-' + exp['id'] + '.csv')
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
        if not self.allowed(True):
            return self.send(403, {'error': '仅允许本机同源请求'})
        try:
            path = urlparse(self.path).path
            accounts = self.server.accounts
            header = self.headers.get('Cookie')
            if path not in (
                '/api/auth/login',
                '/api/auth/setup',
                '/api/auth/logout',
            ) and not accounts.session(header):
                return self.send(401, {'error': '请先登录。'})
            size = int(self.headers.get('Content-Length', '0'))
            if path.startswith('/api/auth/') and size > 4096:
                return self.send(413, {'error': '请求过大。'})
            if size < 1 or size > 2_000_000:
                raise ValueError('请求大小必须在 1 B–2 MB 之间')
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError('请求需要 JSON 对象')
            if path == '/api/auth/logout':
                accounts.logout(header)
                return self.send(200, {'ok': True}, cookie=accounts.cookie())
            if path == '/api/auth/touch':
                if not accounts.session(header, touch=True):
                    return self.send(401, {'error': '登录已过期。'})
                return self.send(200, {'ok': True})
            if path in ('/api/auth/setup', '/api/auth/login', '/api/auth/password'):
                cookie = accounts.authenticate(path.split('/')[-1], body, header)
                return self.send(200, {'ok': True}, cookie=cookie)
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
            if path in ('/api/reports', '/api/reports/history'):
                ids = unique_ids(body.get('experiment_ids'), '实验')
                exps = [public_experiment(s.get('experiments', i), True) for i in ids]
                if any(e.get('grading_kind') == 'benchmark' for e in exps):
                    raise ValueError('请从实验记录打开并发测试报告')
                if path == '/api/reports/history':
                    return self.send(200, history_report.build(exps, body))
                return self.send(200, analysis_report.build_report(exps, body.get('baseline_id')))
            self.send(404, {'error': '接口不存在'})
        except auth.Denied as e:
            self.send(e.status, {'error': str(e), 'retry_after': e.retry_after}, retry_after=e.retry_after)
        except (ValueError, KeyError, TypeError) as e:
            self.send(400, {'error': '登录请求格式错误' if path.startswith('/api/auth/') else str(e)[:500]})
        except Exception:
            self.send(500, {'error': '操作失败，请检查数据库驱动和配置'})


def main(after_bind=None):
    p = argparse.ArgumentParser()
    p.add_argument('--port', type=int, default=8770)
    p.add_argument('--configure-key', action='store_true')
    p.add_argument('--reset-admin', action='store_true')
    args = p.parse_args()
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
    server = Server(('127.0.0.1', args.port), Handler)
    if server.accounts.needs_setup():
        print('First sign-in requires the local code in', server.accounts.code, flush=True)
    if after_bind:
        after_bind()
    engine.start_worker()
    print(f'DAB Lab ready: http://127.0.0.1:{server.server_port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
