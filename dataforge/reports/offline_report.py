"""Export a saved batch as self-contained HTML plus a machine-readable summary."""

import argparse
import hashlib
import json
import re
import sqlite3
import tempfile
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path

from dataforge import env as runtime_env
from dataforge.paths import DEFAULT_RUNTIME, OFFICIAL, RUNTIME

from . import analysis_report

ARCH = {
    'single': 'Single-Pass SQL',
    'react': 'ReAct',
    'plan': 'Plan-and-Execute',
    'vision': 'Direct LLM',
    'text': '文本直答',
}
CSS = """
*{box-sizing:border-box}body{margin:0;background:#f5f6f9;color:#182941;
font:15px/1.65 system-ui,"Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1110px;margin:auto;padding:36px 26px 80px}
header,section{margin:0 0 30px}header{border-top:3px solid #233e68;padding-top:16px}
header>div{display:flex;justify-content:space-between;color:#526678;font-size:13px}
h1{font-size:30px;letter-spacing:-.6px;line-height:1.38;margin:25px 0 6px}h2{font-size:18px;margin:0 0 12px}
h3{font-size:15px;margin:0 0 6px}p{margin:6px 0 12px}small,footer,.note{font-size:13px;color:#556578}
.frame,article{background:white;border:1px solid #dce2eb;border-radius:8px;overflow:auto}
table{border-spacing:0;width:100%;text-align:right;white-space:nowrap}th,td{padding:12px 15px;font-size:14px}
td:first-child,th:first-child{text-align:left}th{color:#516072;background:#edf2fa;font-size:13px;font-weight:500}
td{border-top:1px solid #e9ecf1}td:first-child{font-weight:600}meter{display:inline-block;width:72px;height:14px;margin-right:9px}
meter[data-arch="single"]{--series:#5179b2}meter[data-arch="react"]{--series:#308479}
meter[data-arch="plan"]{--series:#b96c43}meter::-webkit-meter-bar{background:#edf0f5;border:0}
meter::-webkit-meter-optimum-value{background:var(--series)}meter::-moz-meter-bar{background:var(--series)}
.note{margin-top:10px}.yes{color:#22634e}.no{color:#a03f42}
article{padding:17px 19px 6px;margin-bottom:16px}summary{cursor:pointer;display:grid;gap:10px;
grid-template-columns:1.5fr 1fr 1fr 1.2fr 1fr 20px;align-items:center;padding:13px 0;min-height:48px}
summary::after{content:"＋";color:#4f6883}details[open]>summary::after{content:"−"}
summary:hover{color:#304f80}details{border-top:1px solid #e5e9ee}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f4f6f9;padding:13px;border-radius:5px;
font:13px/1.55 Consolas,monospace;max-height:380px;overflow:auto;margin:5px 0 12px}
ol{padding-left:26px}li{margin-bottom:9px}code{overflow-wrap:anywhere}footer{border-top:1px solid #d6dfe7;padding-top:14px}
body{overflow-wrap:anywhere}a{color:#304f80;text-underline-offset:3px}a:hover{text-decoration-thickness:2px}
#datasets thead th{position:sticky;top:0}article>p{white-space:pre-wrap}
.block{border-bottom:1px solid #dce2eb;padding-bottom:8px;color:#233e68;display:flex;justify-content:space-between;align-items:center}
details summary>*{min-width:0}.compact{display:flex;gap:14px;flex-wrap:wrap}
@media(max-width:670px){main{padding:24px 15px}h1{font-size:24px}summary{grid-template-columns:1.5fr 1fr 1fr;font-size:13px}
article{padding:15px 13px 4px}header>div{flex-wrap:wrap}th,td{padding:9px 11px}}
@media print{body{background:white}main{padding:0}article,tr{break-inside:avoid}.frame{overflow:visible}
meter{display:none}td,th{padding:5px;font-size:11px}pre{max-height:none}}
"""


def h(value):
    return escape(str(value))


def seconds_value(seconds, digits=1):
    if seconds is None:
        return '—'
    return f'{seconds:.{3 if 0 < seconds < 1 else digits}f}'


def pct(x):
    if x is None:
        return '—'
    return f'{x * 100:.1f}'.removesuffix('.0') + '%'


# Keep HTML compact even when tool output contains a large result set. Only
# the official JSON answer is replayed, so never truncate or rewrite it.
PRIVATE_TEXT = re.compile(
    r'(?i)\b(?:postgres(?:ql)?|mongodb(?:\+srv)?|https?)://[^\s"<>]+|'
    r'\b(?:bearer\s+|sk-)[a-z0-9._-]{8,}|'
    r'\b(?:password|api[_-]?key|secret|token)\s*[:=]\s*[^\s,;]+'
)


def shown(value, limit=1800):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)
    text = PRIVATE_TEXT.sub('[已隐藏]', text)
    if len(text) > limit:
        text = text[:limit] + '\n…（预览已截断）'
    return h(text)


def grade(value):
    return (
        '<strong class="yes">通过</strong>'
        if value is True
        else ('<strong class="no">未通过</strong>' if value is False else '未评分')
    )


def table(labels, data):
    headers = ''.join('<th>' + h(label) + '</th>' for label in labels)
    rows = ''.join('<tr>' + ''.join('<td>' + cell + '</td>' for cell in row) + '</tr>' for row in data)
    return (
        '<div class="frame"><table><thead><tr>'
        + headers
        + '</tr></thead><tbody>'
        + rows
        + '</tbody></table></div>'
    )


def thinking_suffix(item):
    if item.get('thinking_mode') == 'level':
        return ' · 思考等级 ' + h(item.get('thinking_level', ''))
    return {'on': ' · 开启思考', 'off': ' · 关闭思考'}.get(item.get('thinking_mode'), '')


def details(row, arch, multiple):
    label = ARCH[arch] + thinking_suffix(row) + (' · ' + row['model_name'] if multiple else '')
    grading = row.get('grading') or {}
    reason = grading.get('reason') or row.get('validation_error')
    strict = row.get('strict_passed')
    known = (
        row.get('usage_known', True)
        and row.get('tokens') is not None
        and not (row['status'] == 'failed' and not row['tokens'])
    )
    token = f"{row['tokens']:,} token" if known else '用量未知'
    judgement = (
        '运行失败 · ' + grade(row.get('passed')) if row['status'] == 'failed' else grade(row.get('passed'))
    )
    summary = (
        f"<summary><b>{h(label)}</b><span>第 {row['repeat'] + 1} 次</span>{judgement}"
        f"<span>{token}</span><span>{seconds_value(row['seconds'])} 秒</span></summary>"
    )
    content = [f"<b>模型答案</b><pre>{shown(row.get('answer'), 3600)}</pre>"]
    if row.get('error'):
        content.append(f"<b>执行错误</b><pre>{shown(row['error'], 500)}</pre>")
    if grading.get('kind') == 'invoice' and grading.get('fields'):
        content.append(
            table(
                ['字段', '模型输出', '参考答案', '结果'],
                [
                    [h(key), h(field['actual'] or '—'), h(field['expected']), grade(field['passed'])]
                    for key, field in grading['fields'].items()
                ],
            )
        )
    if reason:
        content.append(f"<p>判分依据　{shown(reason, 700)}</p>")
    if strict is not None:
        content.append(f"<p>严格复核　{grade(strict)}</p>")
    calls = [e for e in row.get('trace', []) if e.get('event') == 'tool']
    if calls:
        content.append(
            '<details><summary><b>工具记录</b><span>' + str(len(calls)) + ' 次</span></summary><ol>'
        )
        for event in calls[:12]:
            args = event.get('arguments', {})
            result = event.get('result', {})
            brief = (
                args.get('query', args.get('code', args.get('pipeline'))) if isinstance(args, dict) else None
            )
            where = args.get('database', '') if isinstance(args, dict) else ''
            content.append(f"<li><code>{shown(event.get('name'), 50)} {shown(where, 80)}</code>")
            if brief:
                content.append(f'<pre>{shown(brief, 900)}</pre>')
            if isinstance(result, dict) and result.get('error'):
                content.append(f"<pre>{shown(result['error'], 350)}</pre>")
            elif isinstance(result, dict) and isinstance(result.get('rows'), list):
                content.append(
                    f"<small>返回 {len(result['rows'])} 行"
                    + ('，已截断' if result.get('truncated') else '')
                    + '</small>'
                )
            elif event.get('name') == 'execute_python':
                content.append('<small>Python 计算完成，已省略中间数据。</small>')
            content.append('</li>')
        if len(calls) > 12:
            content.append(f'<li>另有 {len(calls) - 12} 次工具调用，请在本地实验中查看。</li>')
        content.append('</ol></details>')
    return '<details>' + summary + ''.join(content) + '</details>'


def render(exps, report):
    first = exps[0]
    name = h(first['batch_name'])
    created = datetime.fromisoformat(first['created_at']).astimezone(timezone(timedelta(hours=8)))
    cfg = first['config']
    datasets = first['manifest']['datasets']
    info = report['coverage']
    multiple = len(first['models']) > 1
    official = first.get('grading_kind') == 'official-dab'
    models = '、'.join(
        h(m['model'] + (' · ' + m['version'] if m.get('version') else '')) for m in first['models']
    )
    scope = '自定义评测'
    if official:
        selection = report['groups'][0]['question_scope']
        scope = f"DAB · {selection['label']} · {selection['hints']} · {h(first['benchmark_commit'][:12])}"
    if first.get('grading_kind') == 'invoice':
        scope = '发票识别'
    variants = '、'.join(
        ARCH[e['config']['architecture']]
        + thinking_suffix(e['config'])
        + (' + Python' if e['config'].get('python_tool') else '')
        for e in exps
    )
    doc = [
        f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
    <title>{name} · DataForge</title><style>{CSS}</style></head><body><main>
    <header><div><b>DataForge　/　{scope}</b><span>{created:%Y-%m-%d %H:%M}　北京时间</span></div>
    <h1>{name}</h1><p>{models}　·　{variants}</p>
    <p>{len(datasets)} 个数据集　·　{info['questions']} 道题　·　每题 {cfg['repeats']} 次　·　已评分 {info['trials']} 次</p>
    <p class="note">{h(report['summary'])}</p>
    {'<p>上游榜单覆盖 54 题。题集范围仅描述选题，本报告使用本地 Agent 与固定验证器。</p>' if official else ''}</header><section><h2>架构表现</h2>"""
    ]
    rows = []
    scores = []
    for g in sorted(report['groups'], key=lambda g: list(ARCH).index(g['architecture'])):
        for m in g['models']:
            name = (
                ARCH[g['architecture']] + thinking_suffix(g) + (' · ' + m['model_name'] if multiple else '')
            )
            label = h(name)
            val = m['pass1']
            bar = (
                ''
                if val is None
                else f'<meter data-arch="{h(g["architecture"])}" min="0" max="1" value="{val}"></meter>'
            )
            rows.append(
                [
                    label,
                    bar + '<b>' + pct(val) + '</b>',
                    f"{m['passed']} / {m['scored']}",
                    pct(m['trial_pass_rate']),
                    pct(m['stability']),
                    f"{seconds_value(m['avg_seconds'])} 秒" if m['avg_seconds'] is not None else '—',
                    f"{m['tokens']:,}" if m['tokens'] is not None else '—',
                    f"{m['reasoning_tokens']:,}" if m.get('reasoning_tokens') is not None else '—',
                    f"{m['tool_errors']} / {m['tool_calls']}",
                    f"${m['cost']:.4f}" if m['cost'] is not None else '未知',
                ]
            )
            scores.append((name, m, {d['id']: d for d in m['datasets']}))
    doc.append(
        table(
            [
                '架构',
                'Pass@1',
                '通过 / 已评分',
                '逐次通过率',
                '重复一致率',
                '平均耗时',
                '总 Token',
                '推理 Token',
                '工具错误 / 调用',
                '总费用',
            ],
            rows,
        )
    )
    doc.append(
        '<p class="note">Pass@1 先按题平均，再对各数据集等权平均。逐次通过率用通过次数除以全部已评分次数，题量较大的数据集权重更高。单价或用量缺失时费用未知。</p>'
    )
    field_rows = [
        [h(label), h(key), pct(field['passed'] / field['scored']), f"{field['passed']} / {field['scored']}"]
        for label, m, _ in scores
        for key, field in m.get('invoice_fields', {}).items()
        if field['scored']
    ]
    for group in report['groups']:
        if prompt := group.get('ocr_prompt'):
            doc.append(
                f"<details><summary>OCR 提示词 · {h(group['protocol_hash'][:10])}</summary>"
                f"<b>系统提示词</b><pre>{h(prompt['system'])}</pre>"
                f"<b>识别要求</b><pre>{h(prompt['user'])}</pre></details>"
            )
    if field_rows:
        doc.append(
            '<h2>字段准确率</h2>' + table(['模型与架构', '字段', '准确率', '正确 / 已评分'], field_rows)
        )
    if cfg['repeats'] == 1:
        doc.append('<p class="note">每题只运行一次，无法估计重复一致率。</p>')
    else:
        doc.append('<p class="note">一致率统计同题两次判分相同的比例，两次均失败也计为一致。</p>')
    for label, m, _ in scores:
        failures = '、'.join(f'{h(k)} {v} 次' for k, v in m['failures'].items()) or '无'
        doc.append(f'<p class="note"><b>{h(label)}</b>　失败分类　{failures}</p>')
        if official and m['strict_scored']:
            doc.append(
                f"<p class='note'>严格复核通过 {m['strict_passed']} / {m['strict_scored']} 次，判分分歧 {m['strict_disagreements']} 次。</p>"
            )
    if official:
        doc.append(
            '<p class="note">主指标采用官方验证器。严格复核仅针对指定单值题，附带说明、单位或额外列可能导致分歧。</p>'
        )
    by_dataset = []
    labels = []
    for index, ds in enumerate(datasets):
        label = h(ds.get('official', {}).get('dataset') or ds['name'])
        if ds.get('hints') is False:
            label += '（无提示）'
        labels.append(label)
        row = [f'<a href="#set-{index}">{label}</a>', str(len(ds['tasks']))]
        for _, _, data in scores:
            d = data[ds['id']]
            row.append(f"{pct(d['pass1'])}　<small>{d['passed']} / {d['scored']}</small>")
        by_dataset.append(row)
    doc.append('</section><section id="datasets"><h2>各库通过次数</h2>')
    doc.append('<p class="note">每列显示通过率和通过次数 / 已评分次数。点击数据集名称跳转到逐题记录。</p>')
    doc.append(table(['数据集', '题数'] + [name for name, _, _ in scores], by_dataset))
    doc.append(
        '</section><section><h2>逐题记录</h2><p class="note">展开查看回答、判分依据和工具调用。较长内容仅展示预览，工具返回的中间数据已省略。'
    )
    if official:
        doc.append('完整模型回答保存在配套 JSON 的 official_trials 中。')
    doc.append('</p>')
    records = defaultdict(list)
    for exp in exps:
        for row in exp['results']:
            records[row['dataset_id'], row['task_id']].append((row, exp['config']['architecture']))
    for index, ds in enumerate(datasets):
        doc.append(
            f'<h3 class="block" id="set-{index}">{labels[index]}<a href="#datasets"><small>返回分库表 ↑</small></a></h3>'
        )
        for task in ds['tasks']:
            question = first['manifest'].get('user_prompt', task['question'])
            doc.append(
                f"<article><h3>{labels[index]}　/　{h(task.get('filename') or task['id'])}</h3><p>{h(question)}</p>"
            )
            for row, arch in records[ds['id'], task['id']]:
                doc.append(details(row, arch, multiple))
            doc.append('</article>')
    doc.append('</section><footer>')
    for dataset in report['groups'][0]['scope']:
        if proof := dataset.get('benchmark'):
            doc.append(
                f"<p>公共基准自测 · {h(proof['upstream'])} / {h(proof['task'])} · "
                f"{h(proof['attribution'])} · 仓库许可 {h(proof['repository_license'])}<br>"
                f"提交 <code>{h(proof['commit'])}</code> · {h(proof['protocol'])} · {h(proof['execution'])}<br>"
                f"SHA256 <code>{h(proof['sha256'])}</code></p>"
            )
    if official:
        doc.append(
            f"<p>DataAgentBench　<code>{h(first['benchmark_commit'])}</code>　·　使用固定版本的题目与官方验证器，结果仅适用于本次本地架构和预算。</p>"
        )
    rounds = '不限轮数' if cfg['max_steps'] is None else f"最多 {cfg['max_steps']} 轮"
    doc.append(
        f"""<p>温度 {cfg['temperature']:g}　·　每次响应上限 {cfg['max_tokens']} Token　·　{rounds}　·　单题上限 {cfg['trial_timeout']} 秒　·　并发数 {cfg.get('concurrency', 1)}</p>"""
    )
    if cfg.get('max_batch_calls'):
        doc.append(f"<p>批次调用次数上限　{int(cfg['max_batch_calls']):,} 次</p>")
    if cfg.get('max_trial_tokens'):
        doc.append(f"<p>单次试验停止线　{int(cfg['max_trial_tokens']):,} Token</p>")
    for exp in exps:
        c = exp['config']
        doc.append(
            f"<div>{ARCH[c['architecture']]}{thinking_suffix(c)}　·　Python {'启用' if c.get('python_tool') else '关闭'}　·　协议 <code>{h(exp['protocol_hash'])}</code></div>"
        )
    doc.append('</footer></main></body></html>')
    return ''.join(doc)


def load_batch(batch_id, data_dir=None):
    """Read the batch and every trial from the same read-only SQLite snapshot."""
    if data_dir is not None:
        folders = [Path(data_dir)]
    else:
        from dataforge import storage

        folders = [storage.DATA]
        if not runtime_env.get('DATAFORGE_DATA_DIR') and storage.DATA == DEFAULT_RUNTIME:
            folders.extend(RUNTIME / f'official-v{v}' for v in (5, 4, 3, 2))
    for folder in folders:
        database = (folder / 'state.sqlite').resolve()
        if not database.is_file():
            continue
        with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True, timeout=15)) as db:
            db.execute('BEGIN')
            exps = [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT payload FROM objects WHERE kind='experiments' AND json_extract(payload,'$.batch_id')=?",
                    (batch_id,),
                )
            ]
            if not exps:
                continue
            if any(e.get('status') != 'completed' for e in exps):
                raise ValueError('批次尚未完整结束，不能导出正式报告')
            for e in exps:
                e.setdefault('results', []).extend(
                    json.loads(r[0])
                    for r in db.execute(
                        'SELECT payload FROM trials WHERE experiment=? ORDER BY rowid', (e['id'],)
                    )
                )
            return sorted(exps, key=lambda e: list(ARCH).index(e['config']['architecture']))
    raise ValueError('未找到批次，请检查数据目录和批次 ID')


def official_records(exps):
    """Pin full coverage by official (dataset, question) identities, not row counts."""
    lock = json.loads((OFFICIAL / 'lock.json').read_bytes())
    commit = lock['commit']
    catalog = {tuple(e['path'].removeprefix('query_').split('/')[:2]) for e in lock['catalog']}
    validators = {f['path']: f['sha256'] for f in lock['files'] if f['path'].endswith('/validate.py')}
    records = []
    for exp in exps:
        if exp.get('benchmark_commit') != commit:
            raise ValueError('实验版本与固定官方题库不匹配')
        refs = {}
        for ds in exp['manifest']['datasets']:
            for t in ds['tasks']:
                ref = t.get('official_ref') or {}
                name = ref.get('dataset')
                valid_id = f'dab-{name}-{commit[:12]}'
                if (
                    ds.get('source') != 'dab-official'
                    or ref.get('commit') != commit
                    or ref.get('task') != t['id']
                    or (name, t['id']) not in catalog
                    or ds['id'] not in (valid_id, valid_id + '-nohint')
                ):
                    raise ValueError('题目标识与固定官方题库不符')
                refs[ds['id'], t['id']] = {'dataset': name, 'task': t['id'], 'commit': commit}
        seen = {(ref['dataset'], ref['task']) for ref in refs.values()}
        full = (
            seen == catalog
            and len(refs) == len(catalog)
            and len(exp['manifest']['datasets']) == len({k[0] for k in catalog})
        )
        if exp.get('provision_all') and not full:
            raise ValueError('全量批次缺失官方题目')
        for row in exp['results']:
            ref = refs[row['dataset_id'], row['task_id']]
            sha = (row.get('grading') or {}).get('validator_sha256')
            path = f"query_{ref['dataset']}/{ref['task']}/validate.py"
            if not sha or sha != validators.get(path):
                raise ValueError('官方验证器指纹缺失或不符')
            records.append(
                {
                    'experiment_id': exp['id'],
                    'official_ref': ref,
                    'validator_sha256': sha,
                    **{
                        k: row.get(k)
                        for k in (
                            'model_id',
                            'dataset_id',
                            'task_id',
                            'repeat',
                            'answer',
                            'status',
                            'official_passed',
                            'strict_passed',
                            'seconds',
                            'tokens',
                            'thinking_mode',
                            'thinking_api',
                            'thinking_level',
                            'thinking_param',
                            'reasoning_tokens',
                            'reasoning_detected',
                            'usage_known',
                            'cost',
                            'tool_calls',
                            'tool_errors',
                        )
                    },
                }
            )
    return records, full, len(catalog)


def build(exps):
    first = exps[0]
    datasets = first['manifest']['datasets']
    official = first.get('grading_kind') == 'official-dab'
    for e in exps:
        if e.get('status') != 'completed' or len(e['results']) != e['total']:
            raise ValueError('批次尚未完整结束，不能导出正式报告')
        if (
            e['manifest']['datasets'] != datasets
            or e['models'] != first['models']
            or e.get('grading_kind') != first.get('grading_kind')
            or e['config']['repeats'] != first['config']['repeats']
        ):
            raise ValueError('批次中的题目或模型快照不一致')
        digest = hashlib.sha256(
            json.dumps(e['manifest'], ensure_ascii=False, sort_keys=True, default=str).encode()
        ).hexdigest()
        if digest != e['protocol_hash']:
            raise ValueError('实验协议快照指纹不符')
    report = analysis_report.build_report(exps)
    if not report['groups'] or any(not group['complete'] for group in report['groups']):
        raise ValueError('试验缺失、重复或判分异常，不能导出完整报告')
    report['batch_id'] = first['batch_id']
    report['batch_name'] = first['batch_name']
    report['protocols'] = [
        {
            'id': e['id'],
            'protocol_hash': e['protocol_hash'],
            'config': {
                key: e['config'][key]
                for key in (
                    'architecture',
                    'max_steps',
                    'temperature',
                    'max_tokens',
                    'trial_timeout',
                    'max_trial_tokens',
                    'max_batch_calls',
                    'concurrency',
                    'repeats',
                    'python_tool',
                    'thinking_mode',
                    'thinking_api',
                    'thinking_level',
                    'thinking_params',
                )
                if key in e['config']
            },
            'benchmark_commit': e.get('benchmark_commit'),
        }
        for e in exps
    ]
    full, catalog = False, None
    if official:
        report['official_trials'], full, catalog = official_records(exps)
    report['coverage'] = {
        'full_catalog': full,
        'catalog_tasks': catalog,
        'datasets': len(datasets),
        'questions': sum(len(d['tasks']) for d in datasets),
        'trials': sum(e['total'] for e in exps),
    }
    report['method']['trial_pass_rate'] = '通过次数除以已评分次数。主指标 Pass@1 对各数据集等权平均。'
    for group in report['groups']:
        for m in group['models']:
            m['trial_pass_rate'] = m['passed'] / m['scored']
    return report


def export(batch_id, output, data_dir=None, *, share=False):
    exps = load_batch(batch_id, data_dir)
    report = build(exps)
    if share:
        from . import summary_report

        report = summary_report.build(report)
        body = summary_report.render(report)
    else:
        body = render(exps, report)
    raw = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    # Do not redact official JSON answers in-place: a modified answer cannot be replayed.
    private = {m.get(k) for e in exps for m in e['models'] for k in ('secret', 'base_url', 'api_key')}
    if any(v and (v in body or h(v) in body or v in raw) for v in private):
        raise ValueError('报告包含私有连接信息，已停止导出')
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        for suffix, text in (('.html', body), ('.json', raw)):
            (Path(temp) / ('report' + suffix)).write_text(text, encoding='utf-8')
        for suffix in ('.html', '.json'):
            (Path(temp) / ('report' + suffix)).replace(
                output.with_suffix(('.summary' if share else '') + suffix)
            )
    return report


def main():
    parser = argparse.ArgumentParser(description='离线导出 DataForge 已完整判分的批次')
    parser.add_argument('batch_id')
    parser.add_argument('output', type=Path, help='输出文件名前缀')
    parser.add_argument('--data-dir', type=Path, help='包含 state.sqlite 的运行目录')
    parser.add_argument('--share', action='store_true', help='只导出模型代号和汇总数字，使用 .summary 后缀')
    args = parser.parse_args()
    try:
        result = export(args.batch_id, args.output, args.data_dir, share=args.share)
    except (ValueError, sqlite3.Error, OSError) as error:
        parser.error(str(error))
    if args.share:
        print(f"已导出 {len(result['groups'])} 组汇总数据，文件后缀为 .summary.html 和 .summary.json。")
        return
    print(
        f"已导出 {result['coverage']['questions']} 题、{result['coverage']['trials']} 次试验的 HTML 和 JSON。"
    )


if __name__ == '__main__':
    main()
