"""Local streaming model fixture. Only listen inside the disposable web container."""

import json
import time
from http.server import BaseHTTPRequestHandler, HTTPServer


class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if not body.get('stream') or body['model'] != 'proxy-test':
            self.send_error(400)
            return
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        for part in ('First segment', ' and second segment', ''):
            payload = dict(
                choices=[dict(index=0, delta=dict(content=part), finish_reason=None if part else 'stop')]
            )
            self.wfile.write(b'data: ' + json.dumps(payload).encode() + b'\n\n')
            self.wfile.flush()
            if part == 'First segment':
                time.sleep(2)
        self.wfile.write(b'data: [DONE]\n\n')


HTTPServer(('127.0.0.1', 9001), Model).serve_forever()
