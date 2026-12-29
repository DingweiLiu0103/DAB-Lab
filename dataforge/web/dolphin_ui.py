"""Optional local DolphinScheduler UI for an isolated development project.

The browser gets the original UI at a separate origin. Every resource and API call
requires a live DAB administrator. Neither cookies nor arbitrary request headers
are forwarded. Only enable this for trusted job authors on disposable workers.
"""

import http.client
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import dolphin_scope

ROOT = '/dolphinscheduler/'
UI = ROOT + 'ui/'
MAX_RESPONSE = 12 * 1024 * 1024
ASSETS = Path(__file__).resolve().parents[2] / 'static'
TYPES = dict(
    js='application/javascript',
    css='text/css',
    svg='image/svg+xml',
    ico='image/x-icon',
    png='image/png',
    woff='font/woff',
    woff2='font/woff2',
    ttf='font/ttf',
    jpg='image/jpeg',
)
READS = {
    'projects/created-and-authed',
    'projects/list-dependent',
    'tenants/list',
    'alert-groups/list',
    'data-sources/list',
    'log/detail',
    'resources/list',
    'environment/query-environment-list',
    'favourite/taskTypes',
    'task-group/query-list-by-projectCode',
}
PROJECT_READ = re.compile(
    r'workflow-definition(?:/(?:[1-9]\d*(?:/(?:versions|view-tree|tasks|view-variables))?'
    r'|verify-name|list|simple-list|all|query-by-name|batch-query-tasks|query-workflow-definition-list|query-task-definition-list))?'
    r'|workflow-instances(?:/(?:[1-9]\d*(?:/(?:tasks|view-variables|view-gantt))?|query-sub-by-parent|query-parent-by-sub|top-n))?'
    r'|task-definition/(?:gen-task-codes|[1-9]\d*(?:/versions)?)|task-instances|schedules'
    r'|lineages/(?:list|query-by-name|[1-9]\d*|query-dependent-tasks)|project-parameter|project-preference|worker-group'
)


def permitted(method, path, project, protected, params):
    prefix = f'projects/{project}'
    if method == 'GET' and (path in READS or path == prefix):
        return True
    if method in ('POST', 'DELETE') and re.fullmatch('favourite/[A-Z0-9_]+', path):
        return True
    if not path.startswith(prefix + '/'):
        return False
    route = path[len(prefix) + 1 :]
    if method == 'GET':
        return bool(PROJECT_READ.fullmatch(route))
    if match := re.fullmatch(r'workflow-definition/([1-9]\d{0,18})(/release)?', route):
        return int(match[1]) not in protected and (
            method == 'POST' if match[2] else method in ('PUT', 'DELETE')
        )
    if method == 'POST' and route in ('executors/start-workflow-instance', 'schedules'):
        codes = params.get('workflowDefinitionCode', [])
        return (
            len(codes) == 1
            and bool(re.fullmatch('[1-9][0-9]{0,18}', codes[0]))
            and int(codes[0]) not in protected
        )
    if method == 'POST':
        if route == 'workflow-definition/batch-copy':
            return params.get('targetProjectCode') == [str(project)]
        return route in (
            'workflow-definition',
            'schedules/list',
            'schedules/preview',
            'executors/execute',
            'lineages/tasks/verify-delete',
        ) or bool(re.fullmatch(r'schedules/[1-9]\d*/(?:online|offline)', route))
    return method in ('PUT', 'DELETE') and bool(re.fullmatch(r'schedules/[1-9]\d*', route))


def start(web, port):
    if not port or web.training_origin or not web.etl.client:
        return
    if web.platform_origin and not web.dolphin_origin:
        return
    if web.dolphin_origin:
        platform = urlparse(web.platform_origin)
        if (not platform.hostname or web.dolphin_origin != f'https://{platform.hostname}:{int(port)}'
                or int(port) == (platform.port or 443)):
            raise ValueError('海豚画布必须使用工作台同一主机的独立 HTTPS 端口')
    if not 1024 <= int(port) <= 65535 or int(port) == web.server_port:
        raise ValueError('海豚界面需要独立的本机端口')
    console = ThreadingHTTPServer((web.server_address[0], int(port)), Handler)
    console.web = web
    console.daemon_threads = True
    web.dolphin_port = console.server_port
    threading.Thread(target=console.serve_forever, daemon=True, name='dolphin-ui').start()
    return console


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(25)

    def reply(self, status, body, mime='application/json'):
        if isinstance(body, str):
            body = json.dumps(dict(code=status, msg=body, data=None), ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        parent = getattr(self, 'parent_origin', '') or getattr(self.server.web, 'platform_origin', '') or (
            f'http://127.0.0.1:{self.server.web.server_port} http://localhost:{self.server.web.server_port}'
        )
        self.send_header(
            'Content-Security-Policy',
            # The upstream 3.4 UI compiles locale messages at runtime, only on this isolated origin.
            "default-src 'self'; script-src 'self' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; font-src 'self' data:; object-src 'none'; "
            "frame-src 'none'; base-uri 'none'; form-action 'none'; "
            f"frame-ancestors {parent}",
        )
        self.end_headers()
        self.wfile.write(body)

    def authorized(self):
        return self.server.web.accounts.principal(self.headers.get('Cookie'))[1]

    def handle_call(self):
        host = self.headers.get('Host', '')
        port = self.server.server_port
        public = getattr(self.server.web, 'dolphin_origin', '')
        for field in ('platform_alias', 'platform_domain'):
            alias = getattr(self.server.web, field, '')
            if public and alias and host == f'{urlparse(alias).hostname}:{port}':
                public = 'https://' + host
                self.parent_origin = alias
                break
        hosts = (urlparse(public).netloc,) if public else (f'127.0.0.1:{port}', f'localhost:{port}')
        if (
            host not in hosts
            or len(self.headers.get_all('Host', [])) != 1
            or len(self.headers.get_all('Origin', [])) > 1
            or self.headers.get('Transfer-Encoding')
            or len(self.headers.get_all('Content-Length', [])) > 1
            or not self.authorized()
        ):
            return self.reply(403, '请从工作台使用管理员账号登录')
        path, _, query = self.path.partition('?')
        standard = getattr(self.server.web, 'platform_https', '')
        if (standard and public and host == f'{urlparse(standard).hostname}:{port}'
                and parse_qs(query).get('parent') == ['443']):
            self.parent_origin = standard
        if not path.startswith(ROOT) or len(self.path) > 8192:
            return self.reply(404, '页面不存在')
        client = self.server.web.etl.client
        page = path.startswith(UI)
        if page:
            if self.command != 'GET':
                return self.reply(405, '只读资源')
            asset = path[len(UI) :]
            if asset in ('dab.css', 'dab.js'):
                return self.reply(
                    200,
                    (ASSETS / ('dolphin.' + asset.split('.')[1])).read_bytes(),
                    TYPES[asset.split('.')[1]],
                )
            if (
                re.fullmatch(r'(?:assets/|images/task-icons/)?[A-Za-z0-9_.-]+\.[A-Za-z0-9]+', asset)
                and asset.split('.')[-1] in TYPES
            ):
                mime = TYPES[asset.split('.')[-1]]
            elif not asset or re.fullmatch(f'projects/{client.project}' + r'(?:/[a-zA-Z0-9_-]+)*/?', asset):
                path = UI
                mime = 'text/html'
            else:
                return self.reply(404, '请从工作台打开当前项目')
            target = path[len(ROOT) :]
            data = None
            headers = {}
        else:
            if self.headers.get('Sec-Fetch-Site') != 'same-origin' or (
                (self.command != 'GET' or 'Origin' in self.headers)
                and self.headers.get('Origin') != (public or 'http://' + host)
            ):
                return self.reply(403, '需要海豚界面的同源请求')
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 <= length <= 2 * 1024 * 1024:
                return self.reply(413, '请求过大')
            if length and self.headers.get_content_type() != 'application/x-www-form-urlencoded':
                return self.reply(415, '仅支持表单参数')
            data = self.rfile.read(length) if length else None
            params = parse_qs(
                query + '&' + (data or b'').decode(), keep_blank_values=True, max_num_fields=256
            )
            route = path[len(ROOT) :]
            native_trigger = route.endswith(
                ('/executors/start-workflow-instance', '/schedules', '/executors/execute')
            )
            protected = {
                flow['code']
                for flow in self.server.web.etl.flows
                if not (native_trigger and flow.get('native'))
            }
            if not permitted(self.command, route, client.project, protected, params):
                return self.reply(
                    403, '该操作未开放。绑定的工作流请从「数据批次」运行，请新建工作流进行设计。'
                )
            if route == 'log/detail' and not params.get('taskInstanceId'):
                return self.reply(502, '缺少可核对的项目任务。')
            if not dolphin_scope.owned(client, self.command, route, protected, params):
                return self.reply(403, '无法核对项目、对象归属或绑定状态。')
            if self.command != 'GET' and not self.authorized():
                return self.reply(403, '登录已失效')
            target = self.path[len(ROOT) :]
            headers = {
                'token': client.token,
                'Content-Type': 'application/x-www-form-urlencoded',
                'language': 'zh_CN',
            }
            mime = 'application/json'
        factory = http.client.HTTPSConnection if client.url.scheme == 'https' else http.client.HTTPConnection
        conn = factory(client.url.hostname, client.url.port, timeout=20)
        try:
            conn.request(self.command, client.url.path + '/' + target, body=data, headers=headers)
            upstream = conn.getresponse()
            body = upstream.read(MAX_RESPONSE + 1)
            if upstream.status not in (200, 201) or len(body) > MAX_RESPONSE:
                return self.reply(502, '海豚未返回有效结果，请核对原记录')
        finally:
            conn.close()
        if not self.authorized():
            return self.reply(403, '登录已失效')
        if mime == 'text/html':
            flows = self.server.web.etl.flows
            bindings = ','.join(f'{f["code"]}:{f["id"]}' for f in flows)
            native_ids = ','.join(f['id'] for f in flows if f.get('native'))
            parent = getattr(self, 'parent_origin', '')
            skin = (
                f'<link rel="stylesheet" href="{UI}dab.css">'
                f'<script src="{UI}dab.js" data-parent="{self.server.web.server_port}" data-parent-origin="{parent}" data-bindings="{bindings}" data-native="{native_ids}"></script>'
            )
            body = body.replace(b'</head>', skin.encode() + b'</head>')
        elif not page:
            response = json.loads(body)
            if not isinstance(response, dict) or not dolphin_scope.restrict(response, route, client.project):
                return self.reply(403, '海豚返回了未授权对象。')
            body = json.dumps(response, ensure_ascii=False).encode()
            if not isinstance(response, dict) or client.token.encode() in body:
                return self.reply(502, '无法显示此响应')
        self.reply(200, body, mime)

    def do_GET(self):
        try:
            self.handle_call()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (OSError, ValueError, http.client.HTTPException, RecursionError):
            self.reply(502, '海豚连接中断，请先核对原记录')

    do_POST = do_PUT = do_DELETE = do_GET
