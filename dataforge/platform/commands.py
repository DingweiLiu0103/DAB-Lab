"""Register an intent once. Recovery only reads domain receipts and repairs links."""

import json
import re
import threading
from uuid import uuid4

from dataforge import storage
from dataforge.web.auth import Denied

from . import project_items, projects

EVALUATION = ('experiment', 'batch', 'benchmark')
DRAFTS = ('draft', 'questions')
ACTIONS = (*EVALUATION, *DRAFTS, 'train', 'team_train', 'import', 'dataset')
# Collapse concurrent HTTP retries in this process. SQLite also protects against
# a second server, which may observe an in-flight command as unknown.
_LOCKS = [threading.Lock() for _ in range(64)]
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS project_commands(
        id TEXT PRIMARY KEY, project TEXT NOT NULL, subject TEXT NOT NULL, purpose TEXT NOT NULL,
        token TEXT NOT NULL, domain_key TEXT NOT NULL, config_digest TEXT NOT NULL,
        input_digest TEXT NOT NULL, domain_digest TEXT NOT NULL, created TEXT NOT NULL, UNIQUE(project,subject,purpose,token))""",
    """CREATE TABLE IF NOT EXISTS command_results(
        command TEXT PRIMARY KEY, state TEXT NOT NULL, ids TEXT NOT NULL)""",
)


def _check(ctx, db, pid, action):
    if action not in ACTIONS or (action in (*EVALUATION, *DRAFTS) and not ctx.full_access):
        raise Denied(403, '无权使用该操作。')
    subject = projects._subject(ctx, db)
    personal = projects._private(ctx, subject)['id']
    if action == 'team_train':
        scope = projects.require(ctx, pid, 'train', db=db)
        if scope['personal'] or 'data' not in scope['permissions']:
            raise Denied(403, '需要项目数据和训练权限。')
    elif pid != personal:
        raise Denied(403, '操作不属于当前个人项目。')
    return subject


def _input(body, action):
    if action in EVALUATION:
        return body.get('snapshots') or dict(
            datasets=body.get('dataset_ids'), models=body.get('model_ids') or body.get('id')
        )
    if action == 'team_train':
        return [body.get('project_id'), body.get('revision'), body.get('item_id')]
    if action == 'draft':
        return body.get('file') or body.get('kind')
    if action in ('dataset', 'questions'):
        return [body.get('project_id'), body.get('source'), body.get('purpose')]
    if action == 'train' and 'reproduce' in body:
        return [body['reproduce']]
    if action == 'train' and 'retry_from' in body:
        return [body['retry_from']]
    if action == 'train' and 'resume_from' in body:
        return [body['resume_from']]
    # Dataset ids in the training queue are immutable. Never copy the upload into the ledger.
    return [body.get('source'), body.get('dataset_id'), body.get('data'), body.get('automl')]


def _team_digest(source, config):
    fields = [source, config.get('algorithm')]
    if config.get('resources') is not None:
        fields.append(config['resources'])
    return storage.digest(fields)


def _bind(action, body, db, digest):
    if action in EVALUATION:
        if 'snapshots' not in body:
            if 'project_egress' in body or 'image_egress' in body:
                raise ValueError('外发前需要核对题集和模型快照。')
            ids = {
                'models': [body.get('id')] if action == 'benchmark' else body.get('model_ids'),
                'datasets': [] if action == 'benchmark' else body.get('dataset_ids'),
            }
            snapshots = {}
            for kind, keys in ids.items():
                if not isinstance(keys, list) or any(not isinstance(k, str) for k in keys):
                    raise ValueError('请选择有效的模型和题集。')
                snapshots[kind] = {}
                for key in keys:
                    row = db.execute(
                        'SELECT payload FROM objects WHERE kind=? AND id=?', (kind, key)
                    ).fetchone()
                    if not row:
                        raise ValueError('模型或题集已变更。')
                    snapshots[kind][key] = storage.digest(json.loads(row[0]))
            body['snapshots'] = snapshots
        return storage.digest([action, body])
    if action == 'train':
        from dataforge.training.queue import submission_digest, submission_plan

        configs, _ = submission_plan({k: v for k, v in body.items() if k != 'submission_id'})
        return submission_digest(configs)
    if action == 'team_train':
        return _team_digest(body.get('item_id'), body)
    return digest


def _reserve(ctx, action, body, token):
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        pid = (
            body.get('project_id')
            if action == 'team_train'
            else projects._private(ctx, projects._subject(ctx, db))['id']
        )
        if not isinstance(pid, str):
            raise ValueError('请选择项目。')
        subject = _check(ctx, db, pid, action)
        for sql in _SCHEMA:
            db.execute(sql)
        params = (pid, subject, action, token)
        digest = storage.digest(body)
        row = db.execute(
            """SELECT * FROM project_commands WHERE project=? AND subject=? AND purpose=? AND token=?""",
            params,
        ).fetchone()
        if row:
            if row['config_digest'] != digest:
                raise ValueError('提交编号已用于其他配置。')
            return dict(row), False
        # Preserve existing client lookup URLs for experiment and training submissions.
        key = token if action in (*EVALUATION, 'train', 'team_train') else uuid4().hex
        ident = uuid4().hex
        domain_digest = _bind(action, body, db, digest)
        db.execute(
            'INSERT INTO project_commands VALUES(?,?,?,?,?,?,?,?,?,?)',
            (ident, *params, key, digest, storage.digest(_input(body, action)), domain_digest, storage.now()),
        )
        return dict(db.execute('SELECT * FROM project_commands WHERE id=?', (ident,)).fetchone()), True


def _deliver(ctx, queue, action, body, command, *, before_commit=None, current=None):
    key = command['domain_key'] if command else body.get('submission_id')
    binding = (key, command['config_digest']) if command else None
    if action in ('dataset', 'questions'):
        from dataforge.assets import questions, training

        if not command or command['project'] != body.get('project_id'):
            raise Denied(403, '请选择当前个人项目并提供提交编号。')
        with storage.LOCK:
            if action == 'questions':
                return questions.create(ctx, body, binding, current=current)
            return training.create(ctx, queue, body, binding, current=current)
    if action in ('draft', 'import'):
        clean = {k: v for k, v in body.items() if k != 'submission_id'}
        if action == 'draft':
            from dataforge.scenarios import workshop

            return workshop.create(clean, submission=binding)
        return queue.save_dataset(clean, ctx.training_scope, submission=binding)
    if action == 'train':
        return queue.submit(body, ctx.training_scope, before_commit=before_commit)
    if action == 'team_train':
        return projects.write(ctx, queue, 'train', body)
    from dataforge.evaluation import experiments

    if action == 'batch':
        return experiments.create_batch(body, before_commit=before_commit)
    return {
        'experiment': experiments.create_experiment,
        'benchmark': experiments.create_benchmark,
    }[action](body)


def _domain(ctx, queue, command):
    """None means unconfirmed. An empty list means the receipt outlived its objects."""
    key = command['domain_key']
    action = command['purpose']
    owner = ctx.training_scope
    if action in EVALUATION:
        receipt = storage.get('submissions', key, missing_ok=True)
        if not receipt or receipt.get('fingerprint') != command['domain_digest']:
            return None
        return [
            i
            for i in receipt['experiment_ids']
            if storage.get('experiments', i, detail=False, missing_ok=True)
        ]
    if action in DRAFTS:
        with storage.connect() as db:
            if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='draft_receipts'").fetchone():
                return None
            row = db.execute(
                """SELECT o.id FROM draft_receipts d LEFT JOIN objects o
                ON o.kind='scenarios' AND o.id=d.draft WHERE d.submission=? AND d.digest=?""",
                (key, command['config_digest']),
            ).fetchone()
    elif not queue:
        return None
    else:
        with queue.open() as db:
            if action == 'team_train':
                row = db.execute(
                    """SELECT id,status,source,config FROM project_jobs WHERE project=? AND actor=? AND submission=?""",
                    (command['project'], command['subject'], key),
                ).fetchone()
                if not row or _team_digest(row[2], json.loads(row[3])) != command['domain_digest']:
                    return None
                return [] if row[1] == 'removed' else [project_items._id('train', owner, row[0])]
            if action == 'train':
                row = queue._receipt(db, owner, key)
                if row and row['digest'] != command['domain_digest']:
                    return None
            elif action in ('import', 'dataset'):
                row = db.execute(
                    """SELECT d.id FROM dataset_receipts r LEFT JOIN datasets d
                    ON r.owner=d.owner AND r.dataset=d.id WHERE r.owner=? AND r.submission=? AND r.digest=?""",
                    (owner, key, command['config_digest']),
                ).fetchone()
    return None if not row else ([row[0]] if row[0] else [])


def _publish(ctx, command, ids):
    state = 'unknown' if ids is None else ('accepted' if ids else 'deleted')
    with storage.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        subject = _check(ctx, db, command['project'], command['purpose'])
        if subject != command['subject']:
            raise Denied(403, '账号已变更。')
        if ids is not None:
            db.execute(
                """INSERT INTO command_results VALUES(?,?,?)
                ON CONFLICT(command) DO UPDATE SET state=excluded.state,ids=excluded.ids
                WHERE command_results.state!='deleted'""",
                (command['id'], state, json.dumps(ids)),
            )
            if (
                db.execute('SELECT state FROM command_results WHERE command=?', (command['id'],)).fetchone()[
                    0
                ]
                == 'deleted'
            ):
                state, ids = 'deleted', []
    return dict(command_id=command['id'], state=state, ids=ids or [])


def reconcile(ctx, queue, pid, action, token):
    with storage.connect() as db:
        db.execute('BEGIN')
        subject = _check(ctx, db, pid, action)
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='project_commands'").fetchone():
            return dict(state='unknown', ids=[])
        command = db.execute(
            """SELECT * FROM project_commands
            WHERE project=? AND subject=? AND purpose=? AND token=?""",
            (pid, subject, action, token),
        ).fetchone()
    if not command:
        return dict(state='unknown', ids=[])
    return _publish(ctx, command, _domain(ctx, queue, command))


def repair_lookup(ctx, queue, token, actions):
    """A legacy receipt read can also complete an interrupted mapping."""
    if ctx.training_only:
        return
    with storage.connect() as db:
        db.execute('BEGIN')
        if (
            not projects._enabled(db)
            or not db.execute("SELECT 1 FROM sqlite_schema WHERE name='project_commands'").fetchone()
        ):
            return
        subject = projects._subject(ctx, db)
        pid = projects._private(ctx, subject)['id']
        purposes = [
            row[0]
            for row in db.execute(
                "SELECT purpose FROM project_commands WHERE subject=? AND token=? AND project=?",
                (subject, token, pid),
            )
        ]
    for purpose in purposes:
        if purpose in actions:
            reconcile(ctx, queue, pid, purpose, token)


def _restore(ctx, queue, command):
    outcome = _publish(ctx, command, _domain(ctx, queue, command))
    if outcome['state'] == 'unknown':
        raise Denied(409, '提交结果尚未核实，请查原提交记录，不要重复提交。')
    if outcome['state'] == 'deleted':
        raise ValueError('原提交的结果已删除。')
    ident = outcome['ids'][0]
    action = command['purpose']
    if action == 'team_train':
        return dict(ok=True, project_id=command['project'])
    if action in DRAFTS:
        return storage.get('scenarios', ident)
    if action in EVALUATION:
        from dataforge.evaluation.experiments import public_experiment

        items = [public_experiment(storage.get('experiments', i, detail=False)) for i in outcome['ids']]
        if action == 'batch':
            return dict(id=items[0]['batch_id'], name=items[0].get('batch_name', ''), experiments=items)
        return items[0]
    return dict(id=ident)


def submit(ctx, queue, action, body, *, on_accept=None, before_commit=None, current=None):
    if action not in ACTIONS or not ctx or (action in (*EVALUATION, *DRAFTS) and not ctx.full_access):
        raise Denied(403, '无权使用该操作。')
    token = body.get('submission_id')
    if 'submission_id' in body and (
        not isinstance(token, str) or not re.fullmatch('(?:[0-9a-f]{16}){1,2}', token)
    ):
        raise ValueError('提交编号无效。')
    with storage.connect() as db:
        enabled = not ctx.training_only and projects._enabled(db)
    if action == 'train' and 'reproduce' in body and (not token or not enabled):
        raise Denied(403, '需要个人项目和提交编号。')
    if not token or not enabled:
        result = _deliver(ctx, queue, action, body, None, before_commit=before_commit, current=current)
        if on_accept:
            on_accept(result)
        return result
    body = dict(body)
    with _LOCKS[int(token[:2], 16) % len(_LOCKS)]:
        command, fresh = _reserve(ctx, action, body, token)
        if not fresh:
            return _restore(ctx, queue, command)
        result = _deliver(ctx, queue, action, body, command, before_commit=before_commit, current=current)
        if on_accept:
            on_accept(result)
        _publish(ctx, command, _domain(ctx, queue, command))
        return result
