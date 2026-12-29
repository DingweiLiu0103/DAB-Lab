"""A numeric, allowlisted alternative to the detailed, replayable offline report."""

import math

from .offline_report import ARCH, CSS, h, pct, seconds_value, table

SCOPES = {
    'starter': '双库试跑',
    'files': '文件型题集',
    'leaderboard': '榜单题集',
    'catalog': '仓库全题集',
    'leaderboard_sql': '榜单题集 · SQL 子集',
    'catalog_sql': '仓库题集 · SQL 子集',
    'subset': '自选子集',
}
MODES = {'on': '开启思考', 'off': '关闭思考', 'default': '接口默认', 'level': '指定思考等级'}


def _number(n):
    return n if type(n) in (int, float) and math.isfinite(n) else None


def build(report):
    """Only use literal labels, numbers and generated aliases. Never copy free text."""
    groups = []
    aliases = {}
    for g in report['groups']:
        models, pairs, names = [], [], {}
        for m in g['models']:
            key = m['model_id'], m.get('model'), m.get('version')
            # In a prompt comparison, both sides can refer to the same model.
            alias = aliases.setdefault(key, f'M{len(aliases) + 1}')
            names[m['model_id']] = alias
            metrics = {
                k: _number(m.get(k))
                for k in (
                    'passed',
                    'scored',
                    'total',
                    'pass1',
                    'stability',
                    'avg_seconds',
                    'avg_tokens',
                    'avg_cost',
                )
            }
            fields = list(m.get('invoice_fields', {}).values())
            valid = sum(f['scored'] for f in fields)
            models.append(
                {
                    'alias': alias,
                    **metrics,
                    'field_accuracy': sum(f['passed'] for f in fields) / valid if valid else None,
                }
            )
        for p in g.get('pairs', []):
            pairs.append(
                {
                    'baseline': names[p['baseline_id']],
                    'candidate': names[p['candidate_id']],
                    **{key: _number(p.get(key)) for key in ('wins', 'losses', 'ties', 'delta')},
                }
            )
        selection = g.get('question_scope') or {}
        label = SCOPES.get(selection.get('key'), '自定义题集')
        if g.get('grading_kind') == 'invoice':
            label = '票据识别'
        elif any(d.get('source') == 'demo' for d in g['scope']):
            label = '合成自测'
        elif g['scope'] and all(d.get('benchmark') for d in g['scope']):
            label = '公共基准自测'
        hints = selection.get('hints')
        groups.append(
            {
                'architecture': ARCH.get(g.get('architecture'), '混合架构'),
                'mode': MODES.get(g.get('thinking_mode'), '混合设置'),
                'scope': label,
                'hints': hints if hints in ('带提示', '无提示', '混合提示') else None,
                'python_tool': bool(g.get('python_tool')),
                'diagnostic': bool(g.get('diagnostic')),
                'questions': _number(g['question_count']),
                'datasets': len(g['scope']),
                'complete': g.get('complete') is True,
                'repeats': _number(g.get('repeats')),
                'models': models,
                'pairs': pairs,
            }
        )
    return {'format': 'dab-lab-summary-v1', 'groups': groups}


def render(doc):
    def number(n, digits):
        return f'{n:.{digits}f}' if n is not None else '—'

    html = [
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<title>DataForge · 评测摘要</title><style>' + CSS + '</style><body><main>',
        '<header><h1>评测摘要</h1><p>DataForge　·　模型名称已替换为代号，仅保留分组统计。</p></header>',
    ]
    for i, g in enumerate(doc['groups'], 1):
        labels = [
            g['architecture'],
            g['mode'],
            '启用 Python' if g['python_tool'] else '',
            g['scope'],
            g['hints'],
            f"{g['datasets']} 组 {g['questions']} 题",
            f"每题 {g['repeats']} 次",
            '完整判分' if g['complete'] else '部分结果',
            '诊断复跑' if g['diagnostic'] else '',
        ]
        html.append(f'<section><h2>{i}　{h(" · ".join(filter(None, labels)))}</h2>')
        invoice = g['scope'] == '票据识别'
        headers = [
            '模型',
            '通过 / 已评分',
            '整票全对率' if invoice else 'Pass@1',
            '字段准确率' if invoice else '重复一致率',
            '平均耗时（秒）',
            '平均 Token',
            '平均费用（美元）',
        ]
        html.append(
            table(
                headers,
                [
                    [
                        m['alias'],
                        f"{m['passed']} / {m['scored']}",
                        pct(m['pass1']),
                        pct(m['field_accuracy' if invoice else 'stability']),
                        seconds_value(m['avg_seconds'], 2),
                        number(m['avg_tokens'], 1),
                        number(m['avg_cost'], 6),
                    ]
                    for m in g['models']
                ],
            )
        )
        if g['pairs']:
            html.append(
                table(
                    ['候选 − 基线', '差值（百分点）', '提升题数', '持平题数', '退步题数'],
                    [
                        [
                            p['candidate'] + ' − ' + p['baseline'],
                            number(p['delta'] * 100 if p['delta'] is not None else None, 1),
                            str(p['wins']),
                            str(p['ties']),
                            str(p['losses']),
                        ]
                        for p in g['pairs']
                    ],
                )
            )
        html.append('</section>')
    html.append(
        '<footer>各数据集等权。缺少单价或完整用量时费用未知。仅供查看，无法用摘要复核原始判分。</footer></main></body></html>'
    )
    return ''.join(html)
