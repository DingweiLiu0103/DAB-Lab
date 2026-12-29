"""Independent, project-scoped ballots. No provider calls and no scores in the source trial."""

import json
import re
import secrets
from collections import Counter
from uuid import uuid4

from dataforge import storage as s
from dataforge.platform import audit, projects
from dataforge.web.auth import Denied

from . import pairs

CHOICES = ('a', 'b', 'tie', 'unknown', 'recuse')


def _init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS blind_rounds(
        id TEXT PRIMARY KEY,project TEXT NOT NULL,experiment TEXT NOT NULL,snapshot TEXT NOT NULL,
        payload TEXT NOT NULL,created TEXT NOT NULL,result TEXT, UNIQUE(project,snapshot))""")
    db.execute("""CREATE TABLE IF NOT EXISTS blind_votes(
        round TEXT NOT NULL,subject TEXT NOT NULL,reverse INTEGER NOT NULL,choice TEXT,
        revoked INTEGER DEFAULT 0, PRIMARY KEY(round,subject))""")


def _mask(value, labels):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    if len(text) > 5000:
        raise ValueError('盲评单条内容不能超过 5000 字')
    text = re.sub(
        r'https?://\S+|[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}|(?<!\d)\+?\d[\d -]{6,}\d[Xx]?',
        '［已隐藏］',
        text,
        flags=re.I,
    )
    for label in sorted(labels, key=len, reverse=True):
        text = re.sub(re.escape(label), '［匿名］', text, flags=re.I)
    return text


def _prepare(ctx, body, db):
    if not ctx.full_access:
        raise Denied(403, '仅完整管理员可发起盲评')
    names = body.get('reviewers')
    if (
        not isinstance(names, list)
        or not 2 <= len(names) <= 30
        or any(not isinstance(x, str) for x in names)
        or len(set(names)) != len(names)
    ):
        raise ValueError('请指定 2–30 位不同评审人')
    rows, ds = pairs.read(body)
    excluded = {ctx.username, ds.get('owner'), ds.get('created_by')}
    labels = set()
    models = []
    for row, model in rows:
        excluded.update(row['owners'])
        labels.update(model.get(k) for k in ('id', 'name', 'model', 'version'))
        models.append(dict(name=model['name'], version=model.get('version', '')))
    subjects = []
    for name in sorted(names):
        member = db.execute(
            """SELECT p.subject_id,m.permissions FROM team_members m JOIN platform_subjects p
            ON p.subject_id=m.subject JOIN training_members t ON t.username=p.owner
            WHERE m.project=? AND p.owner=? AND t.active=1""",
            (body['project_id'], name),
        ).fetchone()
        if not member or name in excluded or 'evaluate' not in json.loads(member[1]):
            raise ValueError('请排除样本相关人员并核对评审权限')
        subjects.append(member[0])
    labels.discard(None)
    labels.discard('')
    labels.update(names)
    labels.add(ctx.username)
    preview = dict(
        question=_mask(rows[0][0]['question'], labels), answers=[_mask(r['answer'], labels) for r, _ in rows]
    )
    snapshot = s.digest(
        [
            body['project_id'],
            body['revision'],
            body['experiment'],
            subjects,
            preview,
            [[r['id'], r['answer'], m] for r, m in rows],
        ]
    )
    return preview, snapshot, subjects, models


def _result(votes):
    counts = Counter(v for v in votes if v != 'recuse')
    valid = sum(counts[k] for k in CHOICES[:3])
    same = sum(counts[k] * (counts[k] - 1) for k in CHOICES[:3])
    return dict(
        counts={k: counts[k] for k in CHOICES[:-1]},
        agreement=round(same / (valid * (valid - 1)), 4) if valid > 1 else None,
    )


def _show(db, row, subject, admin):
    vote = db.execute(
        'SELECT reverse,choice FROM blind_votes WHERE round=? AND subject=? AND revoked=0',
        (row['id'], subject),
    ).fetchone()
    if not admin and not vote:
        return
    item = dict(id=row['id'], created=row['created'], locked=bool(admin or vote['choice'] or row['result']))
    if vote and vote['choice'] == 'recuse':
        return dict(item, recused=True)
    payload = json.loads(row['payload'])
    reverse = vote and vote['reverse']
    item.update(
        question=payload['question'], answers=payload['answers'][::-1] if reverse else payload['answers']
    )
    if admin:
        n, answered = db.execute(
            'SELECT count(*),count(choice) FROM blind_votes WHERE round=? AND revoked=0', (row['id'],)
        ).fetchone()
        item.update(assigned=n, answered=answered)
    if row['result']:
        result = json.loads(row['result'])
        result['models'] = payload['models']
        if reverse:
            counts = result['counts']
            counts['a'], counts['b'] = counts['b'], counts['a']
            result['models'].reverse()
        item['result'] = result
    return item


def handle(ctx, body):
    pid, action = body.get('project_id'), body.get('action')
    if not isinstance(pid, str):
        raise ValueError('请选择团队项目')
    with s.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        scope = projects.require(ctx, pid, 'evaluate', db=db)
        if (
            scope['personal']
            or type(body.get('revision')) is not int
            or scope['revision'] != body['revision']
        ):
            raise Denied(409, '请重新核对团队与权限')
        subject = projects._subject(ctx, db)
        _init(db)
        if action in ('preview', 'open'):
            preview, snapshot, subjects, models = _prepare(ctx, body, db)
            if action == 'preview':
                return dict(preview, snapshot=snapshot)
            if snapshot != body.get('snapshot'):
                raise ValueError('盲评内容已改变，请重新预览')
            old = db.execute(
                'SELECT id FROM blind_rounds WHERE project=? AND snapshot=?', (pid, snapshot)
            ).fetchone()
            if old:
                return dict(id=old[0])
            if db.execute('SELECT count(*) FROM blind_rounds WHERE project=?', (pid,)).fetchone()[0] >= 50:
                raise ValueError('项目最多保存 50 轮盲评，请先清理旧记录')
            ident = uuid4().hex
            db.execute(
                'INSERT INTO blind_rounds VALUES(?,?,?,?,?,?,NULL)',
                (ident, pid, body['experiment'], snapshot, json.dumps(dict(preview, models=models)), s.now()),
            )
            db.executemany(
                'INSERT INTO blind_votes(round,subject,reverse) VALUES(?,?,?)',
                [(ident, key, secrets.randbits(1)) for key in subjects],
            )
            audit.record(ctx, 'blind.open', db=db, project=pid, target=ident)
            return dict(id=ident)
        if action == 'list':
            records = db.execute('SELECT * FROM blind_rounds WHERE project=? ORDER BY rowid DESC', (pid,))
            return dict(items=[item for row in records if (item := _show(db, row, subject, ctx.full_access))])
        ident = body.get('id')
        if not isinstance(ident, str):
            raise ValueError('请选择盲评')
        row = db.execute('SELECT * FROM blind_rounds WHERE project=? AND id=?', (pid, ident)).fetchone()
        if not row:
            raise Denied(403, '盲评不可用')
        if action == 'vote':
            vote = db.execute(
                'SELECT * FROM blind_votes WHERE round=? AND subject=? AND revoked=0', (ident, subject)
            ).fetchone()
            if not vote or ctx.full_access:
                raise Denied(403, '无权参与该轮评审')
            choice = body.get('choice')
            if choice not in CHOICES or vote['choice'] or row['result']:
                raise ValueError('选择无效或已锁定')
            if vote['reverse'] and choice in ('a', 'b'):
                choice = 'b' if choice == 'a' else 'a'
            db.execute(
                'UPDATE blind_votes SET choice=? WHERE round=? AND subject=?', (choice, ident, subject)
            )
            return dict(locked=True)
        if not ctx.full_access:
            raise Denied(403, '仅管理员可结束盲评')
        if action == 'reveal':
            votes = [
                r[0]
                for r in db.execute('SELECT choice FROM blind_votes WHERE round=? AND revoked=0', (ident,))
            ]
            if row['result'] or None in votes or len(votes) - votes.count('recuse') < 2:
                raise ValueError('需全员提交或回避，至少两人独立提交，且不能重复揭示')
            db.execute('UPDATE blind_rounds SET result=? WHERE id=?', (json.dumps(_result(votes)), ident))
        elif action == 'remove':
            db.execute('DELETE FROM blind_votes WHERE round=?', (ident,))
            db.execute('DELETE FROM blind_rounds WHERE id=?', (ident,))
        else:
            raise ValueError('未知盲评操作')
        audit.record(ctx, 'blind.' + action, db=db, project=pid, target=ident)
        return dict(ok=True)
