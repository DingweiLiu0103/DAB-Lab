"""Describe the selected questions independently of scoring or submission eligibility."""

from functools import lru_cache

from . import official_dab

# Dataset table in the pinned upstream README, not every query_* folder in the tree.
LEADERBOARD = frozenset(
    {
        'agnews',
        'bookreview',
        'crmarenapro',
        'DEPS_DEV_V1',
        'GITHUB_REPOS',
        'googlelocal',
        'music_brainz_20k',
        'PANCANCER_ATLAS',
        'PATENTS',
        'stockindex',
        'stockmarket',
        'yelp',
    }
)
STARTER = frozenset({'stockindex', 'music_brainz_20k'})
LABELS = {
    'starter': '双库试跑',
    'files': '文件型题集',
    'leaderboard': '榜单题集',
    'catalog': '仓库全题集',
}


def presets(rows):
    """Same names and criteria for the selector and historical report labels."""
    members = {
        'starter': STARTER,
        'files': {r['name'] for r in rows if not r['external']},
        'leaderboard': LEADERBOARD,
        'catalog': {r['name'] for r in rows},
    }
    result = []
    for key, names in members.items():
        included = [r for r in rows if r['name'] in names]
        if not included or len(included) != len(names):
            continue
        result.append(
            {
                'key': key,
                'name': LABELS[key],
                'datasets': [r['name'] for r in included],
                'questions': sum(len(r['task_ids']) for r in included),
                'bytes': sum(r['bytes'] for r in included),
            }
        )
    return result


@lru_cache(maxsize=1)
def _scopes():
    rows = list(official_dab._index(official_dab.OFFICIAL_ROOT, official_dab.SOURCE_ROOT).values())
    sets = {}
    for preset in presets(rows):
        full = {(r['name'], tid) for r in rows if r['name'] in preset['datasets'] for tid in r['task_ids']}
        sets[preset['key']] = full
        excluded = {r['name'] for r in rows if 'mongodb' in r['engines']}
        sql = {k for k in full if k[0] not in excluded}
        if sql != full:
            sets[preset['key'] + '_sql'] = sql
    return sets


def describe(datasets, commit):
    """Recognize only exact pinned sets, allowing hinted or unhinted variants."""
    pinned = official_dab.PINNED_COMMIT
    valid = commit == pinned
    questions, names, hints = set(), set(), set()
    count = 0
    for ds in datasets:
        name = (ds.get('official') or {}).get('dataset')
        ident = f'dab-{name}-{pinned[:12]}'
        hinted = ds.get('hints', ds['id'] == ident)
        if (
            not name
            or name in names
            or ds.get('source') != 'dab-official'
            or ds.get('revision') != pinned
            or not ds.get('tasks')
            or ds['id'] != (ident if hinted else ident + '-nohint')
        ):
            valid = False
        names.add(name)
        hints.add(hinted)
        for task in ds.get('tasks', []):
            ref = task.get('official_ref') or {}
            if ref.get('commit') != pinned or ref.get('dataset') != name or ref.get('task') != task['id']:
                valid = False
            questions.add((name, task['id']))
            count += 1
    key = 'subset'
    if valid and count == len(questions):
        key = next((k for k, expected in _scopes().items() if expected == questions), key)
    label = LABELS.get(
        key,
        {
            'leaderboard_sql': '榜单题集 · SQL 子集',
            'catalog_sql': '仓库题集 · SQL 子集',
        }.get(key, '自选子集'),
    )
    return {
        'key': key,
        'label': label,
        'datasets': len(datasets),
        'questions': count,
        'hints': '带提示' if hints == {True} else '无提示' if hints == {False} else '混合提示',
        'commit': commit,
        'leaderboard_scope': key == 'leaderboard',
    }
