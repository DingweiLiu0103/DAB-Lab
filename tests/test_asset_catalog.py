"""Rebuild project views from synthetic records without changing either source database."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dataforge import storage
from dataforge.assets import catalog
from dataforge.platform import migrate, projects
from dataforge.platform.access import ProjectContext
from dataforge.training.queue import Queue
from dataforge.web.auth import Accounts, Denied


class AssetCatalogTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(storage, 'DATA', root))
        storage.init()
        accounts = Accounts(root, 8771)
        self.queue = Queue(root)
        with storage.connect() as db:
            db.execute("INSERT INTO local_admin VALUES(1,'admin',X'00',X'00')")
            db.execute("INSERT INTO training_members VALUES('alice',X'00',X'00',1,1)")
        migrate.change('upgrade', accounts.path, self.queue.path)
        self.admin = ProjectContext('admin', True, False)
        self.alice = ProjectContext('alice', False, False)
        self.pid = projects.index(self.admin)['projects'][0]['id']
        self.mine = projects.index(self.alice)['projects'][0]['id']
        self.data = b'amount,y\n240,1\n'
        self.digest = hashlib.sha256(self.data).hexdigest()
        self.weight = hashlib.sha256(b'weights').hexdigest()
        with self.queue.open(True) as db:
            for key, owner in (('original', 'alice'), ('derived', 'alice'), ('admin-data', '')):
                db.execute(
                    "INSERT INTO datasets VALUES(?,?,?,'csv',1,?,?)",
                    (key, owner, key, self.digest, self.data),
                )
            lineage = dict(
                source_id='original',
                source_sha256=self.digest,
                sha256=self.digest,
                version='c' * 64,
                plan={'target': 'y'},
            )
            db.execute("INSERT INTO dataset_plans VALUES('derived',?)", (json.dumps(lineage),))
            config = dict(name='Fit', dataset_id='derived', sha256=self.digest, workbench=lineage)
            db.execute(
                """INSERT INTO jobs(id,owner,status,created,config,validation,artifact) VALUES(
                'fit','alice','done',1,?,?,?)""",
                (json.dumps(config), json.dumps(dict(split_sha256='a' * 64)), b'weights'),
            )
            report = dict(
                name='Test',
                job_id='fit',
                dataset_id='original',
                model_sha256=self.weight,
                data_sha256=self.digest,
            )
            db.execute(
                "INSERT INTO assessments VALUES('eval','alice',1,?,?,?)",
                (
                    json.dumps(report),
                    json.dumps(dict(report, comparison=dict(protocol='independent-v1'))),
                    'private sample',
                ),
            )
        self.model = dict(id='m', name='Endpoint', secret='synthetic-secret', base_url='private-path')
        self.bank = dict(
            id='q', name='Questions', revision='rev1', tasks=[dict(id='a', answer='secret answer')]
        )
        self.manifest = dict(datasets=[self.bank], system_prompt='hidden-prompt')
        for kind, payload in [
            ('models', self.model),
            ('datasets', dict(self.bank, created_at='yesterday')),
            (
                'experiments',
                dict(
                    id='r',
                    name='Report',
                    models=[self.model],
                    status='done',
                    manifest=self.manifest,
                    protocol_hash=storage.digest(self.manifest),
                ),
            ),
        ]:
            storage.put(kind, payload)

    def read(self, ctx=None, project=None):
        return catalog.build(ctx or self.admin, self.queue, project or self.pid)

    def test_counts_parent_evidence_and_idempotent_read_only_rebuild(self):
        paths = (storage.DATA / 'state.sqlite', self.queue.path)
        before = [p.read_bytes() for p in paths]
        admin = self.read()
        self.assertEqual(admin['counts'], dict(training_data=1, question_set=1, connection=1, experiment=1))
        self.assertEqual(admin, self.read())
        for private in (
            'synthetic-secret',
            'private-path',
            'secret answer',
            'hidden-prompt',
            '240,1',
            'private sample',
        ):
            self.assertNotIn(private, json.dumps(admin))
        self.assertEqual([p.read_bytes() for p in paths], before)
        self.assertEqual(len({a['version_id'] for a in admin['assets']}), 4)
        by_id = {r['native_id']: r for r in admin['assets']}
        self.assertEqual(by_id['r']['protocol'], storage.digest(self.manifest))
        self.assertEqual(set(by_id['r']['parents']), {by_id['m']['version_id'], by_id['q']['version_id']})
        self.assertEqual(by_id['q']['revision'], 'rev1')
        self.assertIsNone(by_id['q']['original'])
        self.assertEqual(len(catalog.build(self.admin, None, self.pid)['assets']), 3)

    def test_stale_or_missing_input_must_not_resolve_to_latest(self):
        old = next(a for a in self.read()['assets'] if a['kind'] == 'experiment')
        storage.put('models', dict(self.model, secret='changed'))
        storage.put('datasets', dict(self.bank, tasks=[]))
        report = next(a for a in self.read()['assets'] if a['kind'] == 'experiment')
        self.assertEqual(report['version_id'], old['version_id'])
        self.assertFalse(set(report['parents']) & {a['version_id'] for a in self.read()['assets']})
        self.assertEqual(report['parents'], old['parents'])
        with self.assertRaises(Denied):
            self.read(self.alice)

    def test_training_artifact_report_and_lineage(self):
        page = self.read(self.alice, self.mine)
        self.assertEqual(page['counts'], dict(training_data=2, weights=1, assessment=1))
        assets = {r['native_id']: r for r in page['assets']}
        derived = assets['derived']
        self.assertEqual(derived['parents'], [assets['original']['version_id']])
        self.assertEqual(derived['recipe'], 'c' * 64)
        self.assertEqual(assets['fit']['split'], 'a' * 64)
        self.assertEqual(assets['fit']['content'], self.weight)
        self.assertEqual(assets['fit']['parents'], [derived['version_id']])
        self.assertEqual(
            set(assets['eval']['parents']), {assets['fit']['version_id'], assets['original']['version_id']}
        )
        with self.queue.open(True) as db:
            db.execute("DELETE FROM datasets WHERE id='derived'")
            db.execute("UPDATE jobs SET artifact=X'01'")
        changed = {r['native_id']: r for r in self.read(self.alice, self.mine)['assets']}
        self.assertNotIn(changed['fit']['version_id'], changed['eval']['parents'])
        self.assertFalse(changed['fit']['parents'])

    def test_corrupt_source_cannot_be_linked_by_stale_stored_hash(self):
        with self.queue.open(True) as db:
            db.execute("UPDATE datasets SET data=X'FF' WHERE id='derived'")
        assets = {r['native_id']: r for r in self.read(self.alice, self.mine)['assets']}
        self.assertFalse(assets['fit']['parents'])
        self.assertFalse(assets['derived']['parents'])
        self.assertIsNone(assets['derived']['original'])
        self.assertIsNone(assets['derived']['recipe'])

    def test_report_evidence_survives_removal_without_rebinding(self):
        with self.queue.open(True) as db:
            db.execute("DELETE FROM datasets WHERE owner='alice'")
        assets = {a['native_id']: a for a in self.read(self.alice, self.mine)['assets']}
        model = assets['fit']['report']
        self.assertEqual(model['kind'], 'validation')
        self.assertEqual(model['input'], self.digest)
        self.assertEqual(assets['fit']['parents'], [])
        self.assertEqual(
            assets['eval']['report'], dict(kind='assessment', input=self.digest, model=self.weight)
        )
        self.assertNotIn('private sample', str(assets))

    def test_frozen_experiment_routing_and_selected_projection(self):
        source = 'b' * 64
        subset = dict(
            self.bank,
            project_source=dict(project_id=self.pid, version=source),
            retest_source=dict(experiment_id='orig'),
        )
        manifest = dict(self.manifest, datasets=[subset])
        storage.patch(
            'experiments',
            'r',
            dict(manifest=manifest, protocol_hash=storage.digest(manifest), batch_id='batch1'),
        )

        def report():
            return next(a for a in self.read()['assets'] if a['kind'] == 'experiment')

        asset = report()
        self.assertEqual(asset['report']['kind'], 'retest')
        self.assertEqual(asset['report']['batch_id'], 'batch1')
        self.assertIn(source, asset['parents'])
        self.assertEqual(asset['report']['inputs'][0]['name'], 'Questions')
        self.assertEqual(asset['report']['models'][0]['name'], 'Endpoint')
        self.assertNotIn('secret', str(asset))
        storage.patch('experiments', 'r', dict(grading_kind='benchmark'))
        self.assertEqual(report()['report']['kind'], 'benchmark')
        storage.patch('experiments', 'r', dict(protocol_hash='a' * 64))
        self.assertNotIn(source, report()['parents'])
        self.assertIsNone(report()['protocol'])

    def test_unverified_protocol_and_missing_split(self):
        storage.patch('experiments', 'r', dict(protocol_hash='0' * 64))
        report = next(a for a in self.read()['assets'] if a['kind'] == 'experiment')
        self.assertIsNone(report['protocol'])
        with self.queue.open(True) as db:
            db.execute("UPDATE jobs SET validation='null'")
        weight = next(a for a in self.read(self.alice, self.mine)['assets'] if a['kind'] == 'weights')
        self.assertIsNone(weight['split'])

    def test_team_cannot_discover_personal_sources(self):
        pid = projects.write(self.admin, self.queue, 'create', dict(name='Team'))['project_id']
        projects.write(
            self.admin,
            self.queue,
            'grant',
            dict(project_id=pid, revision=1, username='alice', permissions=['evaluate']),
        )
        entry = next(
            i for i in projects.view(self.alice, self.queue, self.mine)['items'] if i['kind'] == 'evaluate'
        )
        projects.write(self.alice, self.queue, 'share', dict(project_id=pid, revision=2, item_id=entry['id']))
        team = self.read(self.alice, pid)
        (report,) = team['assets']
        self.assertEqual(report['kind'], 'assessment')
        self.assertFalse(report['parents'])
        self.assertNotIn('private sample', json.dumps(team))
        self.assertNotEqual(report['native_id'], 'eval')
        self.assertNotIn(self.weight, json.dumps(team))
        self.assertEqual(report['report'], dict(kind='shared'))
        original = projects.require

        def revoke(ctx, project, **kwargs):
            if ctx == self.alice and 'db' not in kwargs:
                projects.write(
                    self.admin, self.queue, 'revoke', dict(project_id=pid, revision=3, username='alice')
                )
            return original(ctx, project, **kwargs)

        with patch.object(projects, 'require', revoke), self.assertRaises(Denied):
            self.read(self.alice, pid)
        with self.assertRaises(Denied):
            self.read(self.alice, pid)
