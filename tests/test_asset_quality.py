"""Quality checks include the last input row and do not disclose offending values."""

import json
import secrets
import unittest
from unittest.mock import patch

from dataforge.assets import files, quality, transforms
from dataforge.web.auth import Denied
from tests import test_project_recipes


class AssetQuality(unittest.TestCase):
    setUp = test_project_recipes.ProjectRecipes.setUp
    request = test_project_recipes.ProjectRecipes.request
    reviewed = test_project_recipes.ProjectRecipes.reviewed
    plan = test_project_recipes.ProjectRecipes.plan
    publish = test_project_recipes.ProjectRecipes.publish
    versions = test_project_recipes.ProjectRecipes.versions

    def prepare(self, data, rules=None):
        req = self.request(data=data)
        if rules is not None:
            req['dictionary'] = rules
        result = files.preview(self.ctx, req)
        body = dict(
            req,
            base_version=result['base_version'],
            review=result['review'],
            submission_id=secrets.token_hex(16),
        )
        return body, result['quality']

    def read(self, version):
        return quality.report(self.ctx, None, self.pid, version)

    def test_block_on_last_row_duplicates_missing_enum_and_type_no_values(self):
        raw = b'order,amount,state\n' + b''.join(f'{n},12,paid\n'.encode() for n in range(19999))
        body, result = self.prepare(
            raw + b'1,not-a-number,private-value\n',
            dict(
                order=dict(unique=True, level='block'), amount=dict(type='number'), state=dict(enum=['paid'])
            ),
        )
        self.assertTrue(result['blocked'])
        self.assertEqual({i['code'] for i in result['issues']}, {'duplicate', 'type', 'enum'})
        self.assertIn(20001, result['issues'][0]['lines'])
        self.assertNotIn('private-value', json.dumps(result))
        self.assertNotIn('not-a-number', json.dumps(result))
        with self.assertRaisesRegex(ValueError, '阻断'):
            files.save(self.ctx, body)
        with self.assertRaises(ValueError):
            files.save(self.ctx, dict(body, dictionary={}))
        self.assertFalse(self.versions())

    def test_warn_stats_and_publish_recheck_freshness(self):
        rules = dict(
            amount=dict(definition='净额', unit='元', owner='销售', max_missing=25),
            day=dict(type='date', max_age=2, level='block'),
        )
        raw = b'order,day,amount\n001,2026-01-01,2.5\n002,2026-01-02,\n'
        with patch.object(quality, 'today', return_value='2026-01-03'):
            body, result = self.prepare(raw, rules)
        self.assertFalse(result['blocked'])
        self.assertEqual(result['issues'][0]['code'], 'missing')
        self.assertEqual(result['columns']['amount']['missing_rate'], 0.5)
        self.assertEqual(result['columns']['order']['type'], 'text')
        with (
            patch.object(quality, 'today', return_value='2026-01-05'),
            self.assertRaisesRegex(ValueError, '阻断'),
        ):
            files.save(self.ctx, body)
        with patch.object(quality, 'today', return_value='2026-01-03'):
            saved = files.save(self.ctx, body)['version_id']
        detail = self.read(saved)
        self.assertEqual(detail['dictionary']['amount']['unit'], '元')
        self.assertEqual(detail['day'], '2026-01-03')
        self.assertEqual(detail['version_id'], saved)
        with self.assertRaises(Denied):
            quality.report(self.member, None, self.pid, saved)

    def test_previous_definition_applies_and_schema_impact_is_versioned(self):
        body, _ = self.prepare(
            b'order,units,price,state\n001,2,12,paid\n002,3,10,paid\n',
            {'order': dict(unique=True, definition='订单号', level='block')},
        )
        first = files.save(self.ctx, body)['version_id']
        draft = transforms.review(self.ctx, self.plan(first))
        second = self.publish(draft)['version_id']
        self.assertEqual(self.read(second)['dictionary']['order_id']['definition'], '订单号')
        self.assertEqual(self.read(second)['rows'], 2)
        body, result = self.prepare(b'order,units,price,state\n001,2,12,paid\n001,3,10,paid\n')
        self.assertTrue(result['blocked'])
        body, _ = self.prepare(b'order,units,price,region\n001,two,12,north\n')
        current = self.read(files.save(self.ctx, body)['version_id'])
        self.assertEqual(current['changes'], dict(added=['region'], removed=['state'], changed=['units']))
        self.assertEqual(current['base'], first)
        self.assertEqual([a['version_id'] for a in current['affected']], [second])
        self.assertEqual(self.read(first)['columns']['units']['type'], 'integer')

    def test_reject_invalid_dictionary_and_excessive_limits(self):
        for rule in [
            dict(type='money'),
            dict(unique=1),
            dict(max_missing=-1),
            dict(level='ignore'),
            dict(enum=['x'] * 100),
            dict(owner='x' * 150),
            dict(max_age=True),
            dict(sql='sum(x)'),
        ]:
            with self.assertRaises(ValueError):
                self.prepare(b'order\n0123\n', {'order': rule})
        with self.assertRaises(ValueError):
            self.prepare(b'order\n0123\n', {'missing': {}})
