import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dataforge import storage as s
from dataforge.evaluation import experiments


class DeleteTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(s, 'DATA', Path(root)))
        s.init()
        for key, status in [('a', 'completed'), ('b', 'failed'), ('c', 'running'), ('d', 'queued')]:
            s.put('experiments', dict(id=key, status=status, batch_id='batch'))
            with s.connect() as db:
                db.execute("INSERT INTO trials VALUES (?, 'ds','task','model',1,'{}')", (key,))

    def test_atomic(self):
        for ids in [['a', 'c'], ['a', 'd'], ['a', 'missing'], [], ['a', 'a']]:
            with self.assertRaises(ValueError):
                experiments.delete_experiments(ids)
        with s.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM trials').fetchone()[0], 4)
        self.assertEqual(experiments.delete_experiments(['a', 'b']), {'count': 2})
        with s.connect() as db:
            for query in ['SELECT id FROM objects', 'SELECT experiment FROM trials']:
                self.assertEqual({r[0] for r in db.execute(query)}, {'c', 'd'})
