"""Independent comparison uses saved trainer evidence, without loading model artifacts."""

import importlib.util
import json
import tempfile
import time
import unittest
from uuid import uuid4

from dataforge.training import assessments
from dataforge.training.queue import Queue


def regression(**fields):
    report = dict(
        job_id='a' * 32,
        algorithm='ridge',
        task='regression',
        samples=3,
        metrics=dict(mae=1, rmse=2, r2=None),
        training_sha256='1' * 64,
        data_sha256='2' * 64,
        model_sha256='3' * 64,
        dataset_id=None,
        independence=dict(train=dict(rows=0), validation=dict(rows=0)),
        comparison=dict(protocol='independent-v1', rows_sha256='4' * 64, target='price', quantile=None),
    )
    report.update(fields)
    return report


class AssessmentTests(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.queue = Queue(self.root)

    def save(self, report, owner='alice', actual=None):
        ident = uuid4().hex
        rows = dict(actual=[1] * report['samples'] if actual is None else actual)
        result = json.dumps(dict(evaluation=report, sample_rows=rows))
        with self.queue.open(True) as db:
            db.execute(
                "INSERT OR IGNORE INTO jobs(id,config,status,owner) VALUES(?,?,'done',?)",
                (report['job_id'], '{"name":"demo"}', owner),
            )
            db.execute(
                "INSERT INTO previews VALUES(?,?,?,'done','{}',NULL,?)", (ident, owner, time.time(), result)
            )
        return assessments.save(self.queue, ident, owner)['id']

    def pair(self, a, b, **kwargs):
        return assessments.compare(self.queue, self.save(a), self.save(b, **kwargs), 'alice')

    def blocked(self, result, reason):
        self.assertIn(reason, result['reason'])
        self.assertEqual(result['delta'], {})
        self.assertTrue(result['metrics'])
        for item in result['metrics'].values():
            self.assertFalse(item['comparable'])
            self.assertTrue(item['reason'])
        self.assertNotIn('rank', result)

    def test_saved_pair_survives_restart_reverses_delta_and_excludes_undefined_metric(self):
        a = self.save(regression())
        b = self.save(regression(metrics=dict(mae=0.75, rmse=1.5, r2=None)))
        with self.queue.open(True) as db:
            db.execute('DELETE FROM jobs')
            db.execute('DELETE FROM previews')
        queue = Queue(self.root)
        result = assessments.compare(queue, a, b, 'alice')
        self.assertEqual(result['delta'], dict(mae=-0.25, rmse=-0.5))
        self.assertTrue(result['metrics']['mae']['comparable'])
        self.assertFalse(result['metrics']['r2']['comparable'])
        self.assertTrue(result['metrics']['r2']['reason'])
        self.assertEqual(assessments.compare(queue, b, a, '')['delta'], dict(mae=0.25, rmse=0.5))
        for private in ('actual', 'predicted', 'owner', 'rows_sha256', 'target_sha256'):
            self.assertNotIn(private, json.dumps(result))

    def test_denies_either_inaccessible_report_same_id_and_deleted_report(self):
        a = self.save(regression())
        b = self.save(regression(job_id='b' * 32), 'bob')
        self.assertTrue(assessments.compare(self.queue, a, b, '')['delta'])
        for first, second in [(a, a), (a, b), (b, a), (a, 'f' * 32)]:
            with self.assertRaises(ValueError):
                assessments.compare(self.queue, first, second, 'alice')
        assessments.remove(self.queue, b, 'bob')
        with self.assertRaises(ValueError):
            assessments.compare(self.queue, a, b, '')

    def test_missing_legacy_evidence_unknown_source_or_incompatible_test_range(self):
        facts = regression()['comparison']
        for changes, reason in [
            (dict(comparison={}), '证据'),
            (dict(comparison=dict(facts, protocol='another')), '口径'),
            (dict(data_sha256=''), '指纹'),
            (dict(data_sha256='f' * 64), '版本'),
            (dict(dataset_id='d' * 32), '版本'),
            (dict(samples=4), '样本数'),
            (dict(comparison=dict(facts, target='tax')), '目标'),
            (dict(comparison=dict(facts, target=None)), '目标'),
            (dict(comparison=dict(facts, rows_sha256='5' * 64)), '行序'),
            (dict(independence={}), '重叠'),
            (dict(independence=dict(train=dict(rows=1), validation=dict(rows=0))), '重复'),
        ]:
            with self.subTest(changes=changes):
                self.blocked(self.pair(regression(), regression(**changes)), reason)
        self.blocked(self.pair(regression(), regression(), actual=[1, 0, 1]), '真实')
        unknown = regression()
        del unknown['dataset_id']
        self.blocked(self.pair(unknown, unknown), '来源')
        missing = [self.save(regression(), actual=[]) for _ in range(2)]
        self.blocked(assessments.compare(self.queue, *missing, 'alice'), '真实')

    def test_quantile_and_unknown_metrics_are_not_silently_compared(self):
        a = regression(algorithm='quantile_reg', metrics=dict(pinball=0.2, mae=1, custom=2))
        a['comparison']['quantile'] = 0.25
        b = dict(a, comparison=dict(a['comparison'], quantile=0.75))
        self.blocked(self.pair(a, b), '分位数')
        result = self.pair(a, a)
        self.assertEqual(result['delta'], dict(mae=0, pinball=0))
        self.assertFalse(result['metrics']['custom']['comparable'])

    def test_same_noise_count_needs_identical_excluded_rows_and_representation(self):
        a = regression(
            algorithm='kmeans', task='clustering', noise=1, samples=5, metrics=dict(silhouette=0.3)
        )
        facts = a['comparison'] = dict(a['comparison'], representation='6' * 64, noise_sha256='7' * 64)
        for changed, reason in [
            (dict(noise_sha256='8' * 64), '噪声'),
            (dict(noise_sha256=None), '噪声'),
            (dict(representation='8' * 64), '特征'),
        ]:
            self.blocked(self.pair(a, dict(a, comparison=dict(facts, **changed))), reason)
        self.assertEqual(self.pair(a, a)['delta'], dict(silhouette=0))

    def test_reduction_dimensions_and_anomaly_only_description(self):
        a = regression(algorithm='pca', task='reduction', metrics=dict(reconstruction_mse=0.1))
        facts = a['comparison'] = dict(a['comparison'], representation='6' * 64, dimensions=2)
        self.assertEqual(self.pair(a, a)['delta'], dict(reconstruction_mse=0))
        for dims in (1, None):
            self.blocked(self.pair(a, dict(a, comparison=dict(facts, dimensions=dims))), '维数')
        anomaly = regression(algorithm='isolation_forest', task='anomaly', metrics=dict(outlier_rate=0.2))
        self.blocked(self.pair(anomaly, anomaly), '无异常真值')
        self.blocked(self.pair(a, anomaly), '任务')

    def test_class_mapping_f1_denominator_and_locked_threshold_are_checked_separately(self):
        point = dict(positive='yes', kind='probability', value=0.8, split_sha256='5' * 64)
        a = regression(
            task='classification',
            algorithm='logistic',
            classes=['no', 'yes'],
            metrics=dict(accuracy=1, macro_f1=1),
            matrix=[[0, 0], [0, 3]],
            locked=dict(threshold=point, metrics=dict(accuracy=1), matrix=[[0, 0], [0, 3]]),
        )
        self.assertEqual(self.pair(a, a, actual=[1, 1, 1])['locked']['delta'], dict(accuracy=0))
        b = dict(a, matrix=[[0, 0], [1, 2]], metrics=dict(accuracy=2 / 3, macro_f1=0.4))
        b['locked'] = dict(a['locked'], threshold=dict(point, value=0.9))
        result = self.pair(a, b)
        self.assertAlmostEqual(result['delta']['accuracy'], -1 / 3)
        self.assertIn('分母', result['metrics']['macro_f1']['reason'])
        self.assertNotIn('macro_f1', result['delta'])
        self.blocked(result['locked'], '阈值')
        del b['locked']
        self.blocked(self.pair(a, b)['locked'], '阈值')
        b['classes'] = ['yes', 'no']
        self.blocked(self.pair(a, b, actual=[0, 0, 0]), '类别')

    def test_class_score_kind_and_missing_ranking_evidence_do_not_affect_accuracy(self):
        a = regression(
            task='classification',
            algorithm='logistic',
            classes=['no', 'yes'],
            metrics=dict(accuracy=1, macro_auc=1, macro_ap=1),
            matrix=[[1, 0], [0, 2]],
            ranking=dict(kind='probability'),
        )
        for ranking in (dict(kind='margin'), {}):
            first, second = [self.save(r, actual=[0, 1, 1]) for r in (a, dict(a, ranking=ranking))]
            result = assessments.compare(self.queue, first, second, 'alice')
            self.assertEqual(result['delta'], {'accuracy': 0})
            self.assertIn('分数', result['metrics']['macro_auc']['reason'])
            self.assertFalse(result['metrics']['macro_ap']['comparable'])

    @unittest.skipUnless(importlib.util.find_spec('numpy') and importlib.util.find_spec('PIL'), 'trainer')
    def test_input_evidence_records_order_and_fitted_representation_without_raw_rows(self):
        from dataforge.training.catalog import CATALOG
        from dataforge.training.inference import inputs

        def evidence(data, mean=0.0):
            summary = {}
            meta = dict(columns=['x'], mean=[mean], scale=[1])
            inputs(data, CATALOG['kmeans'], meta, True, summary)
            return summary['comparison']

        first = evidence(b'x\n123456789\n6')
        reversed_rows = evidence(b'x\n6\n123456789')
        changed = evidence(b'x\n123456789\n6', 1.0)
        self.assertNotEqual(first['rows_sha256'], reversed_rows['rows_sha256'])
        self.assertEqual(first['rows_sha256'], changed['rows_sha256'])
        self.assertNotEqual(first['representation'], changed['representation'])
        self.assertNotIn('123456789', json.dumps(first))
