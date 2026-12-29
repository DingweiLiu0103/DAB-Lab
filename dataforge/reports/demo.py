"""An entirely synthetic case for the public, read-only report page."""

import sqlite3
from contextlib import closing
from functools import lru_cache

from .analysis_report import build_report


def _queries():
    # Both collections are intentionally different sizes to illustrate macro averaging.
    for region in ('华东', '华北', '华南'):
        query = f"SELECT SUM(amount) FROM orders WHERE region = '{region}'"
        yield 'orders', f'{region}已完成的订单总额是多少元？', query + ' AND paid = 1', query
    for store in ('上海', '北京', '广州'):
        for field, label in (('SUM', '总数'), ('MAX', '单品最高库存'), ('MIN', '单品最低库存')):
            query = f"SELECT {field}(qty) FROM stock WHERE store = '{store}'"
            yield 'stock', f'{store}仓在售商品的{label}是多少件？', query, query + ' AND active = 1'


@lru_cache(maxsize=1)
def example():
    """No application state, accounts, model connections or user data are consulted."""
    models = [dict(id=mid, name=f'演示模型 {mid}', model=f'demo-{mid}', version='') for mid in ('A', 'B')]
    datasets = {
        key: dict(id=key, name=name, source='demo', tasks=[])
        for key, name in [('orders', '订单流水'), ('stock', '仓库库存')]
    }
    results = []
    with closing(sqlite3.connect(':memory:')) as db:
        db.executescript("""
            CREATE TABLE orders (region, amount, paid);
            INSERT INTO orders VALUES ('华东', 60, 1), ('华东', 45, 0), ('华北', 50, 1),
                                      ('华北', 20, 0), ('华南', 68, 1), ('华南', 11, 0);
            CREATE TABLE stock (store, qty, active);
            INSERT INTO stock VALUES ('上海', 13, 1), ('上海', 27, 1), ('上海', 9, 0), ('上海', 36, 0),
                                     ('北京', 14, 1), ('北京', 31, 1), ('北京', 6, 0), ('北京', 44, 0),
                                     ('广州', 16, 1), ('广州', 25, 1), ('广州', 8, 0), ('广州', 39, 0);
        """)
        for key, question, sql_a, sql_b in _queries():
            tasks = datasets[key]['tasks']
            tid = f'{key}-{len(tasks) + 1:02d}'
            answers = [db.execute(sql).fetchone()[0] for sql in (sql_a, sql_b)]
            expected = answers[0 if key == 'orders' else 1]
            tasks.append(dict(id=tid, question=question, expected=expected, tags=['聚合', '条件筛选']))
            for i, sql in enumerate((sql_a, sql_b)):
                answer = answers[i]
                for repeat in range(5):
                    trace = [
                        dict(
                            event='tool',
                            name='query_db',
                            arguments={'query': sql},
                            result={'rows': [[answer]]},
                        ),
                        dict(
                            event='model',
                            content=str(answer),
                            usage={'prompt_tokens': 220, 'completion_tokens': 48},
                        ),
                    ]
                    results.append(
                        dict(
                            model_id=models[i]['id'],
                            dataset_id=key,
                            task_id=tid,
                            repeat=repeat,
                            question=question,
                            answer=str(answer),
                            passed=answer == expected,
                            status='completed',
                            seconds=1.2 + repeat * 0.1 + i * 0.3,
                            tokens=268,
                            cost=0.0004,
                            trace=trace,
                        )
                    )
    run = dict(
        id='demo',
        batch_id='demo',
        batch_name='同为 50%，两个模型差在哪？',
        name='合成示例',
        config=dict(architecture='react', repeats=5, concurrency=1),
        protocol_hash='demo-v1',
        grading_kind='demo',
        status='completed',
        models=models,
        total=len(results),
        stats=dict(completed=len(results), scored=len(results)),
    )
    manifest = dict(datasets=list(datasets.values()), protocol='demo-v1', architecture='react')
    report = build_report([{**run, 'manifest': manifest, 'results': results}], 'A')
    return dict(report=report, runs=[run], trials=results)


def standalone():
    """Bundle the same synthetic inputs and the public UI in a single offline page."""
    import base64
    import json
    import re

    from dataforge.web import assets

    def read(name):
        # Windows checkouts can contain CRLF even when exported on Linux.
        return assets.read_asset(name)[0].decode('utf-8').replace('\r\n', '\n')

    def inline(name):
        return re.sub(r'</script', r'<\\/script', read(name), flags=re.IGNORECASE)

    page = read('demo.html')
    for name in ('i18n.js', 'reports.js', 'app.js'):
        page = page.replace(f'  <script defer src="/{name}"></script>\n', '')
    policy = "default-src 'none'; img-src data: blob:; script-src 'unsafe-inline'; style-src 'unsafe-inline'"
    page = page.replace(
        '<title>', f'<meta http-equiv="Content-Security-Policy" content="{policy}">\n  <title>'
    )
    logo = base64.b64encode(assets.read_asset('logo.png')[0]).decode('ascii')
    page = page.replace('href="/logo.png"', f'href="data:image/png;base64,{logo}"')
    page = page.replace(
        '<link rel="stylesheet" href="/style.css">', '<style>' + read('style.css') + '</style>'
    )
    payload = json.dumps(example(), ensure_ascii=False, allow_nan=False).replace('<', r'\u003c')
    return page.replace(
        '</body>',
        f'<script id="demo-data" type="application/json">{payload}</script>\n'
        f'<script>{inline("i18n.js")}</script>\n'
        f'<script>{inline("reports.js")}</script>\n<script>{inline("app.js")}</script>\n</body>',
    )


if __name__ == '__main__':
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description='导出单文件合成示例报告，不读取个人工作台')
    parser.add_argument('output', type=Path, help='要生成的本地 HTML 文件')
    target = parser.parse_args().output
    if target.suffix.lower() != '.html':
        parser.error('输出文件应以 .html 结尾')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(standalone(), encoding='utf-8')
    print(f'已生成离线示例 {target}')
