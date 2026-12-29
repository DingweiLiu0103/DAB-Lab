# 旧工作区资源归属预检（#64）Implementation Plan

> **For agentic workers**　逐项执行时使用 `superpowers:executing-plans`。选择分工执行时可使用 `superpowers:subagent-driven-development`。通过 `- [ ]` 记录实施进度。

**Goal**　在明确指定的静态备份上运行一个只读命令，统计旧工作区与可选训练库的归属，列出禁止自动迁移的原因。

**Architecture**　把预检与服务启动分开。只读打开已完成检查点的私有副本，按现有表结构核对身份、对象类型与持久化训练记录。输出聚合数和固定原因码，任何状态都不提供共享授权。

**Tech Stack**　Windows Python 3.12、标准库 `sqlite3`、`argparse`、`unittest`。运行命令不依赖 Web、训练镜像或第三方数值库。

## Global Constraints

- [#64](../../../TODO.md#ownership-check) 已实现为[离线命令](../../development.md#旧工作区归属预检)。下文保留设计时的代码样例，实际实现见 [legacy.py](../../../dataforge/platform/legacy.py)。没有新增 Web API。分配稳定 ID、回填、版本升级和回退属于 #65。
- 先按[协作指南](../../../AGENTS.md)核对工作树。若有正式评测，在独立工作树实施。全程使用临时账号和合成数据，不在日常工作区运行预检。
- 仅对已停写、一致、已完成 WAL 检查点且没有并发改动的本地备份使用 `immutable=1`。它不能证明两个文件来自同一恢复点。先核对备份批次，发现日志旁文件就拒绝打开，禁止手动删除旁文件来绕过检查。
- 命令不导入存储初始化或训练队列，不生成设置码、打开密钥、查询正文、上传文件或写数据库。只有测试夹具调用原有构造器生成空库。
- 本计划针对盘点时的表结构。更老的库缺少 `owner`、报告表或必需列时停止，保留原备份供 #65 单独识别版本。未配置训练与错误的训练路径必须明确区分。
- [#111](../../../TODO.md#etl-done) 之后，启用过 ETL 的工作区还可能包含 [`etl_runs` 和 `etl_snapshots`](../../../dataforge/etl/ledger.py)。[台账检查](../../../dataforge/platform/legacy_etl.py)已覆盖无表、两表以及含 `etl_bindings` 的三表工作区，按原管理员私有范围分别计数，核对快照摘要与下游引用，不读取 CSV 正文或外部凭据。

---

## 文件与判断依据

| 实施时的文件 | 职责 |
| --- | --- |
| 新建 `dataforge/platform/__init__.py` | 保持导入无副作用 |
| 新建 `dataforge/platform/legacy.py` | 静态文件校验、按域计数和命令行输出 |
| 新建 `tests/test_legacy.py` | 用现有初始化代码建立临时两库，检查分类、只读和退出码 |
| 更新 `docs/development.md`、`TODO.md` | 实际交付时记录输入前提、退出码、回归结果和新的统计 |

| 已核对的现有实现 | 预检规则 |
| --- | --- |
| [账号](../../../dataforge/web/auth.py)和[工作区](../../../dataforge/storage.py) | 管理员是 `local_admin.id=1`。工作区对象按固定类型计数，留在管理员私有范围，逐题记录和预算单独计数。未知类型只计入 `unknown`。缺管理员或与成员重名时阻断 |
| [队列](../../../dataforge/training/queue.py)和[评估](../../../dataforge/training/assessments.py) | 空字符串归管理员。成员须精确匹配用户名，不能折叠大小写。报告和阈值按自己的保存者计数，不能从任务继承。原任务已删的回执仍要保留 |
| [处理版本](../../../dataforge/training/recipes.py)与[临时预览](../../../dataforge/training/checks.py) | `dataset_plans` 通过 `dataset_id` 关联父表，失联计入未知。预览、工作进程、调度和全局配额不作为个人资产迁移。停用成员即便没有资源也要计数，有资源则阻断自动分配 |

## 任务 1 · 在两库副本上产生可复算的归属统计

**文件**　新建 `tests/test_legacy.py`、`dataforge/platform/__init__.py`、`dataforge/platform/legacy.py`。

**接口**　`preflight(workspace: Path, training: Path | None) -> dict`。返回 `workspace` 统计、`training` 各表分类或 `None`、排序去重后的 `blocked`。未出现的分类视为 0。各表分别计数，子表记录不能累加成唯一资产数。

- [x] **1.1** 在 `tests/test_legacy.py` 放入以下测试。仅在临时目录用现有表结构造数据，用无意义占位字节满足非空约束。

```python
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dataforge import storage
from dataforge.platform import legacy
from dataforge.training.queue import Queue
from dataforge.web.auth import Accounts


class OwnershipTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(storage, 'DATA', self.root))
        storage.init()
        self.state = Accounts(self.root, 8771).path
        self.jobs = Queue(self.root).path
        with storage.connect() as db:
            db.execute("INSERT INTO local_admin VALUES(1,'admin_test',X'00',X'00')")
            db.executemany(
                "INSERT INTO training_members VALUES(?,X'00',X'00',?,1)",
                [('member_A', 1), ('member_B', 1), ('disabled_X', 0)],
            )
            db.execute("INSERT INTO objects VALUES('experiments','run_test','private_payload')")

    def files(self):
        return {f.name: f.read_bytes() for f in self.root.iterdir() if f.is_file()}

    def test_ownership(self):
        with Queue(self.root).open(True) as db:
            names = ['', 'member_A', 'member_B', 'disabled_X', 'member_a']
            db.executemany('INSERT INTO jobs(id,owner) VALUES(?,?)', enumerate(names))
            db.execute("INSERT INTO assessments VALUES('a','member_B',0,'{}','{}','[]')")
            db.execute("INSERT INTO thresholds VALUES('1','','{}')")
            db.execute("INSERT INTO submissions VALUES('member_A','s','d','deleted')")
            db.execute("INSERT INTO datasets VALUES('t','member_A','n','csv',0,'d',X'00')")
            db.executemany("INSERT INTO dataset_plans VALUES(?,'{}')", [('t',), ('orphan',)])
        before = self.files()
        result = legacy.preflight(self.state, self.jobs)
        self.assertEqual(result, legacy.preflight(self.state, self.jobs))
        self.assertTrue(before == self.files())
        self.assertEqual(result['blocked'], ['inactive', 'unknown'])
        self.assertEqual(result['workspace']['objects'], {'experiments': 1})
        rows = result['training']
        self.assertEqual(rows['jobs'], dict(admin=1, member=2, inactive=1, unknown=1))
        self.assertEqual(rows['dataset_plans'], dict(member=1, unknown=1))
        for name in ('assessments', 'submissions', 'datasets'):
            self.assertEqual(rows[name], dict(member=1))
        self.assertEqual(rows['thresholds'], dict(admin=1))
        self.assertNotRegex(json.dumps(result), 'member_A|member_B|disabled_X|run_test|private_payload')

    def test_no_training(self):
        self.jobs.unlink()
        result = legacy.preflight(self.state, None)
        self.assertIsNone(result['training'])
        self.assertEqual(result['blocked'], [])
        with self.assertRaises(FileNotFoundError):
            legacy.preflight(self.state, self.jobs)
        self.assertFalse(self.jobs.exists())

    def test_unresolved_admin(self):
        with storage.connect() as db:
            db.execute('DELETE FROM local_admin')
            db.execute("INSERT INTO objects VALUES('private_kind','x','{}')")
        result = legacy.preflight(self.state, None)
        self.assertEqual(result['blocked'], ['admin_unresolved', 'unknown_kind'])
        self.assertNotIn('private_kind', json.dumps(result))

    def test_reject_unsafe_inputs(self):
        with self.assertRaises(ValueError):
            legacy.preflight(self.state, self.state)
        for suffix in ('-wal', '-shm', '-journal'):
            marker = Path(str(self.state) + suffix)
            marker.touch()
            with self.assertRaises(ValueError):
                legacy.preflight(self.state, None)
            marker.unlink()
        with Queue(self.root).open(True) as db:
            db.execute('ALTER TABLE jobs DROP COLUMN owner')
        with self.assertRaises(sqlite3.Error):
            legacy.preflight(self.state, self.jobs)
```

- [x] **1.2** 在根目录运行单测。首次应因找不到 `dataforge.platform` 或 `legacy` 而失败，核对失败原因。

```powershell
$env:PYTHONUTF8 = '1'
$python = (Resolve-Path '.\.venv\Scripts\python.exe').Path
& $python -m unittest tests.test_legacy -v
```

- [x] **1.3** 创建内容仅为 `"""Project and migration checks."""` 的包入口，在 `dataforge/platform/legacy.py` 实现预检。SQL 表名仅来自模块内的固定列表。

```python
"""Read-only ownership preflight for stationary, checkpointed backups."""

import sqlite3
from collections import Counter
from contextlib import closing, contextmanager
from pathlib import Path

KINDS = {'models', 'datasets', 'experiments', 'scenarios', 'submissions', 'benchmarks', 'imported-benchmarks'}
OWNED = ('datasets', 'jobs', 'assessments', 'thresholds', 'submissions')


@contextmanager
def snapshot(path: Path):
    file = path.resolve(strict=True)
    if not file.is_file() or any(
        Path(str(file) + suffix).exists() for suffix in ('-wal', '-shm', '-journal')
    ):
        raise ValueError('snapshot_required')
    with closing(sqlite3.connect(file.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        yield db


def preflight(workspace: Path, training: Path | None) -> dict:
    blocked = set()
    with snapshot(workspace) as db:
        admin = db.execute('SELECT username FROM local_admin WHERE id=1').fetchone()
        members = dict(db.execute('SELECT username,active FROM training_members'))
        if not admin or not admin[0] or admin[0] in members:
            blocked.add('admin_unresolved')
        if any(not name or active not in (0, 1) for name, active in members.items()):
            blocked.add('invalid_member')
        kinds = Counter()
        for (kind,) in db.execute('SELECT kind FROM objects'):
            kinds[kind if kind in KINDS else 'unknown'] += 1
        if kinds['unknown']:
            blocked.add('unknown_kind')
        state = {t: db.execute(f'SELECT count(*) FROM {t}').fetchone()[0] for t in ('trials', 'call_budgets')}
        state.update(
            objects=dict(kinds), members=len(members), inactive=sum(v == 0 for v in members.values())
        )

    def counts(owners):
        result = Counter()
        for (owner,) in owners:
            if owner == '':
                key = 'admin' if 'admin_unresolved' not in blocked else 'unknown'
            elif not owner or owner not in members or members[owner] not in (0, 1):
                key = 'unknown'
            else:
                key = 'member' if members[owner] else 'inactive'
            if key in ('inactive', 'unknown'):
                blocked.add(key)
            result[key] += 1
        return dict(result)

    rows = None
    if training is not None:
        if workspace.samefile(training):
            raise ValueError('different_files_required')
        with snapshot(training) as db:
            rows = {t: counts(db.execute(f'SELECT owner FROM {t}')) for t in OWNED}
            rows['dataset_plans'] = counts(
                db.execute('SELECT d.owner FROM dataset_plans p LEFT JOIN datasets d ON d.id=p.dataset_id')
            )
    return dict(workspace=state, training=rows, blocked=sorted(blocked))
```

- [x] **1.4** 再运行 `& $python -m unittest tests.test_legacy -v`，预期 4 项通过。核对重复扫描前后的文件集合和所有字节一致，检查未输出账号、路径、对象标识或正文。

- [ ] **1.5** 复核差异，单独提交本次预检逻辑和测试。提交前用 `git diff --cached --stat` 与 `git diff --cached --check` 确认范围。

```powershell
git add -- dataforge/platform/__init__.py dataforge/platform/legacy.py tests/test_legacy.py
git diff --cached --stat
git diff --cached --check
git commit --only -m "feat(platform): inspect ownership on offline backups" -- dataforge/platform/__init__.py dataforge/platform/legacy.py tests/test_legacy.py
```

## 任务 2 · 让运维人员显式选择备份并检查退出码

**文件**　修改 `tests/test_legacy.py`、`dataforge/platform/legacy.py`、[开发指南](../../development.md)和[清单](../../../TODO.md)。

**接口**　`main(argv: list[str] | None = None) -> int` 调用任务 1 的 `preflight`。0 表示所选范围未发现归属阻断，1 表示发现要核对的记录，2 表示命令参数或备份不合要求。调用者以退出码判断，禁止将 0 当作迁移或共享许可。

- [x] **2.1** 在 [test_legacy_cli.py](../../../tests/test_legacy_cli.py) 中增加命令行测试。

```python
    def test_command(self):
        def check(code, *extra):
            with redirect_stdout(io.StringIO()) as stream:
                status = legacy.main(['--workspace-db', str(self.state), *extra])
            self.assertEqual(status, code)
            self.assertNotIn(str(self.root), stream.getvalue())
            return json.loads(stream.getvalue())['blocked']

        self.assertEqual(check(0, '--without-training'), [])
        with Queue(self.root).open(True) as db:
            db.execute("INSERT INTO jobs(id,owner) VALUES('j','missing_user')")
        self.assertEqual(check(1, '--training-db', str(self.jobs)), ['unknown'])
        missing = str(self.root / 'missing.sqlite')
        self.assertEqual(check(2, '--training-db', missing), ['invalid_snapshot'])
```

- [x] **2.2** 运行 `& $python -m unittest tests.test_legacy_cli.LegacyCommandTests.test_main_status_and_fixed_snapshot_errors -v`。预期失败且指出模块没有 `main`。

- [x] **2.3** 在 `dataforge/platform/legacy.py` 文件末尾加入以下入口。对于操作系统和 SQLite 错误只提供通用原因码，避免回显文件路径。

```python
def main(argv: list[str] | None = None) -> int:
    import argparse
    import json

    class Parser(argparse.ArgumentParser):
        def error(self, message):
            self.exit(2, 'invalid_arguments\n')

    parser = Parser(allow_abbrev=False)
    parser.add_argument('--workspace-db', required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--training-db', type=Path)
    mode.add_argument('--without-training', action='store_true')
    args = parser.parse_args(argv)
    try:
        result = preflight(args.workspace_db, args.training_db)
    except (OSError, ValueError, sqlite3.Error, RuntimeError):
        print('{"blocked":["invalid_snapshot"]}')
        return 2
    print(json.dumps(result, sort_keys=True))
    return int(bool(result['blocked']))


if __name__ == '__main__':
    raise SystemExit(main())
```

- [x] **2.4** 执行以下检查。帮助应说明两个训练参数互斥。三组专项测试共 25 项。其余结果与[当前基线](../../../TODO.md#baseline)按用例和环境核对，不能以主机跳过代替容器验收。

```powershell
& $python -m dataforge.platform.legacy --help
& $python -m unittest tests.test_legacy tests.test_legacy_etl tests.test_legacy_cli -v
$env:DATAFORGE_REQUIRE_DSH = '1'
& $python -m unittest discover -s tests -v
git diff --check
```

- [x] **2.5** 在开发指南的「回归检查」下增加「旧工作区归属预检」，记录以下用法。只有当备份清单明确证明没有启用训练时，才用 `--without-training`。

> 将两份同批次、停写且无日志旁文件的备份放在隔离目录 `.runtime/rehearsal`。在仓库根执行以下命令之一。命令不会修复或分配归属。退出码 1 时由管理员在隔离环境按原因核对，2 时重新核对备份批次、文件与表结构。没有阻断也需要另行验证数据完整性和访问范围。

```powershell
& $python -m dataforge.platform.legacy --workspace-db .runtime/rehearsal/state.sqlite --training-db .runtime/rehearsal/jobs.sqlite
& $python -m dataforge.platform.legacy --workspace-db .runtime/rehearsal/state.sqlite --without-training
```

- [x] **2.6** 仅在代码已进入工程且验收通过后，更新 #64、统计、下一步与验证记录。只选择本次文档改动，检查其他人的暂存内容不混入本次提交。

```powershell
git add -- dataforge/platform/legacy.py tests/test_legacy.py
git add -p -- docs/development.md TODO.md
git diff --cached --stat
git diff --cached --check
git commit -m "feat(platform): report migration blockers from explicit backup paths"
```

## 规划期验证

2026-12-28 将代码块放入临时源码副本，按上述顺序确认缺模块和缺入口的失败，再用 Python 3.12 运行 4 项归属测试和新增的 1 项命令测试，最终 5/5 通过。使用项目现有的账号、存储和队列初始化器，全部为临时库。原型阶段未在产品目录安装此命令，未接触实际用户备份。本次实现的验证见[回归记录](../../../TODO.md#ownership-check)。服务端迁移仍须单独验证账号重置历史、备份对应关系、报告引用、完整性及与旧入口的权限一致性。
