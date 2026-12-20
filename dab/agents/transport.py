"""Stateless Streamable HTTP and versioned JSON endpoints for the same scoped tools."""

import json
from urllib.parse import urlparse

from dab.scenarios.bridge import PROTOCOLS

from . import harness, registry
from .workspace import Forbidden, Unauthorized

MCP = '/mcp/lab'
REST = '/api/v1/'
MAX_BYTES = 10_000_000


def web(hub, owner, path, body):
    handlers = {
        'connections': hub.issue,
        'revoke': hub.revoke,
        'decide': hub.decide,
        'chat': lambda key, b: harness.start(hub, key, b),
        'stop': lambda key, b: harness.stop(hub, key, b),
        'reset': lambda key, b: hub.reset(key),
    }
    name = path.removeprefix('/api/agents/')
    if name not in handlers:
        raise ValueError('助手操作不存在')
    return handlers[name](owner, body)


def _error(ident, code, message):
    return dict(jsonrpc='2.0', id=ident, error={'code': code, 'message': message})


def rpc(hub, grant, req):
    if not isinstance(req, dict) or req.get('jsonrpc') != '2.0' or not isinstance(req.get('method'), str):
        return 400, _error(None, -32600, 'Invalid Request')
    method = req['method']
    if 'id' not in req and method.startswith('notifications/'):
        return 202, b''
    ident = req.get('id')
    if type(ident) not in (int, str):
        return 400, _error(None, -32600, 'Invalid Request')
    args = req.get('params', {})
    if not isinstance(args, dict):
        return 200, _error(ident, -32602, 'Invalid params')
    if method == 'initialize':
        version = args.get('protocolVersion')
        result = dict(
            protocolVersion=version if version in PROTOCOLS else PROTOCOLS[0],
            capabilities={'tools': {}},
            serverInfo=dict(name='dab-lab', version='1.0.0'),
        )
    elif method == 'ping':
        result = {}
    elif method == 'tools/list':
        result = {'tools': [t.public() for t in registry.visible(grant).values()]}
    elif method == 'tools/call':
        name = args.get('name')
        if not isinstance(name, str) or name not in registry.visible(grant):
            return 200, _error(ident, -32602, 'Unknown tool')
        try:
            output = hub.dispatch(grant, name, args.get('arguments', {}))
            result = dict(
                isError=False,
                structuredContent=output,
                content=[{'type': 'text', 'text': json.dumps(output, ensure_ascii=False)}],
            )
        except Unauthorized:
            raise
        except ValueError as exc:
            result = dict(isError=True, content=[{'type': 'text', 'text': str(exc)[:300]}])
    else:
        return 200, _error(ident, -32601, 'Method not found')
    return 200, dict(jsonrpc='2.0', id=ident, result=result)


def _reject_number(_):
    raise ValueError('Invalid number')


def handle(handler):
    headers, path = handler.headers, urlparse(handler.path).path
    hub = handler.server.agents
    post = handler.command == 'POST'
    if not handler.allowed() or headers.get('Sec-Fetch-Site', 'same-origin') != 'same-origin':
        return handler.send(403, {'error': '仅允许本机同源请求'})
    if path == MCP and not post:
        return handler.send(405, {'error': '请使用 POST'})
    try:
        scheme, _, token = headers.get('Authorization', '').partition(' ')
        if (
            scheme.lower() != 'bearer'
            or not 1 <= len(token) <= 128
            or len(headers.get_all('Authorization')) != 1
        ):
            raise Unauthorized('需要有效的智能体令牌')
        grant = hub.lookup(token)
        if not post:
            if path == REST + 'tools':
                return handler.send(200, {'tools': [t.public() for t in registry.visible(grant).values()]})
            if path == REST + 'openapi.json':
                spec = registry.openapi(grant)
                spec['servers'] = [{'url': 'http://' + headers['Host']}]
                return handler.send(200, spec)
            return handler.send(404, {'error': '接口不存在'})
        if headers.get_content_type() != 'application/json':
            return handler.send(415, {'error': '需要 application/json'})
        if path == MCP and headers.get('MCP-Protocol-Version', PROTOCOLS[0]) not in PROTOCOLS:
            return handler.send(400, {'error': 'MCP 版本不受支持'})
        size = int(headers.get('Content-Length', '0'))
        if 'Transfer-Encoding' in headers or not 1 <= size <= MAX_BYTES:
            return handler.send(413, {'error': '请求需要指定大小，最多 10 MB'})
        try:
            body = json.loads(handler.rfile.read(size), parse_constant=_reject_number)
        except (ValueError, RecursionError):
            return handler.send(
                400, _error(None, -32700, 'Parse error') if path == MCP else {'error': '无效 JSON'}
            )
        hub.require(grant)
        if path == MCP:
            return handler.send(*rpc(hub, grant, body))
        if path.startswith(REST + 'tools/'):
            return handler.send(200, hub.dispatch(grant, path.removeprefix(REST + 'tools/'), body))
        return handler.send(404, {'error': '接口不存在'})
    except Unauthorized as exc:
        return handler.send(401, {'error': str(exc)})
    except Forbidden as exc:
        return handler.send(403, {'error': str(exc)})
    except (ValueError, RecursionError) as exc:
        return handler.send(400, {'error': str(exc)[:300]})
    except Exception:
        return handler.send(500, {'error': '无法完成工具调用'})
