"""Real, disposable DolphinScheduler projects. Run only in this directory's compose cluster."""

import http.cookiejar
import json
import os
import secrets
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import psycopg

from dataforge import storage
from dataforge.etl import delivery, scoped
from dataforge.etl.dolphin import Unavailable
from dataforge.ingestion import selection
from dataforge.platform import migrate, projects
from dataforge.platform.access import ProjectContext
from dataforge.training import recipes
from dataforge.training.queue import Queue
from dataforge.web.auth import Accounts, Denied
from tests import test_order_paths
from tests import test_selection as example

sys.path.insert(0, '/demo')
import bootstrap as ds  # noqa: E402


def configure(path, data):
    path.write_text(json.dumps(data), encoding='utf8')


def provision(worker, review):
    ds.URL = f'http://ds{worker}:12345/dolphinscheduler'
    ds.cookies = http.cookiejar.CookieJar()
    ds.client = ds.build_opener(ds.ProxyHandler({}), ds.HTTPCookieProcessor(ds.cookies))
    ds.request('login', userName='admin', userPassword='dolphinscheduler123')
    suffix = worker + secrets.token_hex(4)
    tenant = 'tenant' + suffix
    service = 'svc' + suffix
    if ds.request('worker-groups/all') != [worker]:
        raise RuntimeError('unexpected worker group')
    row = ds.request('tenants', tenantCode=tenant, queueId=1, description='test')
    user = ds.request(
        'users/create',
        userName=service,
        userPassword=secrets.token_hex(8) + 'aB0!',
        email=service + '@example.invalid',
        tenantId=row['id'],
        state=1,
    )
    expiry = datetime.now(timezone.utc) + timedelta(days=1)

    def issue():
        return ds.request(
            'access-tokens',
            userId=user['id'],
            expireTime=expiry.strftime('%Y-%m-%d %H:%M:%S'),
            token=secrets.token_hex(16),
        )['token']

    token, replacement = issue(), issue()
    ds.cookies.clear()
    if ds.request('users/get-user-info', access=token)['userName'] != service:
        raise RuntimeError('unexpected service identity')
    project = ds.request('projects', access=token, projectName='P' + suffix)['code']
    flow = ds.publish(token, project, script=delivery.render(review), worker_group=worker)
    flow['selection'] = review['template']
    binding = dict(url=ds.URL, project=project, token=token, allow_http=True, workflows=[flow])
    return (
        binding,
        dict(
            service=service, tenant=tenant, worker=worker, staging='/' + worker, landing='/out-' + worker[0]
        ),
        replacement,
    )


def database(host, table, columns, rows):
    target = dict(host=host, port=5432, dbname='postgres')
    password = Path('/' + host + '/db').read_text()
    user = 'reader' + secrets.token_hex(4)
    credential = dict(user=user, password=secrets.token_hex(16))
    with psycopg.connect(**target, user='postgres', password=password, sslmode='verify-full') as db:
        db.execute(
            psycopg.sql.SQL('CREATE ROLE {} LOGIN PASSWORD {}').format(
                psycopg.sql.Identifier(user), psycopg.sql.Literal(credential['password'])
            )
        )
        fields = ','.join(c + (' text' if c in ('buyer', 'region') else ' integer') for c in columns)
        db.execute(f'DROP TABLE IF EXISTS public.{table}')
        db.execute(f'CREATE TABLE public.{table}({fields})')
        db.execute(f'GRANT SELECT ON public.{table} TO {user}')
        with db.cursor() as cur:
            cur.executemany(
                f'INSERT INTO public.{table} VALUES(' + ','.join(['%s'] * len(columns)) + ')', rows
            )
    return target, credential


class Delivery(test_order_paths.OrderPaths):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(storage, 'DATA', self.root / 'workspace'))
        storage.init()
        self.training = Queue(self.root / 'training')
        accounts = Accounts(storage.DATA, 8771)
        with storage.connect() as db:
            db.execute("INSERT INTO local_admin VALUES(1,'admin',X'00',X'00')")
            db.execute("INSERT INTO training_members VALUES('alice',X'00',X'00',1,1)")
        migrate.change('upgrade', accounts.path, self.training.path)
        self.ctx = self.admin = ProjectContext('admin', True, False)
        self.first = self.pid = projects.index(self.ctx)['projects'][0]['id']
        self.args = dict(project_id=self.pid, revision=1)
        self.raw = recipes.csv_bytes(example.COLUMNS, example.ROWS)
        self.config = Path(os.environ['DATAFORGE_SOURCES_FILE'])

    def prepare(self, mode):
        specs, endpoints, vault = [], {}, {}
        for host in ['sales', 'buyers'] if mode == 'pair' else ['sales'] if mode != 'file' else []:
            if mode == 'single':
                table, columns, rows = 'all_orders', example.COLUMNS, example.ROWS
            elif host == 'sales':
                table, columns, rows = host, example.BASE, [[r[0], *r[2:]] for r in example.ROWS]
            else:
                table, columns, rows = host, ['buyer', 'region'], example.BUYERS
            target, secret = database(host, table, columns, rows)
            endpoints[host] = target
            vault[host] = dict(target=target, **secret)
            specs.append(
                dict(
                    id=host,
                    project=self.pid,
                    name=host,
                    kind='database',
                    connector='postgres',
                    endpoint=host,
                    credentials=[host],
                    tables={'public.' + table: columns},
                )
            )
        if mode in ('file', 'hybrid'):
            columns, rows = (
                (example.COLUMNS, example.ROWS) if mode == 'file' else (['buyer', 'region'], example.BUYERS)
            )
            specs.append(example.Selections.file(self, 'lookup', columns, rows))
        configure(Path(os.environ['DATAFORGE_SOURCE_SECRETS']), vault)
        body = example.Selections.plan(self, *specs, endpoints=endpoints)
        review = selection.preview(self.ctx, body)
        self.assertTrue(review['valid'])
        self.assertEqual(review['sha256'][:12], 'c0e332aa3ece')
        for spec, item in zip(specs, body['inputs'], strict=True):
            if spec['connector'] == 'postgres':
                host = spec['id']
                account = dict(vault[host], source=host, tables=spec['tables'])
                account.update(account.pop('target'))
                configure(Path('/run/dab-readers') / (item['version'] + '.json'), account)
        return review, dict(inputs=body['inputs'], output=body['output'], order='days', proof=review['proof'])

    def wait_batch(self, batch):
        for _ in range(90):
            time.sleep(2)
            try:
                batch = self.write(self.ctx, 'refresh', id=batch['id'])
            except Unavailable:
                # A newly assigned instance ID may precede its global parameters.
                continue
            if batch['state'] not in ('running', 'pending', 'unknown'):
                return batch
        self.fail('batch timed out')

    def execute(self, mode):
        if mode == 'upload':
            self.test_uploaded_orders()
            print('PASS upload', flush=True)
            return
        review, selected = self.prepare('hybrid' if mode == 'pipeline' else mode)
        worker = 'beta' if mode == 'file' else 'alpha'
        binding, mapping, replacement = provision(worker, review)
        path = self.root / 'flow.json'
        configure(path, binding)
        links = Path(os.environ['DATAFORGE_ETL_PROJECTS_FILE'])
        mappings = {self.pid: dict(mapping, config=str(path))}
        if mode == 'pair':
            other = projects.write(self.admin, self.training, 'create', {'name': 'Other'})['project_id']
            second, other_mapping, _ = provision('beta', review)
            other_path = self.root / 'other.json'
            configure(other_path, second)
            mappings[other] = dict(other_mapping, config=str(other_path))
            # The other instance cannot authenticate this project's token.
            with self.assertRaises((RuntimeError, HTTPError)):
                ds.request('users/get-user-info', access=binding['token'])
            for invalid in (dict(tenant='wrongtenant'), dict(service='wrongservice')):
                configure(links, {self.pid: dict(mappings[self.pid], **invalid), other: mappings[other]})
                with self.assertRaisesRegex(ValueError, '服务账号'):
                    self.write(
                        self.ctx, 'design', workflow='orders', version=binding['workflows'][0]['version']
                    )
        configure(links, mappings)
        flow = binding['workflows'][0]
        args = dict(workflow='orders', version=flow['version'])
        proposal = self.write(self.ctx, 'design', **args)
        args['proof'] = proposal['proof']
        self.write(self.ctx, 'publish', **args)
        self.assertTrue(binding['token'] != replacement)
        configure(path, dict(binding, token=replacement))
        if mode == 'pair':
            ref = Path('/run/dab-readers') / (selected['inputs'][1]['version'] + '.json')
            original = json.loads(ref.read_text())
            configure(ref, dict(original, password=secrets.token_hex(24)))
        batch = self.write(self.ctx, 'start', **args, date='2026-01-03', selection=selected)
        if mode == 'pair':
            with self.assertRaises(Denied):
                scoped.write(self.ctx, dict(project_id=other, revision=1, action='refresh', id=batch['id']))
            self.assertEqual(scoped.listing(self.ctx, other)['runs'], [])
        print(mode, batch['state'], flush=True)
        if mode == 'pair':
            failed = self.wait_batch(batch)
            self.assertEqual(failed['state'], 'failed')
            with self.assertRaises(ValueError):
                self.write(self.ctx, 'register', id=failed['id'])
            configure(ref, original)
            batch = self.write(self.ctx, 'retry', id=failed['id'])
            self.assertEqual(batch['attempt'], 2)
            self.assertEqual(self.write(self.ctx, 'retry', id=failed['id'])['id'], batch['id'])
            print('PASS failed reader and explicit retry', flush=True)
        batch = self.wait_batch(batch)
        self.assertEqual(batch['state'], 'ready')
        result = self.write(self.ctx, 'register', id=batch['id'])
        self.assertEqual(result, self.write(self.ctx, 'register', id=batch['id']))
        if mode == 'pipeline':
            from tests.test_pipelines import Pipeline

            stage = Pipeline()
            stage.ctx, stage.q, stage.pid = self.ctx, self.training, self.pid
            stage.prepare(result['version_id'])
            stage.exercise()
        else:
            self.verify_both(result['version_id'])
        print('PASS', mode, flush=True)


if __name__ == '__main__':
    os.umask(0o077)
    ca = Path('/tmp/.postgresql/root.crt')
    ca.parent.mkdir()
    ca.write_bytes(Path(os.environ['PGSSLROOTCERT']).read_bytes())
    for mode in sys.argv[1:] or ('pair', 'file', 'single', 'hybrid', 'upload', 'pipeline'):
        case = Delivery()
        try:
            case.setUp()
            case.execute(mode)
        finally:
            case.doCleanups()
