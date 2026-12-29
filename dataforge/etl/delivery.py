"""Pin an approved, already deployed SeaTunnel template and its reviewed input bindings."""

import base64
import json
import re

from dataforge import storage
from dataforge.assets import controls
from dataforge.ingestion import selection
from dataforge.web.auth import Denied


def render(review):
    """Render only normalized metadata. Credentials stay on the assigned worker."""
    columns = ('connector', 'source', 'version', 'table', 'columns', 'join', 'period')
    inputs = [{k: item[k] for k in columns if k in item} for item in review['inputs']]
    plan = dict(inputs=inputs, output=review['output'], order=review['order'])
    encoded = base64.b64encode(json.dumps(plan, sort_keys=True, separators=(',', ':')).encode()).decode()
    lines = [
        '# DAB-SELECT ' + review['template'],
        'env {',
        '  job.mode = "BATCH"',
        '  parallelism = 1',
        '}',
        'source {',
        '  DabSelection {',
        '    run = "${dab_run_id}"',
        '    plan = "' + encoded + '"',
    ]
    if any(i['connector'] == 'postgres' for i in inputs):
        lines.append('    driver = "org.postgresql.Driver"')
    for i, item in enumerate(inputs):
        if item['connector'] == 'project_csv':
            lines.append('    file' + str(i) + ' = "/inputs/${dab_run_id}/' + str(i) + '.csv"')
    lines.extend(
        [
            '  }',
            '}',
            'sink {',
            '  LocalFile {',
            '    path = "/exchange/${dab_run_id}"',
            '    file_format_type = "csv"',
            '    field_delimiter = ","',
            '    enable_header_write = true',
            '    single_file_mode = true',
            '    custom_filename = true',
            '    file_name_expression = "result"',
            '    is_enable_transaction = false',
            '  }',
            '}',
        ]
    )
    return '\n'.join(lines) + '\n'


def template(flow, params, review=None):
    """Operator scripts are trusted. Check their contract; never send a script from the browser."""
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except ValueError:
            params = None
    script = params.get('rawScript') if isinstance(params, dict) else None
    if (
        not isinstance(script, str)
        or not script.startswith('# DAB-SELECT ' + flow['selection'] + '\n')
        or params.get('startupScript') != 'seatunnel.sh'
        or not re.search(r'\bpath\s*=\s*"/exchange/\$\{dab_run_id\}"', script)
    ):
        raise ValueError('流程与选源模板或交付路径不匹配。')
    if not review:
        return
    if re.search(r'\bDabSelection\s*\{', script) and script.rstrip() != render(review).rstrip():
        raise ValueError('生成的选源配置与预览不符，请重新发布。')
    for i, item in enumerate(review['inputs']):
        if item['connector'] == 'project_csv':
            if '"/inputs/${dab_run_id}/' + str(i) + '.csv"' not in script:
                raise ValueError('流程缺少已核对的项目文件入口。')
        elif not re.search(r'\bdriver\s*=\s*"org\.postgresql\.Driver"', script):
            raise ValueError('请核对节点中的 PostgreSQL 驱动。')


def prepare(ctx, scope, flow, choice, current):
    if not isinstance(choice, dict) or set(choice) != {'inputs', 'output', 'order', 'proof'}:
        raise ValueError('请先预览选源结果。')
    query = {k: choice[k] for k in ('inputs', 'output', 'order')}
    staged = {}
    review = selection.preview(
        ctx, dict(query, project_id=scope['id'], revision=scope['revision']), current=current, capture=staged
    )
    if (
        not review['valid']
        or review['proof'] != choice['proof']
        or review['template'] != flow['selection']
        or review['columns'] != flow['columns']
        or not flow['min_rows'] <= review['rows'] <= flow['max_rows']
    ):
        raise ValueError('取数方案、输入或输出发生变化，请重新核对。')
    review.pop('sample')
    review.update(query=query, checked_at=storage.now())
    return review, staged


def check(ctx, db, scope, review):
    pid = scope['id']
    _, bindings, used = selection._plan(
        ctx, db, dict(review['query'], project_id=pid, revision=scope['revision'])
    )
    for binding, columns in zip(bindings, used):
        spec = binding['spec']
        if spec['connector'] == 'project_csv':
            policies, expires = controls.allow(db, pid, spec['version'], 'derive', columns)
            # Worker staging and immutable receipts cannot outlive a source restriction.
            if expires is not None or any(
                policies.get(c, {}).get('mask')
                or any(policies.get(c, {}).get(flag) is False for flag in controls.FLAGS)
                for c in columns
            ):
                raise Denied(403, '受限或限期字段不能交给外部流程。')
    return {
        b['spec']['id']: storage.digest(b['spec']['target'])
        for b in bindings
        if b['spec']['connector'] == 'postgres'
    }


def stage(root, run, projections):
    if not projections:
        return
    folder = root / run['id']
    try:
        folder.mkdir(mode=0o700)
    except OSError:
        raise ValueError('无法新建专用输入目录。') from None
    try:
        for i, data in projections.items():
            with (folder / (str(i) + '.csv')).open('xb') as f:
                f.write(data)
    except OSError:
        cleanup(root, run)
        raise ValueError('无法写入专用输入目录，请核对权限。') from None


def cleanup(root, run):
    # Only Web writes this directory. The assigned worker mounts it read-only.
    if not root or not re.fullmatch('[a-f0-9]{32}', run['id']):
        return
    folder = root / run['id']
    try:
        if not folder.exists():
            return
        if folder.is_symlink() or folder.is_junction() or folder.resolve().parent != root:
            raise ValueError('无法核对输入目录。')
        for i, item in enumerate(run['selection']['inputs']):
            if item['connector'] == 'project_csv':
                (folder / (str(i) + '.csv')).unlink(missing_ok=True)
        folder.rmdir()
    except OSError:
        raise ValueError('批次已记录，临时输入清理失败，请核对目录权限后同步。') from None
