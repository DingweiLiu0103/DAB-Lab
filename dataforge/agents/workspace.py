"""Short-lived, session-bound grants. Only the signed-in web UI can approve actions."""

import hashlib
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Literal

from pydantic import Field

from dataforge import storage as s
from dataforge.scenarios import workshop

from . import author, evaluation, flows, project_read
from .registry import SCOPES, TOOLS, Args, Id, parse, tool, visible

DECISIONS = {
    'publish': author.publish,
    'run': evaluation.start,
    'cancel': evaluation.cancel,
    **{k: flows.decide for k in ('flow_run', 'flow_publish', 'flow_increase')},
}
PENDING_SECONDS = 10 * 60


class Unauthorized(ValueError):
    pass


class Forbidden(ValueError):
    pass


class Issue(Args):
    label: str = Field(min_length=1, max_length=48)
    scopes: list[Literal['catalog', 'datasets', 'experiments', 'reports', 'projects', 'flows']] = Field(
        min_length=1, max_length=4
    )
    project_id: Id | None = None
    revision: int | None = Field(default=None, ge=1)
    minutes: Literal[15, 30, 60] = 30


class ProjectChat(project_read.Project):
    flows: bool = False


class Revoke(Args):
    grant_id: Id


class ActionId(Args):
    action_id: Id


class Revision(ActionId):
    version: int = Field(ge=1)
    tasks: list[dict] = Field(min_length=1, max_length=100)


class Decision(ActionId):
    approve: bool


def _digest(token):
    return hashlib.sha256(token.encode()).digest()


@dataclass
class Action:
    kind: str
    payload: dict
    preview: dict
    expires: float
    id: str = field(default_factory=s.uid)
    status: str = 'pending'
    result: dict = field(default_factory=dict)
    origin: str = ''

    def public(self):
        if self.status == 'pending' and self.expires <= time.time():
            self.status = 'expired'
        return dict(
            action_id=self.id,
            kind=self.kind,
            status=self.status,
            expires=self.expires,
            preview=self.preview,
            result=self.result,
        )


@dataclass
class Grant:
    owner: bytes
    label: str
    scopes: set
    expires: float
    embedded: bool = False
    id: str = field(default_factory=s.uid)
    drafts: dict = field(default_factory=dict)
    experiments: set = field(default_factory=set)
    actions: dict = field(default_factory=dict)
    author: dict = field(default_factory=lambda: {'id': 'lab-agent', 'model': '外部智能体'})
    turns: list = field(default_factory=list)
    running: object = None
    model_fingerprint: str = ''
    calls: int = 0
    writes: int = 0
    last_tool: str = ''
    binding: project_read.Binding | None = None
    flow: dict = field(default_factory=dict)

    def public(self):
        return dict(
            grant_id=self.id,
            project=self.binding.public() if self.binding else None,
            label=self.label,
            scopes=sorted(self.scopes),
            expires=self.expires,
            calls=self.calls,
            last_tool=self.last_tool,
        )

    def request(self, kind, payload, preview):
        pending = [a for a in self.actions.values() if a.public()['status'] == 'pending']
        for action in pending:
            if action.kind == kind and action.payload == payload:
                return action.public()
        if len(pending) >= 6:
            raise ValueError('待确认操作过多，请先在平台处理')
        if len(self.actions) >= 40:
            oldest = next(i for i, a in self.actions.items() if a.status != 'pending')
            del self.actions[oldest]
        action = Action(kind, payload, preview, min(self.expires, time.time() + PENDING_SECONDS))
        self.actions[action.id] = action
        return action.public()

    def invalidate(self):
        if self.running:
            self.running.stop.set()
        self.expires = 0


@tool('catalog', '查询确认结果')
def get_action(grant, args: ActionId):
    """确认后查询本连接的操作。approved 才表示已执行，读取 result 中的数据集或实验 ID。pending 时等待用户。"""
    action = grant.actions.get(args.action_id)
    if not action:
        raise ValueError('当前连接找不到该操作')
    return action.public()


class Hub:
    def __init__(self, accounts, queue=None, training_only=False):
        self.queue = queue
        self.training_only = training_only
        self.accounts = accounts
        self.lock = threading.RLock()
        self.changed = threading.Condition(self.lock)
        self.external = {}
        self.chats = {}

    def _prune(self):
        now = time.time()
        for index in (self.external, self.chats):
            for key, grant in list(index.items()):
                if grant.expires <= now or grant.owner not in self.accounts.sessions:
                    grant.invalidate()
                    del index[key]

    def require(self, grant):
        if not grant or grant.expires <= time.time() or not self.accounts.session_by_key(grant.owner):
            if grant:
                grant.invalidate()
            raise Unauthorized('智能体授权已失效，请重新连接')

        if grant.binding:
            try:
                grant.binding.check()
            except ValueError:
                grant.invalidate()
                raise Unauthorized('项目权限变化，请重新连接。') from None

    def clear(self, owner=None):
        with self.lock:
            for g in (*self.external.values(), *self.chats.values()):
                if owner is None or g.owner == owner:
                    g.invalidate()
            self._prune()
            self.changed.notify_all()

    def lookup(self, token):
        with self.lock:
            self._prune()
            grant = self.external.get(_digest(token))
            self.require(grant)
            return grant

    def issue(self, owner, body):
        spec = parse(Issue, body)
        with self.lock:
            self._prune()
            if len(self.external) >= 24:
                raise ValueError('请先撤销未使用的连接')
            token = 'dab_' + secrets.token_urlsafe(32)
            grant = Grant(owner, spec.label, set(spec.scopes) | {'catalog'}, time.time() + 60 * spec.minutes)
            if set(spec.scopes) & {'projects', 'flows'}:
                project_read.require(len(spec.scopes) == 1 and spec.project_id and spec.revision)
                grant.binding = project_read.bind(self, owner, spec)
                grant.scopes = {'projects', *spec.scopes}
            elif spec.project_id is not None or spec.revision is not None:
                raise ValueError('请单独选择项目授权。')
            self.require(grant)
            self.external[_digest(token)] = grant
            return {**grant.public(), 'token': token}

    def revoke(self, owner, body):
        target = parse(Revoke, body)
        with self.lock:
            for key, grant in self.external.items():
                if grant.owner == owner and grant.id == target.grant_id:
                    grant.invalidate()
                    del self.external[key]
                    return {'ok': True}
        raise ValueError('连接不存在或已失效')

    def chat(self, owner):
        with self.lock:
            self._prune()
            if owner not in self.chats:
                self.chats[owner] = Grant(
                    owner, '平台助手 · DSH', set(SCOPES) - {'projects', 'flows'}, time.time() + 8 * 3600, True
                )
            grant = self.chats[owner]
            self.require(grant)
            return grant

    def reset(self, owner, body=None):
        with self.lock:
            spec = parse(ProjectChat, body) if body else None
            link = project_read.bind(self, owner, spec) if spec else None
            if owner in self.chats:
                self.chats[owner].invalidate()
            self._prune()
            if link:
                chat = self.chat(owner)
                chat.binding = link
                chat.scopes = {'projects', 'flows'} if spec.flows else {'projects'}
            self.changed.notify_all()
        return {'ok': True}

    def dispatch(self, grant, name, arguments):
        with self.lock:
            self.require(grant)
            item = visible(grant).get(name) if isinstance(name, str) else None
            if not item:
                raise Forbidden('未知工具或此连接未获授权')
            if not grant.embedded and (grant.calls >= 1200 or (item.writes and grant.writes >= 80)):
                raise ValueError('当前连接已达到工具调用上限')
            grant.calls += 1
            grant.writes += int(item.writes)
            grant.last_tool = name
            args = parse(item.args, arguments)
            if grant.binding:
                from dataforge.web.auth import Denied

                try:
                    result = item.execute(grant, args)
                except (Denied, ValueError):
                    raise ValueError('项目或版本不可用，请重新核对。') from None
                self.require(grant)
                return result
            return item.execute(grant, args)

    def recover(self, owner, body):
        """Resume a saved write in the last interrupted turn without rerunning the model."""
        spec = parse(author.Version, body)
        with self.lock:
            grant = self.chats.get(owner)
            self.require(grant)
            turn = grant.turns[-1] if grant.turns else None
            if not turn or grant.running or turn.status not in ('error', 'stopped'):
                raise ValueError('没有可恢复的中断轮次')
            last = next((s for s in reversed(turn.trace) if s['ok'] and s.get('draft_id')), {})
            if (
                last.get('name') != 'write_questions'
                or last.get('draft_id') != spec.draft_id
                or last.get('version') != spec.version
                or any(s.get('action_id') for s in turn.trace)
            ):
                raise ValueError('请重新查看草稿或已有申请')
            receipt = author.request_publish(grant, spec)
            turn.trace.append(
                dict(
                    name='request_publish',
                    label='手动恢复核对',
                    ok=True,
                    action_id=receipt['action_id'],
                    call=turn.calls,
                    elapsed_ms=0,
                )
            )
            turn.revision += 1
            return receipt

    def revise(self, owner, body):
        """Browser-only review. Replacing a pending request never grants the model access to the edits."""
        spec = parse(Revision, body)
        with self.lock:
            self._prune()
            grant = self.chats.get(owner)
            self.require(grant)
            previous = grant.actions.get(spec.action_id)
            if not previous or previous.kind != 'publish' or previous.public()['status'] != 'pending':
                raise ValueError('发布申请已失效，请重新查看操作记录')
            if grant.running:
                raise ValueError('请等待本轮回复结束后再修改')
            if previous.payload['version'] != spec.version:
                raise ValueError('请重新核对草稿版本')
            # edit checks the stored version and validates answers, including local SQL.
            doc = workshop.edit({**previous.payload, 'tasks': spec.tasks})
            previous.status = 'replaced'
            fresh = grant.request(
                'publish', {'id': doc['id'], 'version': doc['version']}, author.draft_summary(doc)
            )
            grant.actions[fresh['action_id']].origin = previous.origin or previous.id
            return fresh

    def decide(self, owner, body):
        spec = parse(Decision, body)
        with self.lock:
            self._prune()
            for g in (*self.chats.values(), *self.external.values()):
                if g.owner != owner or spec.action_id not in g.actions:
                    continue
                self.require(g)
                action = g.actions[spec.action_id]
                if action.public()['status'] != 'pending':
                    raise ValueError('操作已处理或已过期')
                if not spec.approve:
                    action.status = 'rejected'
                else:
                    # Consume before doing any work. A retry cannot launch twice.
                    action.status = 'failed'
                    try:
                        if action.origin and action.kind == 'publish':
                            # A human correction is a new, version-bound approval, not
                            # a grant to read or write the new draft in another turn.
                            published = workshop.publish({**action.payload, 'reviewed': True})
                            action.result = {
                                **author.draft_summary(published['draft']),
                                'dataset_id': published['dataset']['id'],
                            }
                        else:
                            action.result = DECISIONS[action.kind](g, action.payload)
                    except ValueError:
                        action.result = {'error': '执行失败，请在平台核对配置后重新申请'}
                        raise
                    action.status = 'approved'
                return action.public()
        raise ValueError('操作不存在或连接已失效')

    def busy(self, owner):
        """Read the session's running indicator without creating a conversation."""
        with self.lock:
            chat = self.chats.get(owner)
            return bool(chat and chat.expires > time.time() and chat.running)

    def pending(self, owner):
        """The navigation badge should not start DSH or create a conversation."""
        with self.lock:
            self._prune()
            return sum(
                action.status == 'pending' and action.expires > time.time()
                for g in (*self.chats.values(), *self.external.values())
                if g.owner == owner
                for action in g.actions.values()
            )

    def state(self, owner):
        from . import runtime

        with self.lock:
            chat = self.chat(owner)
            grants = [g for g in self.external.values() if g.owner == owner]
            actions = [
                {
                    **act.public(),
                    'label': g.label,
                    'origin': act.origin,
                    'embedded': g.embedded,
                    'destinations': act.payload.get('destinations', []),
                }
                for g in [chat, *grants]
                for act in g.actions.values()
            ]
            return dict(
                runtime=runtime.status(),
                scopes=SCOPES,
                projects=project_read.choices(self, owner),
                project=chat.binding.public() if chat.binding else None,
                flows='flows' in chat.scopes,
                connections=[g.public() for g in grants],
                actions=actions,
                turns=[t.public() for t in chat.turns],
                busy=bool(chat.running),
                tools=[
                    dict(
                        name=i.name,
                        title=i.label,
                        scope=i.scope,
                        description=i.description,
                        external_only=i.external_only,
                    )
                    for i in TOOLS.values()
                ],
            )
