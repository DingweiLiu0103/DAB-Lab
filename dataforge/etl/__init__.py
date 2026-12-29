"""Opt-in handoff to one approved SeaTunnel job at a time."""

import base64
import re
import uuid
from datetime import date

from dataforge import env as runtime_env
from dataforge import storage as s
from dataforge.scenarios import workshop
from dataforge.training import recipes

from . import backfill, bindings, config, dolphin, ledger, parts, results

ACTIVE = {'SUBMITTED_SUCCESS', 'RUNNING_EXECUTION', 'SERIAL_WAIT', 'READY_PAUSE', 'PAUSE', 'FAILOVER'}
TERMINAL = {'conflict', 'failed', 'cancelled', 'discarded', 'ready'}
MANAGE = {
    'catalog': set(),
    'definition': {'code'},
    'unbind': {'workflow'},
    'bind': {'code', 'version', 'output', 'fingerprint', 'previous', 'rules'},
}
ACTIONS = {
    **MANAGE,
    'gaps': {'workflow', 'version', 'first', 'last'},
    'backfill': {'workflow', 'version', 'first', 'last', 'proof', 'confirmed'},
    'check': {'workflow', 'version'},
    'start': {'workflow', 'version', 'date'},
    'refresh': {'id'},
    'read': {'id'},
    'cancel': {'id'},
    'retry': {'id'},
    'preview': {'id'},
    'slice': {'id', 'sha256', 'first', 'count', 'columns', 'confirmed'},
    'training': {'id', 'sha256'},
    'scenario': {'id', 'sha256'},
}


def configured(training):
    return Integration(runtime_env.get('DATAFORGE_ETL_CONFIG'), runtime_env.get('DATAFORGE_ETL_LANDING'), training)


class Integration:
    workspace_project = None
    review = None

    def __init__(self, path, root, training, *, validated=None, initialize=True):
        self.training = training
        self.client = None
        self.error = '尚未接入海豚，请配置工作流和 SeaTunnel 结果目录'
        if not path and not root:
            return
        try:
            url, token, project, self.fixed, self.root, self.editable = validated or config.load(path, root)
        except (ValueError, TypeError, KeyError, AttributeError, OSError, RecursionError):
            self.error = 'ETL 配置无效，请在服务端核对配置文件和结果目录'
            return
        self.origin = s.digest([url.geturl(), project])
        self.client = dolphin.Client(url, token, project)
        if initialize:
            ledger.init()

    @property
    def flows(self):
        if not self.editable:
            return self.fixed
        fixed = {f['code'] for f in self.fixed}
        return self.fixed + [f for f in ledger.bindings(self.origin) if f['code'] not in fixed]

    def status(self, offset=0, workflow=None, version=None, *, day=None, group=None):
        if not self.client:
            return dict(enabled=False, message=self.error)
        flows = self.flows
        try:
            planned = backfill.calendars(self)
        except ValueError:
            # Keep history and reconciliation available. Starts still validate the file.
            planned = {}
        binding = None
        if workflow is not None or version is not None:
            binding = s.digest([self.origin, self._flow(workflow, version, flows)])
        return dict(
            enabled=True,
            editable=self.editable,
            calendars=[f['id'] for f in flows if f['code'] in planned],
            training=bool(self.training),
            **ledger.listing(
                offset,
                binding,
                workflows={s.digest([self.origin, f]): f for f in flows},
                day=day,
                group=group,
            ),
        )

    def _flow(self, ident, version, flows=None):
        if type(version) is int:
            for flow in self.flows if flows is None else flows:
                if flow['id'] == ident and flow['version'] == version:
                    return flow
        raise ValueError('请选择已配置的工作流版本')

    def dispatch(self, body, actor, authorize=lambda: None):
        if not self.client:
            raise ValueError(self.error)
        action = body.get('action')
        if not isinstance(action, str) or action not in ACTIONS:
            raise ValueError('未知的 ETL 操作')
        fields = set(body) - {'action'}
        candidate = None
        if action == 'bind':
            fields.discard('native')
        if action == 'refresh' and 'instance' in fields:
            candidate = body['instance']
            if not config.positive(candidate):
                raise ValueError('海豚实例编号无效')
            fields.remove('instance')
        if fields != ACTIONS[action]:
            raise ValueError('请核对 ETL 参数')
        if action in ('gaps', 'backfill'):
            return backfill.handle(self, body, actor, authorize)
        if action in MANAGE:
            return bindings.manage(self, body, actor, authorize)
        if action in ('check', 'start'):
            flow = self._flow(body['workflow'], body['version'])
            if action == 'check':
                self.client.check(flow)
                return dict(ok=True)
            day = body['date']
            if not isinstance(day, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', day):
                raise ValueError('请按 YYYY-MM-DD 填写业务日期')
            try:
                date.fromisoformat(day)
            except ValueError:
                raise ValueError('业务日期无效') from None
            return self._start(flow, day, actor, authorize)

        if not isinstance(body['id'], str) or not re.fullmatch('[a-f0-9]{32}', body['id']):
            raise ValueError('批次编号无效')
        run = ledger.load(body['id'])
        if run.get('workspace_project') != self.workspace_project:
            raise ValueError('批次不存在')
        if action == 'slice':
            return parts.derive(run, dict(body, actor=actor), authorize)
        if action == 'read':
            return ledger.public(run, {s.digest([self.origin, f]) for f in self.flows})
        if action in ('preview', 'training', 'scenario'):
            return self._consume(action, run, body.get('sha256'), authorize)
        flow = run.get('contract') or self._flow(run['workflow'], run['version'])
        if run.get('contract') and (action == 'retry' or not self.editable):
            self._flow(run['workflow'], run['version'])
        if s.digest([self.origin, flow]) != run['binding']:
            raise ValueError('流程绑定已变化，请恢复批次创建时的配置后核对')
        if run.get('native') and action in ('cancel', 'retry'):
            raise ValueError('原生实例请在海豚核对和操作')
        if action == 'retry':
            if run['state'] not in ('failed', 'cancelled', 'discarded'):
                raise ValueError('仅确认失败、已停止或已丢弃的批次可重新运行')
            return self._start(flow, run['date'], actor, authorize, run)
        if candidate and run.get('instance'):
            raise ValueError('批次已有实例，不能更改')
        if run['state'] in TERMINAL or (action == 'cancel' and run.get('stop_requested')):
            return ledger.public(run)
        instance, state = self.client.inspect(run, candidate)
        authorize()
        run.update(instance=instance, checked_at=s.now(), suspended=False, check_errors=0)
        run.pop('check_error', None)
        run.pop('retry_at', None)
        if action == 'cancel':
            if state not in ('RUNNING_EXECUTION', 'SERIAL_WAIT', 'READY_PAUSE', 'PAUSE'):
                raise ValueError('当前海豚状态不允许停止，请先同步进度')
            run.update(state='stopping', stop_requested=True, message='已申请停止，请同步核对海豚最终状态')
            ledger.update(run)
            try:
                self.client.stop(instance)
            except dolphin.Unavailable:
                run['message'] = '未收到停止回执，请到海豚核对并同步进度'
                return ledger.update(run)
            return ledger.public(run)
        return self._sync(run, state, flow, authorize)

    def _start(self, flow, day, actor, authorize, previous=None, *, prepared=None):
        if not prepared and flow['code'] in backfill.calendars(self):
            raise ValueError('该流程由海豚定时，请先预览漏跑分区。')
        batch = s.digest([self.origin, flow['code'], flow['version'], day])
        latest = ledger.latest(batch)
        if latest and (not previous or latest['id'] != previous['id']):
            if self.workspace_project and (
                latest.get('workspace_project') != self.workspace_project
                or latest['binding'] != s.digest([self.origin, flow])
                or self.review
                and latest.get('selection', {}).get('proof') != self.review['proof']
            ):
                raise ValueError('当日批次对应其他发布版本，请核对原记录。')
            return ledger.public(latest)
        task, task_version = prepared[0] if prepared else self.client.check(flow)
        authorize()
        now = s.now()
        run = dict(
            id=uuid.uuid4().hex,
            actor=actor,
            project=self.client.project,
            created_at=now,
            updated_at=now,
            workflow=flow['id'],
            name=flow['name'],
            batch=batch,
            binding=s.digest([self.origin, flow]),
            date=day,
            code=flow['code'],
            version=flow['version'],
            task=task,
            task_version=task_version,
            attempt=1 if not previous else previous['attempt'] + 1,
            revision=1,
            state='unknown',
            message='尚未确认提交结果，请同步原批次，勿重复发起',
        )
        if self.workspace_project:
            run['workspace_project'] = self.workspace_project
            if self.review:
                run['selection'] = self.review
        if 'definition' in flow:
            self._flow(flow['id'], flow['version'])
            run['contract'] = flow
        # Commit the intent before the one non-idempotent call, even on a crash or lost response.
        if not ledger.reserve(run, guard=prepared[1] if prepared else None):
            winner = ledger.latest(batch)
            if self.workspace_project and (
                winner['binding'] != run['binding']
                or self.review
                and winner.get('selection', {}).get('proof') != self.review['proof']
            ):
                raise ValueError('批次绑定变化，请核对原记录。')
            return ledger.public(winner)
        if self.workspace_project:
            staged = False
            try:
                authorize()
                if self.review:
                    from . import delivery

                    delivery.stage(self.staging, run, self.projections)
                    staged = bool(self.projections)
                    authorize()
            except Exception:
                run.update(state='failed', message='权限或工作流版本已变化，未提交')
                ledger.update(run)
                if staged:
                    delivery.cleanup(self.staging, run)
                raise
        try:
            instance = self.client.start(run)
        except dolphin.Unavailable:
            return ledger.public(run)
        run.update(instance=instance, state='pending', message='海豚已接收任务')
        return ledger.update(run)

    def _sync(self, run, state, flow, authorize):
        snapshot = None
        if state in ('FAILURE', 'STOP'):
            status, message = (
                ('failed', '海豚执行失败，请在海豚核对实例日志')
                if state == 'FAILURE'
                else ('cancelled', '海豚已停止执行')
            )
        elif state == 'SUCCESS':
            if run.get('stop_requested'):
                status, message = 'discarded', '停止申请后海豚返回成功，本批次未接收结果'
            elif not (task_instance := self.client.successful_task_id(run)):
                status, message = 'invalid', '未核对到本流程成功的 SeaTunnel 节点'
            else:
                run['task_instance'] = task_instance
                try:
                    if flow.get('format') == 'parts-v1':
                        return parts.receive(self.root, run, flow, authorize)
                    snapshot, metrics = results.receive(self.root, run['id'], flow)
                    if run.get('selection') and metrics['sha256'] != run['selection']['sha256']:
                        snapshot = None
                        raise ValueError('海豚输出与预览不一致，已隔离。')
                except ledger.Changed:
                    return ledger.public(ledger.load(run['id']))
                except ValueError as exc:
                    status, message = 'invalid', str(exc) or '结果清单无效'
                else:
                    run.update(metrics)
                    status, message = 'ready', '已校验并保存快照'
        elif state == 'READY_STOP' or (
            isinstance(state, str) and state in ACTIVE and run.get('stop_requested')
        ):
            status, message = 'stopping', '等待海豚确认停止'
            run['stop_requested'] = True
        elif isinstance(state, str) and state in ACTIVE:
            status, message = {
                'SUBMITTED_SUCCESS': ('pending', '海豚已接收任务'),
                'PAUSE': ('paused', '海豚已暂停任务'),
                'READY_PAUSE': ('paused', '海豚正在暂停'),
                'SERIAL_WAIT': ('running', '等待海豚调度'),
            }.get(state, ('running', '工作流执行中'))
        else:
            raise ValueError('无法确认海豚运行状态，请稍后同步')
        authorize()
        if status == 'invalid':
            run['checks'] = run.get('checks', 0) + 1
            run['suspended'] = run['checks'] >= 4
        run.update(state=status, remote_state=state, message=message)
        try:
            return ledger.update(run, snapshot=snapshot)
        except ledger.Changed:
            return ledger.public(ledger.load(run['id']))

    def _consume(self, action, run, sha256, authorize):
        if run['state'] != 'ready':
            raise ValueError('仅可使用已通过校验的快照')
        if action == 'preview':
            if run.get('parts'):
                rows = parts.extract(run, 1, min(5, run['rows']), run['columns'])
            else:
                _, rows = recipes.read_csv(ledger.read(run))
            return dict(sample=rows[:5], columns=run['columns'], sha256=run['sha256'])
        if run.get('parts'):
            raise ValueError('请先明确选择分片快照的行范围和列，派生小表。')
        if (
            action == 'scenario'
            and run.get('parent')
            and (run['rows'] > 5000 or len(run['columns']) > 40 or run['size'] > 4 * 1024**2)
        ):
            raise ValueError('请从原快照重新派生，出题最多 5000 行、40 列和 4 MiB。')
        if sha256 != run['sha256']:
            raise ValueError('请重新核对快照指纹')
        key = 'dataset_id' if action == 'training' else 'scenario_id'
        if action == 'scenario' and run.get(key):
            return ledger.public(run)
        encoded = base64.b64encode(ledger.read(run)).decode('ascii')
        title = f'{run["name"][:35]} · {run["date"]} · {run["id"][:8]}'
        if action == 'training':
            if not self.training:
                raise ValueError('尚未启用训练工作台')
            authorize()
            item = self.training.save_dataset(
                dict(name=title, kind='csv', data=encoded), owner='', reuse=True
            )
            if run.get(key) == item['id']:
                return ledger.public(run)
            run[key] = item['id']
            return ledger.update(run)
        draft = workshop.build_draft(
            dict(
                kind='table',
                title=title,
                quantity=5,
                share_examples=False,
                brief='根据这批业务记录设计可用本地 SQL 核对的问题。',
                file=dict(name='result.csv', content=encoded),
            )
        )
        authorize()
        run[key] = draft['id']
        return ledger.update(run, draft=draft)
