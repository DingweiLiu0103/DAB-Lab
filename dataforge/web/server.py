"""DataForge: unified workspace on loopback or behind an explicit HTTPS reverse proxy."""

import argparse
import csv
import getpass
import io
import json
import os
import re
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from dataforge import env as runtime_env
from dataforge import etl
from dataforge import storage as s
from dataforge.agents import transport, workspace
from dataforge.assets import (
    annotations,
    controls,
    forecast,
    graphs,
    knowledge,
    models,
    quality,
    serving,
    transforms,
)
from dataforge.assets import catalog as asset_catalog
from dataforge.assets import files as project_files
from dataforge.assets import training as asset_training
from dataforge.datasets import catalog, databases, invoice, official_dab
from dataforge.datasets.catalog import public_dataset
from dataforge.etl import delivery
from dataforge.etl import scoped as project_etl
from dataforge.evaluation import dialogues, engine, prompts
from dataforge.evaluation.experiments import (
    cancel,
    create_batch,
    create_benchmark,
    create_experiment,
    delete_experiments,
    public_experiment,
    resume,
    unique_ids,
)
from dataforge.ingestion import isolation, queries, selection, snapshots, sources, writeback
from dataforge.models import benchmark, connections, rollout, sft
from dataforge.platform import audit, commands, diagnosis, logs, migrate, nodes, pipelines, projects, tasks
from dataforge.platform import usage as resource_usage
from dataforge.platform.access import ProjectContext
from dataforge.reports import (
    analysis_report,
    blind,
    check_report,
    demo,
    endpoint_gate,
    history_report,
    judge,
    rag,
    retest,
    summary_report,
    trials,
)
from dataforge.scenarios import agent, bridge, exchange, verification, workshop
from dataforge.training import assessments, queue

from . import assets, audit_events, auth, dolphin_ui, operations
from . import catalog as web_catalog
from .catalog import state as state

PROJECT_SQL_WRITES = {f'/api/projects/sql/{op}' for op in ('preview', 'save', 'publish')}
PROJECT_FILE_WRITES = {
    '/api/projects/annotations': annotations.handle,
    '/api/projects/forecast': forecast.review,
    '/api/projects/files/preview': project_files.preview,
    '/api/projects/files/save': project_files.save,
    '/api/projects/recipes/review': transforms.review,
    '/api/projects/recipes/publish': transforms.publish,
    '/api/projects/knowledge/rag': rag.run,
    '/api/projects/knowledge/build': knowledge.build,
    '/api/projects/knowledge/search': knowledge.search,
    '/api/projects/graphs/review': graphs.review,
    '/api/projects/graphs/publish': graphs.publish,
}

MEMBER_TRAINING_WRITES = frozenset(
    {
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
    }
)


def https_origin(key):
    origin = runtime_env.get(key, '')
    if origin and not (
        re.fullmatch(r'https://[a-z0-9][a-z0-9.-]*(?::[1-9][0-9]{0,4})?', origin)
        and (urlparse(origin).port or 443) <= 65535
        and runtime_env.get('DATAFORGE_TRAINING_DIR')
    ):
        raise ValueError('请配置训练目录及单个 HTTPS 来源，例如 https://train.example.org')
    return origin


class Server(ThreadingHTTPServer):
    dolphin_port = None

    def __init__(self, address, handler):
        self.training_origin = https_origin('DATAFORGE_TRAINING_ORIGIN')
        self.platform_origin = https_origin('DATAFORGE_PLATFORM_ORIGIN')
        self.platform_alias = https_origin('DATAFORGE_PLATFORM_ORIGIN_ALIAS')
        self.platform_domain = https_origin('DATAFORGE_PLATFORM_DOMAIN')
        self.platform_https = ('https://' + urlparse(self.platform_domain).hostname
                               if self.platform_domain else '')
        if any(alias and (
            not self.platform_origin
            or (urlparse(alias).port or 443) != (urlparse(self.platform_origin).port or 443)
        ) for alias in (self.platform_alias, self.platform_domain)):
            raise ValueError('备用 HTTPS 地址必须与工作台主地址使用相同端口')
        self.dolphin_origin = https_origin('DATAFORGE_DOLPHIN_UI_ORIGIN')
        if self.training_origin and self.platform_origin:
            raise ValueError('只能配置一个 HTTPS 入口，请检查 DATAFORGE_PLATFORM_ORIGIN 和 DATAFORGE_TRAINING_ORIGIN')
        self.training = queue.configured()
        super().__init__(address, handler)
        self.accounts = auth.Accounts(s.DATA, self.server_port)
        self.operations = operations.Bridge()
        self.etl = etl.configured(self.training) if not self.training_origin else None
        self.scenario_grants = bridge.Grants()
        self.agents = workspace.Hub(self.accounts, self.training, bool(self.training_origin))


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
        frames = ''
        if self.server.dolphin_port and not terminal and ctype.startswith('text/html'):
            port = self.server.dolphin_port
            sources = self.server.dolphin_origin or f'http://127.0.0.1:{port} http://localhost:{port}'
            origin = 'https://' + self.headers.get('Host', '')
            if origin in (self.server.platform_alias, self.server.platform_domain, self.server.platform_https):
                sources = f'https://{urlparse(origin).hostname}:{port}'
            frames = f" frame-src 'self' {sources};"
        self.send_header(
            'Content-Security-Policy',
            "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'"
            if terminal
            else "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self';"
            + frames,
        )

    def allowed(self, write=False):
        host = self.headers.get('Host', '')
        local = host in (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}')
        if len(self.headers.get_all('Host', [])) != 1 or len(self.headers.get_all('Origin', [])) > 1:
            return False
        origin = self.headers.get('Origin')
        public = self.server.training_origin or self.server.platform_origin
        if 'https://' + host in (self.server.platform_alias, self.server.platform_domain, self.server.platform_https):
            public = 'https://' + host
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
                    '/i18n.js',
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

    def project_context(self):
        user, admin = self.server.accounts.principal(self.headers.get('Cookie'))
        return ProjectContext(user, admin, bool(self.server.training_origin)) if user else None

    def management_targets(self):
        if self.server.operations.path:
            try:
                inventory = self.server.operations.dispatch(
                    self.server.accounts, self.headers.get('Cookie'), dict(action='targets')
                )
                return inventory.get('targets', [])
            except (auth.Denied, ValueError):
                pass
        return []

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
            project = self.project_context()
            user = project.username if project else None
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
            if not project:
                return self.send(401, {'error': '请先登录。'})
            if path == '/api/projects':
                return self.send(200, projects.index(project))
            match = re.fullmatch(r'/api/projects/([a-f0-9]{32})/rag/([a-f0-9]{64})', path)
            if match:
                result = rag.read(project, *match.groups())
                if self.project_context() != project:
                    raise auth.Denied(403, '账号已变更，请重新登录。')
                return self.send(200, result)
            match = re.fullmatch(r'/api/projects/([a-f0-9]{32})/knowledge', path)
            if match:
                result = knowledge.options(project, match[1])
                if self.project_context() != project:
                    raise auth.Denied(403, '账号已变更，请重新登录。')
                return self.send(200, result)
            match = re.fullmatch(r'/api/projects/([a-f0-9]{32})/sql', path)
            if match:
                result = queries.listing(project, match[1])
                if self.project_context() != project:
                    raise auth.Denied(403, '账号已变更，请重新登录。')
                return self.send(200, result)
            match = re.fullmatch(r'/api/projects/([a-f0-9]{32})/models(?:/([a-f0-9]{64}))?', path)
            if match:
                pid, key = match.groups()
                if key:
                    raw, filename = models.download(project, self.server.training, pid, key)
                    if project != self.project_context():
                        raise auth.Denied(403, '账号已变更，请重新登录。')
                    return self.send(200, raw, 'application/octet-stream', filename)
                result = models.index(project, self.server.training, pid)
                if project != self.project_context():
                    raise auth.Denied(403, '账号已变更，请重新登录。')
                return self.send(200, result)
            match = re.fullmatch(r'/api/projects/([a-f0-9]{32})/usage', path)
            if match:
                query = parse_qs(urlparse(self.path).query, max_num_fields=3)
                if set(query) - {'member', 'start', 'end'} or any(len(v) != 1 for v in query.values()):
                    raise ValueError('请核对筛选条件。')
                result = resource_usage.report(
                    project, self.server.training, match[1], **{k: v[0] for k, v in query.items()}
                )
                if self.project_context() != project:
                    raise auth.Denied(403, '账号已变更，请重新登录。')
                return self.send(200, result)
            match = re.fullmatch(r'/api/projects/([a-f0-9]{32})/nodes', path)
            if match:
                if not project.full_access:
                    raise auth.Denied(403, '需要完整管理员会话。')
                result = nodes.listing(project, self.server.training, match[1], self.management_targets())
                if self.project_context() != project:
                    raise auth.Denied(403, '账号已变更，请重新登录。')
                return self.send(200, result)
            match = re.fullmatch(r'/api/projects/([a-f0-9]{32})/tasks', path)
            if match:
                result = tasks.listing(project, self.server.training, match[1])
                if self.project_context() != project:
                    raise auth.Denied(403, '账号已变更，请重新登录。')
                return self.send(200, result)
            match = re.fullmatch(r'/api/projects/([a-f0-9]{32})/etl', path)
            if match:
                result = project_etl.listing(project, match[1])
                if self.project_context() != project:
                    raise auth.Denied(403, '账号已变更，请重新登录。')
                return self.send(200, result)
            match = re.fullmatch(r'/api/projects/([a-f0-9]{32})/sources', path)
            if match:
                result = sources.listing(project, match[1])
                if self.project_context() != project:
                    raise auth.Denied(403, '账号已变更，请重新登录。')
                return self.send(200, result)
            match = re.fullmatch(
                r'/api/projects/([a-f0-9]{32})/files/([a-f0-9]{64})/(quality|controls)', path
            )
            if match:
                handler = controls.inspect if match[3] == 'controls' else quality.report
                result = handler(project, self.server.training, match[1], match[2])
                if project != self.project_context():
                    raise auth.Denied(403, '账号已变更，请重新登录。')
                return self.send(200, result)
            match = re.fullmatch(r'/api/projects/([a-f0-9]{32})/files/([a-f0-9]{64})/columns', path)
            if match:
                result = asset_training.columns(project, *match.groups())
                if project != self.project_context():
                    raise auth.Denied(403, '账号已变更，请重新登录。')
                return self.send(200, result)
            match = re.fullmatch(r'/api/projects/([a-f0-9]{32})/files/([a-f0-9]{64})/csv', path)
            if match:
                data = project_files.read(project, *match.groups(), download=True)
                if project != self.project_context():
                    raise auth.Denied(403, '账号已变更，请重新登录。')
                return self.send(200, data, 'text/csv; charset=utf-8', f'dab-{match[2]}.csv')
            match = re.fullmatch(r'/api/projects/([a-f0-9]{32})/commands/([a-z_]+)/([a-f0-9]{16,32})', path)
            if match:
                receipt = commands.reconcile(project, self.server.training, *match.groups())
                if project != self.project_context():
                    raise auth.Denied(403, '账号已变更，请重新登录。')
                return self.send(200, receipt)
            match = re.fullmatch(r'/api/projects/([a-f0-9]{32})/recipes(?:/([a-f0-9]{64})/verify)?', path)
            if match:
                if match[2]:
                    payload = dict(content=project_files._digest(transforms.replay(project, *match.groups())))
                else:
                    payload = transforms.options(project, match[1])
                if project != self.project_context():
                    raise auth.Denied(403, '账号已变更，请重新登录。')
                return self.send(200, payload)
            match = re.fullmatch(r'/api/projects/([a-f0-9]{32})/graphs', path)
            if match:
                result = graphs.options(project, match[1])
                if self.project_context() != project:
                    raise auth.Denied(403, '账号已变更，请重新登录。')
                return self.send(200, result)
            match = re.fullmatch(r'/api/projects/([a-f0-9]{32})/assets', path)
            if match:
                payload = asset_catalog.build(project, self.server.training, match[1])
                if project != self.project_context():
                    raise auth.Denied(403, '账号已变更，请重新登录。')
                return self.send(200, payload)
            match = re.fullmatch(r'/api/projects/([a-f0-9]{32})(?:/items/([a-f0-9]{32})(/download)?)?', path)
            if match:
                pid, key, download = match.groups()
                if key:
                    data = projects.item(project, self.server.training, pid, key, download=bool(download))
                else:
                    data = projects.view(project, self.server.training, pid)
                if project != self.project_context():
                    raise auth.Denied(403, '账号已变更，请重新登录。')
                if download:
                    return self.send(200, data[0], 'application/octet-stream', data[1])
                return self.send(200, data)
            if path == '/api/audit':
                query = parse_qs(urlparse(self.path).query, keep_blank_values=True, max_num_fields=2)
                return self.send(200, audit_events.dashboard(project, query, self.server.training))
            session_key = accounts.key(self.headers.get('Cookie'))
            payload = web_catalog.read(path, project, self.server, session_key)
            if payload is not None:
                return self.send(200, payload)
            if path in operations.ASSETS and project.full_access and self.server.operations.path:
                return self.send(200, *operations.asset(path))
            match = re.fullmatch(r'/api/training/datasets/([a-f0-9]{32})/csv', path)
            if match and self.server.training:
                data = self.server.training.prepared_csv(match[1], project.training_scope)
                audit_events.record(project, 'data.export', match[1])
                return self.send(
                    200,
                    data,
                    'text/csv; charset=utf-8',
                    f'dab-prepared-{match[1]}.csv',
                )
            match = re.fullmatch(r'/api/training/([a-f0-9]{32})/model', path)
            if match and self.server.training:
                artifact, filename = self.server.training.artifact(
                    match[1], project.training_scope, download=True
                )
                audit_events.record(project, 'model.export', match[1])
                return self.send(
                    200,
                    artifact,
                    'application/octet-stream',
                    filename,
                )
            if not project.full_access:
                return self.send(403, {'error': '当前账号或入口仅允许访问训练功能'})
            if path == '/api/etl':
                params = parse_qs(urlparse(self.path).query, keep_blank_values=True)
                if any(len(params.get(k, [])) > 1 for k in ('offset', 'workflow', 'version', 'day', 'group')):
                    raise ValueError('重复的批次查询参数')
                offset = params.get('offset', ['0'])[0]
                workflow = params.get('workflow', [None])[0]
                version = params.get('version', [None])[0]
                if not re.fullmatch('[0-9]{1,9}', offset):
                    raise ValueError('无效的批次页码')
                if workflow is not None or version is not None:
                    if not workflow or not re.fullmatch('[1-9][0-9]{0,18}', version or ''):
                        raise ValueError('请同时指定工作流与版本')
                search = {k: params[k][0] for k in ('day', 'group') if k in params}
                etl.ledger.check_search(**search)
                result = self.server.etl.status(
                    int(offset), workflow, int(version) if version else None, **search
                )
                if self.server.dolphin_port:
                    result['studio'] = dict(
                        port=self.server.dolphin_port, project=str(self.server.etl.client.project)
                    )
                return self.send(200, result)
            if path.startswith('/api/agents/events/'):
                return transport.events(self, session_key, path.removeprefix('/api/agents/events/'))
            if path == '/api/agents':
                return self.send(200, self.server.agents.state(session_key))
            parts = path.strip('/').split('/')
            if len(parts) == 3 and parts[:2] == ['api', 'invoices']:
                return self.send(200, invoice.image(parts[2]), 'image/png')
            if len(parts) >= 4 and parts[:2] == ['api', 'experiments']:
                if len(parts) == 4 and parts[3] == 'progress':
                    query = parse_qs(urlparse(self.path).query, max_num_fields=4)
                    seen = query.get('seen', [None])[0]
                    if seen is not None:
                        if not re.fullmatch(r'[0-9]{1,10}', seen):
                            raise ValueError('无效的结果位置')
                        seen = int(seen)
                    return self.send(200, trials.progress(parts[2], seen, query.get('logs') == ['1']))
                exp = s.get('experiments', parts[2])
                if parts[3] == 'compare':
                    if exp.get('grading_kind') == 'benchmark':
                        return self.send(200, {})
                    return self.send(200, engine.compare(exp))
                if parts[3] == 'export':
                    exported = json.dumps(
                        public_experiment(exp, True), ensure_ascii=False, indent=2, default=str
                    )
                    audit_events.record(project, 'report.export', exp['id'], exp.get('protocol_hash', ''))
                    return self.send(
                        200,
                        exported.encode(),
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
                        audit_events.record(project, 'report.export', exp['id'], exp.get('protocol_hash', ''))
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
                    audit_events.record(project, 'report.export', exp['id'], exp.get('protocol_hash', ''))
                    return self.send(
                        200,
                        out.getvalue().encode('utf-8-sig'),
                        'text/csv; charset=utf-8',
                        'results-' + exp['id'] + '.csv',
                    )
            self.send(404, {'error': '页面不存在'})
        except auth.Denied as e:
            self.send(e.status, {'error': str(e)})
        except ValueError as e:
            self.send(400, {'error': str(e)})
        except Exception:
            self.send(500, {'error': '服务处理失败，请检查配置'})

    def run_experiment(self, project, action, body, create):
        if 'image_egress' in body and (not self.headers.get('Origin') or not project.full_access):
            raise auth.Denied(403, '图文问答外发只允许完整管理员浏览器会话。')
        if 'submission_id' not in body:
            return self.send(201, audit_events.experiment(project, create(body)))
        result = commands.submit(
            project, None, action, body, on_accept=lambda r: audit_events.experiment(project, r)
        )
        return self.send(201, result)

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
            project = self.project_context()
            if not project and path not in ('/api/auth/login', '/api/auth/setup', '/api/auth/logout'):
                return self.send(401, {'error': '请先登录。'})
            if (
                project
                and not project.admin
                and path not in PROJECT_FILE_WRITES
                and path not in PROJECT_SQL_WRITES
                and path
                not in (
                    '/api/projects/share',
                    '/api/projects/models',
                    '/api/projects/serving',
                    '/api/projects/blind',
                    '/api/projects/writeback',
                    '/api/projects/train',
                    '/api/projects/cancel',
                    '/api/projects/dataset',
                    '/api/projects/retire',
                    '/api/projects/cleanup',
                    '/api/projects/etl',
                    '/api/projects/tasks/cancel',
                    '/api/projects/sources/snapshot',
                    '/api/projects/sources/preview',
                    '/api/projects/sources/probe',
                    '/api/projects/sources/rotate',
                )
                and not (path.startswith('/api/auth/') or path in MEMBER_TRAINING_WRITES)
            ):
                return self.send(403, {'error': '需要管理员权限'})
            admin = bool(project and project.admin)
            user = project.username if project else None
            size = int(self.headers.get('Content-Length', '0'))
            if (
                (path.startswith(('/api/auth/', '/api/users/', '/api/projects/')) or path == '/api/etl')
                and size > 4096
                and path
                not in (
                    '/api/projects/dataset',
                    '/api/projects/questions',
                    '/api/projects/pipelines',
                    '/api/projects/serving',
                    '/api/projects/sources/preview',
                    '/api/projects/sources/snapshot',
                    '/api/projects/etl',
                )
                and path not in PROJECT_FILE_WRITES
                and path not in PROJECT_SQL_WRITES
            ):
                return self.send(413, {'error': '请求过大。'})
            limit = {
                **{
                    k: 128_000 if '/recipes/' in k or '/graphs/' in k or '/knowledge/' in k else 6_000_000
                    for k in PROJECT_FILE_WRITES
                },
                **dict.fromkeys(PROJECT_SQL_WRITES, 128_000),
                '/api/projects/dataset': 128_000,
                '/api/projects/questions': 128_000,
                '/api/projects/serving': 1_000_000,
                '/api/projects/pipelines': 32_000,
                '/api/projects/sources/preview': 128_000,
                '/api/projects/sources/snapshot': 128_000,
                '/api/projects/etl': 128_000,
                '/api/operations': operations.LIMIT,
                '/api/scenarios/create': 6_000_000,
                '/api/scenarios/edit': 4_000_000,
                '/api/agents/revise': 4_000_000,
                '/api/scenarios/restore': 10_000_000,
                '/api/invoices/import': 48_000_000,
                '/api/invoices/pages': 18_000_000,
                '/api/invoices/visual': 18_000_000,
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
            decode = check_report.load_json if path == '/api/reports/check' else json.loads
            body = decode(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError('请求需要 JSON 对象')
            if path == '/api/etl':
                if not self.headers.get('Origin') or not project.full_access:
                    return self.send(403, {'error': '需要管理员同源浏览器会话'})

                def authorize_etl():
                    if accounts.principal(header) != (user, True):
                        raise auth.Denied(403, '管理员会话已失效，请重新登录并同步原批次')

                result = self.server.etl.dispatch(body, user, authorize_etl)
                authorize_etl()
                if body['action'] in ('bind', 'unbind'):
                    audit_events.record(project, 'deployment.change', 'etl')
                return self.send(200, result)
            if path in ('/api/diagnosis/detail', '/api/diagnosis/preview', '/api/diagnosis/confirm'):
                if not self.headers.get('Origin') or not project.full_access:
                    raise auth.Denied(403, '需要管理员同源浏览器会话。')
                result = diagnosis.handle(
                    project,
                    self.server.training,
                    self.management_targets(),
                    path.rsplit('/', 1)[1],
                    body,
                    current=lambda: self.project_context() == project,
                )
                if self.project_context() != project:
                    raise auth.Denied(403, '管理员会话已失效')
                return self.send(200, result)
            if path == '/api/operations':
                if not self.headers.get('Origin') or not project.full_access:
                    return self.send(403, {'error': '需要管理员同源浏览器会话'})
                result = self.server.operations.dispatch(accounts, header, body)
                audit_events.operation(project, body['action'])
                return self.send(200, result)
            if path in ('/api/users/create', '/api/users/active'):

                def account_changed(name, db):
                    action = (
                        'create' if path.endswith('/create') else 'enable' if body['active'] else 'disable'
                    )
                    if action == 'disable':
                        projects.disable_member(project, self.server.training, name, db)
                    audit.record(project, 'member.' + action, target=name, db=db)

                result = accounts.manage(path.rsplit('/', 1)[1], body, on_change=account_changed)
                return self.send(200, result)
            if path.startswith('/api/projects/'):
                if not self.headers.get('Origin') or self.project_context() != project:
                    raise auth.Denied(403, '需要有效的同源浏览器会话。')

                def import_session():
                    # Account changes may hold the account lock while waiting for the import
                    # transaction. Bound the wait when rechecking a session before commit.
                    if not accounts.lock.acquire(timeout=0.25):
                        raise auth.Denied(409, '账号正在更新，请核对版本后重试。')
                    try:
                        return self.project_context() == project
                    finally:
                        accounts.lock.release()

                if path == '/api/projects/logs':
                    if not project.full_access:
                        raise auth.Denied(403, '需要完整管理员会话。')
                    result = logs.read(
                        project,
                        self.server.training,
                        body.pop('project_id', None),
                        self.management_targets(),
                        body,
                    )
                    if self.project_context() != project:
                        raise auth.Denied(403, '账号已变更，请重新登录。')
                    return self.send(200, result)
                if path in PROJECT_FILE_WRITES:
                    options = {'current': import_session} if path == '/api/projects/files/save' else {}
                    result = PROJECT_FILE_WRITES[path](project, body, **options)
                    if self.project_context() != project:
                        raise auth.Denied(403, '账号已变更，请重新登录。')
                    return self.send(200, result)
                action = path.removeprefix('/api/projects/')
                if action == 'writeback':
                    return self.send(
                        200,
                        writeback.handle(project, body, current=lambda: self.project_context() == project),
                    )
                if action == 'blind':
                    result = blind.handle(project, body)
                    if self.project_context() != project:
                        raise auth.Denied(403, '账号已变更，请重新登录')
                    scope = projects.require(project, body.get('project_id'), 'evaluate')
                    if scope['revision'] != body.get('revision'):
                        raise auth.Denied(409, '项目权限已变化，请重新读取')
                    return self.send(200, result)
                if action == 'pipelines':
                    result = pipelines.request(project, self.server.training, body, current=import_session)
                    if self.project_context() != project:
                        raise auth.Denied(403, '账号已变化，请重新登录。')
                    return self.send(200, result)
                if action == 'serving':
                    result = serving.request(project, self.server.training, body)
                    if self.project_context() != project:
                        raise auth.Denied(403, '账号已变更，请重新登录。')
                    return self.send(200, result)
                if action == 'models':
                    return self.send(200, models.write(project, self.server.training, body))
                if action == 'etl':
                    return self.send(200, project_etl.write(project, body, current=import_session))
                if path in PROJECT_SQL_WRITES:
                    return self.send(
                        200,
                        queries.write(project, action.split('/')[1], body, current=import_session),
                    )
                if action == 'tasks/cancel':
                    return self.send(200, isolation.cancel(project, body))
                if action == 'sources/snapshot':
                    return self.send(200, snapshots.save(project, body, current=import_session))
                if action == 'sources/preview':
                    result = selection.preview(
                        project, body, current=lambda: self.project_context() == project
                    )
                    if (
                        result['template']
                        and 'etl_design' in projects.require(project, body['project_id'])['permissions']
                    ):
                        result['seatunnel'] = delivery.render(result)
                    return self.send(200, result)
                if action in ('sources/probe', 'sources/rotate'):
                    return self.send(
                        200,
                        sources.write(
                            project,
                            action.split('/')[1],
                            body,
                            current=lambda: self.project_context() == project,
                        ),
                    )
                if action in ('retire', 'cleanup'):
                    handler = controls.remove if action == 'retire' else controls.cleanup
                    return self.send(200, handler(project, self.server.training, body))
                if action in ('dataset', 'questions'):
                    result = commands.submit(
                        project, self.server.training, action, body, current=import_session
                    )
                    project_files.check_session(import_session)
                    return self.send(201, result)
                if action == 'train':
                    return self.send(200, commands.submit(project, self.server.training, 'team_train', body))
                return self.send(200, projects.write(project, self.server.training, action, body))
            if path in MEMBER_TRAINING_WRITES or path == '/api/training/schedule':
                training = self.server.training
                scope = project.training_scope
                if not training:
                    return self.send(503, {'error': '未启用训练服务'})
                if path == '/api/training':
                    return self.send(202, commands.submit(project, training, 'train', body))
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
                    result = operation(training, body['id'], scope)
                    if operation is assessments.remove:
                        audit_events.record(project, 'report.delete', body['id'])
                    return self.send(200, result)
                if path == '/api/training/evaluate':
                    return self.send(202, training.evaluate(body, scope))
                if path == '/api/training/datasets':
                    return self.send(201, commands.submit(project, training, 'import', body))
                if path == '/api/training/schedule':
                    return self.send(200, training.schedule(body))
                result = training.change(body.get('id'), path.rsplit('/', 1)[1], scope)
                if path != '/api/training/cancel':
                    action = 'data.delete' if path.endswith('/remove-dataset') else 'model.delete'
                    audit_events.record(project, action, body['id'])
                return self.send(200, result)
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
                if path == '/api/agents/decide':
                    audit_events.decision(project, result)
                elif path == '/api/agents/chat':
                    audit_events.record(project, 'model.egress', result['model_id'], result='pending')
                elif path == '/api/agents/connections':
                    audit_events.record(project, 'agent.grant', result['grant_id'])
                elif path == '/api/agents/revoke':
                    audit_events.record(project, 'agent.revoke', body['grant_id'])
                return self.send(202 if path == '/api/agents/chat' else 200, result)
            if path.startswith('/api/scenarios/'):
                handlers = {
                    '/api/scenarios/create': lambda b: commands.submit(project, None, 'draft', b),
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
                    result = handlers[path](body)
                    if path == '/api/scenarios/package':
                        audit_events.record(project, 'data.export', body['id'], body.get('version', ''))
                    if path in ('/api/scenarios/verify', '/api/scenarios/generate'):
                        audit_events.record(project, 'model.egress', body['model_id'])
                    return self.send(200, result)
            if path == '/api/models':
                model = connections.configure(body)
                audit_events.record(project, 'model.update', model['id'], model['snapshot_id'])
                return self.send(200, model)
            if path == '/api/models/list':
                result = connections.configure(body, list_only=True)
                audit_events.record(project, 'model.egress', body.get('id') or '')
                return self.send(200, result)
            if path in ('/api/models/rollout', '/api/models/sft'):
                if not self.headers.get('Origin') or not project.full_access:
                    raise auth.Denied(403, '需要管理员同源浏览器会话')

                def current():
                    return self.project_context() == project

                service = sft if path == '/api/models/sft' else rollout
                result = service.request(project, body, current=current)
                if not current():
                    raise auth.Denied(403, '管理员会话已失效')
                return self.send(200, result)
            if path == '/api/models/test':
                with audit_events.probe(project):
                    result = connections.probe(body['id'], body)
                audit_events.record(project, 'model.egress', body['id'])
                return self.send(200, result)
            if path == '/api/models/benchmark':
                if body.get('action') != 'start':
                    raise ValueError('请刷新页面，前往实验记录查看或取消并发测试')
                return self.run_experiment(project, 'benchmark', body, create_benchmark)
            if path in ('/api/invoices/pages', '/api/invoices/visual'):
                from dataforge.datasets import visual_qa

                if not self.headers.get('Origin') or not project.full_access:
                    raise auth.Denied(403, '请使用完整管理员浏览器会话。')
                if path.endswith('/pages'):
                    return self.send(200, visual_qa.preview(body))
                return self.send(201, public_dataset(visual_qa.create(body)))
            if path in ('/api/invoices/labels', '/api/invoices/template'):
                from dataforge.datasets import invoice_labels

                handler = invoice_labels.read if path.endswith('/labels') else invoice_labels.template
                return self.send(200, handler(body))
            if path in ('/api/invoices/import', '/api/invoices/revise'):
                from dataforge.datasets import custom_invoices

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
            if path in (
                '/api/dialogues/preview',
                '/api/dialogues/simulate',
                '/api/dialogues/replay',
                '/api/dialogues/next',
                '/api/dialogues/read',
                '/api/dialogues/history',
            ):
                if not self.headers.get('Origin') or not project.full_access:
                    raise auth.Denied(403, '需要管理员同源浏览器会话')
                result = dialogues.handle(
                    project, path.rsplit('/', 1)[1], body, current=lambda: self.project_context() == project
                )
                if self.project_context() != project:
                    raise auth.Denied(403, '管理员会话已失效')
                return self.send(200, result)
            if path.startswith('/api/prompts/'):
                if (
                    not self.headers.get('Origin')
                    or not project.full_access
                    or self.project_context() != project
                ):
                    raise auth.Denied(403, '需要完整管理员同源会话')
                if path == '/api/prompts/list':
                    return self.send(200, prompts.listing(project))
                if path == '/api/prompts/save':
                    return self.send(201, prompts.save(project, body))
                if path == '/api/prompts/preview':
                    return self.send(200, prompts.preview(project, body))
                if path == '/api/prompts/compare':
                    return self.send(200, prompts.compare(project, body.get('id')))
                if path == '/api/prompts/confirm':
                    submission = prompts.confirm(project, body)
                    if self.project_context() != project:
                        raise auth.Denied(403, '管理员会话已失效')
                    return self.run_experiment(project, 'batch', submission, create_batch)
            if path in ('/api/experiments', '/api/batches') and 'prompt_versions' in body:
                raise ValueError('请从提示词版本页核对并确认')
            if path == '/api/experiments':
                return self.run_experiment(project, 'experiment', body, create_experiment)
            if path == '/api/batches':
                return self.run_experiment(project, 'batch', body, create_batch)
            if path in ('/api/batches/cancel', '/api/experiments/cancel'):
                result = cancel(body['id'], batch=path == '/api/batches/cancel')
                audit_events.record(project, 'experiment.cancel', body['id'])
                return self.send(200, result)
            if path == '/api/experiments/delete':
                result = delete_experiments(body['ids'])
                for ident in body['ids']:
                    audit_events.record(project, 'experiment.delete', ident)
                return self.send(200, result)
            if path == '/api/experiments/resume':
                return self.send(200, audit_events.experiment(project, resume(body['id'])))
            if path in ('/api/judge/preview', '/api/judge/confirm', '/api/judge/history'):
                if not self.headers.get('Origin') or not project.full_access:
                    raise auth.Denied(403, '需要管理员同源浏览器会话')
                result = judge.review(
                    project, path.rsplit('/', 1)[1], body, current=lambda: self.project_context() == project
                )
                if self.project_context() != project:
                    raise auth.Denied(403, '管理员会话已失效')
                return self.send(200, result)
            if path == '/api/reports/trial':
                return self.send(200, trials.read(body))
            if path in ('/api/reports', '/api/reports/history', '/api/reports/share', '/api/reports/check'):
                ids = unique_ids(body.get('experiment_ids'), '实验')
                inspect_endpoints = path == '/api/reports/check' and 'endpoint_check' in body
                if inspect_endpoints and (not self.headers.get('Origin') or not project.full_access):
                    raise auth.Denied(403, '需要管理员同源浏览器会话')
                frozen_runs = [s.get('experiments', i) for i in ids]
                exps = [public_experiment(exp, True) for exp in frozen_runs]
                if any(e.get('grading_kind') == 'benchmark' for e in exps):
                    raise ValueError('请从实验记录打开并发测试报告')
                if path == '/api/reports/history':
                    return self.send(200, history_report.build(exps, body))
                report = analysis_report.build_report(exps, body.get('baseline_id'))
                if path == '/api/reports/check':
                    fields = {'experiment_ids', 'baseline_id', 'rules'}
                    if inspect_endpoints:
                        fields.add('endpoint_check')
                    if set(body) != fields or body.get('endpoint_check', True) is not True:
                        raise ValueError('请提交实验编号、基线和判定规则。')
                    result = check_report.check(report, body['rules'])
                    if inspect_endpoints:
                        result = endpoint_gate.compare(result, report, frozen_runs, rules=body['rules'])
                        if self.project_context() != project:
                            raise auth.Denied(403, '管理员会话已失效')
                    return self.send(200, result)
                if path == '/api/reports/share':
                    summary = summary_report.build(report)
                    html = summary_report.render(summary)
                    for exp in exps:
                        audit_events.record(project, 'report.export', exp['id'], exp.get('protocol_hash', ''))
                    return self.send(200, {'html': html})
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
        args.port = int(runtime_env.get('DATAFORGE_PORT', '8770')) if args.container else 8770
    if args.container and not 1024 <= args.port <= 65535:
        p.error('容器端口应在 1024–65535 之间')
    if args.container:
        os.umask(0o077)
    training_root = runtime_env.get('DATAFORGE_TRAINING_DIR')
    try:
        migrate.ensure_ready(
            s.DATA / 'state.sqlite', Path(training_root) / 'jobs.sqlite' if training_root else None
        )
    except (migrate.Refused, OSError, sqlite3.Error):
        raise SystemExit('数据库升级未完成或工作卷不匹配，请停写后核对迁移批次和备份。') from None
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
    console = dolphin_ui.start(server, runtime_env.get('DATAFORGE_DOLPHIN_UI_PORT'))
    if server.accounts.needs_setup():
        print('First sign-in requires the local code in', server.accounts.code, flush=True)
    if after_bind:
        after_bind()
    stop_etl = None
    if not server.training_origin:
        engine.start_worker()
        if server.etl.client:
            from dataforge.etl import worker as etl_worker

            stop_etl = etl_worker.start(server.etl, server.accounts)
    stop_audit = audit_events.start(server)
    print(f'DataForge ready: http://127.0.0.1:{server.server_port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
    finally:
        stop_audit()
        if stop_etl:
            stop_etl()
        if console:
            console.shutdown()
            console.server_close()
