# 海豚工作流快捷操作与批次检索（#125）Implementation Plan

> **For agentic workers**　使用 `superpowers:executing-plans` 逐项执行，或使用 `superpowers:subagent-driven-development` 分工。每步以 `- [ ]` 跟踪。

**Goal**　从选中的工作流一步打开对应的新建表单或交付记录。按业务日期和状态找到任意页的批次，核对实例后原路返回。

**Architecture**　复用 [#120](../../../TODO.md#dolphin-workspace) 的单个 iframe、批次控制器、绑定指纹与只读接口。工作台控制操作与筛选，海豚保留设计、上线、调度与原生实例。SQLite 在分页前应用组合条件，浏览器只保留本次访问的查询和选择。

**Tech Stack**　Python 3.12、SQLite JSON、原生 JS 和 CSS、Node.js 24、Playwright Chrome、隔离 Compose。无新增依赖。

## Global Constraints

- [#125](../../../TODO.md#dolphin-actions) 已于 2026-12-28 完成，[验收结果](../../../TODO.md#dolphin-actions-check)已登记。按[页面方案](../../platform-architecture.md#dolphin-actions)保留唯一侧栏入口 `#etl`、完整管理员权限、无画布部署、#124 中英文切换、键盘、深色与窄屏。
- 2026-12-28 规划时只读核对 8773 的 `etl-studio.js`、`etl.js`、`etl-studio.css` 和 `dolphin.js`，与当时的本地代码一致。验收使用临时账号、合成订单和隔离 Worker。日常工作台不作为测试库。
- 项目、流程编号、绑定与版本沿用服务端核验。保留来源和窗口校验、未保存提醒、原生接收授权及同日防重。页面切换、查找、返回与网络恢复均不得触发写操作。不保存表单到浏览器存储。
- 仅改工作台操作区和本地记录查询。沿用现有海豚网关、原生按钮权限与 DOM 适配，不代理点击海豚的运行、发布、删除或调度按钮。#86、#117、#119 分别负责跨域任务查询、分权和连接器表单。

---

## 页面草图与验收基线

#120 的工作流页常驻项目说明，批次页只支持工作流筛选，窄屏列表堆在详情上方。#125 保留两页的一级导航，折叠说明，支持组合筛选和窄屏列表往返。实测截图见[工作流](../../screenshots/etl-studio.png)、[画布](../../screenshots/etl-dag.png)、[批次](../../screenshots/etl-received.png)和[窄屏](../../screenshots/etl-narrow.png)。以下草图与代码片段保留原设计，实际操作见[接入指南](../../etl.md#studio)。

```text
工作流  |  数据批次                                         展开工作区
工作流定义   工作流实例   任务实例   定时管理   工作流关系       项目信息 ▾
[每日订单 · v1 ▾]   工作台发起 · 最近 02-03 快照可用      查看批次  [新建批次]
──────────────────── 海豚原生列表或画布 ────────────────────

工作流  |  数据批次                                         展开工作区
批次记录                                        绑定工作流  [新建批次]
[全部工作流 ▾]  [业务日期]  [全部状态 ▾]          清除筛选    刷新记录
02-03  每日订单 v1   快照可用  │  每日订单 · 2026-02-03 · 快照可用
02-02  金额汇总 v2   校验未通过 │  120 行 × 6 列    预览前 5 行
上一页   第 1 页   下一页       │  保存为训练集   创建题集草稿    批次详情 ▾
```

- 工具和项目说明合并为一行，项目编号、输出节点和上线提示放入可展开的「项目信息」。定义页只再占一行绑定操作。无绑定时只给有权限者「绑定工作流」。不在空状态重复显示相同按钮。
- 手动取数从「查看批次 → 新建批次」缩短到「新建批次」。允许原生接收时交换主次，明确标注「可接收海豚运行结果」，不推断已设置定时。没有交付记录时显示「暂无批次」。
- 桌面详情优先显示流程、日期、状态、结果或异常原因，实例链接紧邻编号。列超过 6 个时折叠剩余列，保留全部字段和回执。窄屏列表、详情分开阅读，保留「返回批次列表」。

## 任务 1 · 压缩工作流页头，从选中流程进入批次

**文件**　修改 `static/js/platform/etl-studio.js` 的 `etlStudio`、`paint`、`describe`，`static/js/platform/etl.js` 的 `syncEtl`、`edit`、`openRecords`，`static/css/etl-studio.css`、`static/js/i18n/en.js` 和 `tests/etl_smoke.cjs`。

- [x] **1.1** 在 `studio` 的 `await orders.waitFor()` 后加入断言，记录 `exercise` 现有 `calls` 中的写操作。用文末原生模式先看到旧页面缺少快捷入口。

```js
const projectInfo=page.locator('details.etl-project');
assert.equal(await projectInfo.count(),1);
assert.equal(await projectInfo.evaluate(x=>x.open),false);
const quick=page.locator('#etl-quick-new');
const picker=page.locator('.etl-binding select');
await picker.selectOption('orders');
await quick.click();
assert.equal(await page.inputValue('#etl-flow'),'orders');
assert.equal(await page.locator('#dialog').isVisible(),false);
await page.locator('#etl-back').click();
await page.locator('#etl-workflows').click();
await orders.waitFor();
```

- [x] **1.2** 在 `.etl-tools` 后同一弹性行放 `<details class="etl-project"><summary>项目信息</summary>…</details>`，保留工具按钮的 Tab 顺序和 `data-studio`。展开时让内容换行。将绑定条原按钮定名 `etl-quick-records`，增加 `etl-quick-new`。将 `binding.querySelector('button')` 替换成精确选择器。使用现有 `.btn.primary` 和 `.text-btn`，两个操作始终保持同一位置。

```js
const quickNew=binding.querySelector('#etl-quick-new');
const quickRecords=binding.querySelector('#etl-quick-records');
quickRecords.onclick=()=>records(picker.value);
quickNew.onclick=()=>{
  const f=flows.find(x=>x.id===picker.value);
  if(!f||busy())return;
  showBatches();
  openNew(f.id,f.version);
};
```

- [x] **1.3** 将 `etlStudio(root,studio,openRecords,openNew)` 的第四个参数从 `install` 传入。`describe` 用 `f.native` 选择主按钮，摘要仅用 `f.latest`，无绑定时清空旧摘要和按钮，复用现有 `root.bindWorkflow`，在 `updateControls` 后按 `root.dataset.editable` 决定是否显示无绑定操作。`openNew` 在 `syncEtl` 内检查当前版本，复用 `edit`。表单已经打开时保留已输日期和流程，提示完成或返回原表单。点击「查看批次」仍进入选中绑定的第一页。

```js
function openNew(id,version){
  if(!alive()||busy)return;
  if(!el('create').hidden){el('flow').focus();return;}
  if(workflow(id)?.version!==version){
    message('绑定已变化，请刷新后重新选择工作流');
    return;
  }
  edit(id);
}
```

- [x] **1.4** 在 `static/js/i18n/en.js` 补 `项目信息 → Project details`、`可接收海豚运行结果 → Receives DolphinScheduler runs` 及新增提示。1366×768 和 1440×900 下验证说明默认折叠，示例绑定的操作不换行，画布顶部可见。360、390 下工具可换行，横向滚动只留在原生视口。展开说明、切换两页后验证 iframe 节点未变，原生接收绑定的 `#etl-quick-records` 为主按钮。
- [x] **1.5** 重跑原生模式和语言检查。在新增快捷按钮用例后立即检查 `assert.equal(await page.locator('#etl-create').isVisible(),false)`。保留已有取消确认后 `start/retry/cancel/training/scenario` 调用数为零的断言。按本任务路径核对暂存差异，提交「从工作流快捷进入新建批次与交付记录」。

## 任务 2 · 按业务日期和状态查询整份批次记录

**文件**　修改 `dataforge/web/server.py` 的 `GET /api/etl`、`dataforge/etl/__init__.py` 的 `Integration.status`、`dataforge/etl/ledger.py` 的 `listing`、`tests/test_auth.py` 与 `tests/test_etl.py`。沿用 `workflow`、`version`、`offset` 和每页 20 条，新增可选 `day` 与 `group`。

- [x] **2.1** 新增独立测试 `test_batch_search_before_paging`，沿用 `test_binding_pages` 开头的 `from dataforge.etl import ledger`、`run = self.successful()` 和 `original = ledger.load(run['id'])`，再插入以下用例。先运行文末 Python 检查，旧签名应拒绝 `day`。对 21 条干扰记录按原日期和 ready 状态反查，连同原记录共 22 条，验证两页分别有 20 条和 2 条，按插入倒序且无重复。

```python
failure = dict(original, id='f'*32, batch='attention-day', date='2026-03-01', state='failed')
self.assertTrue(ledger.reserve(failure))
for i in range(21):
    self.assertTrue(ledger.reserve(dict(original, id=f'{100+i:032x}', batch=f'noise-{i}')))
page = self.bridge.status(workflow='orders', version=2, day='2026-03-01', group='attention')
self.assertEqual([r['id'] for r in page['runs']], [failure['id']])
self.assertFalse(page['more'])
self.assertEqual(self.bridge.status(day='2026-03-01', group='ready')['runs'], [])
self.assertEqual(page['workflows'], self.bridge.status()['workflows'])
opts = dict(workflow='orders', version=2, day=original['date'], group='ready')
first, second = self.bridge.status(**opts), self.bridge.status(20, **opts)
self.assertTrue(first['more'])
self.assertFalse(second['more'])
self.assertEqual((len(first['runs']), len(second['runs'])), (20, 2))
self.assertEqual([r['id'] for r in first['runs'] + second['runs']],
                 [f'{i:032x}' for i in range(120, 99, -1)] + [run['id']])
```

- [x] **2.2** 在 `test_etl_binding_query` 的错误查询列表增加 `day=`、`day=2026-02-29`、`day=20260203`、`day=2026-02-03&day=2026-02-04`、`group=`、`group=other`、`group=ready&group=active`。原来的 mock 要求无新参数时继续按原签名调用。合法新参数另测 `status.assert_called_once_with(20,'orders',2,day='2026-02-03',group='ready')`。未登录、非管理员和仅训练入口继续被拒绝。
- [x] **2.3** 在 `ledger.py` 定义唯一分组表和校验函数。沿用存储的业务日期，避免按提交时间或浏览器时区换算。省略参数代表全部，空字符串无效。用 `from datetime import date`，在 `server.py` 复用 `etl.ledger` 校验，再调用 `status`。

```python
GROUPS = {
    'active': ('pending', 'running', 'stopping'),
    'attention': ('unknown', 'paused', 'invalid', 'failed', 'conflict'),
    'ready': ('ready',),
    'closed': ('cancelled', 'discarded'),
}

def check_search(day=None, group=None):
    if day is not None:
        try:
            if date.fromisoformat(day).isoformat() != day:
                raise ValueError
        except (ValueError, TypeError):
            raise ValueError('无效的业务日期') from None
    if group is not None and (not isinstance(group, str) or group not in GROUPS):
        raise ValueError('无效的批次状态')
```

```python
# server.py，重复检查的键扩为 ('offset', 'workflow', 'version', 'day', 'group')
search = {k: params[k][0] for k in ('day', 'group') if k in params}
etl.ledger.check_search(**search)
result = self.server.etl.status(int(offset), workflow, int(version) if version else None, **search)
```

- [x] **2.4** `status(self, offset=0, workflow=None, version=None, *, day=None, group=None)` 按原方式验证并计算完整绑定，将 `day=day, group=group` 透传给 `listing(offset, binding=None, *, workflows=None, day=None, group=None)`。替换原查询拼接段，保留只读事务、`ORDER BY rowid DESC LIMIT 21 OFFSET ?`、历史标记和独立的最近批次摘要。

```python
check_search(day, group)
query = 'SELECT record FROM etl_runs'
terms, params = [], []
for key, value in (('binding', binding), ('date', day)):
    if value is not None:
        terms.append(f"json_extract(record, '$.{key}') = ?")
        params.append(value)
if group is not None:
    states = GROUPS[group]
    terms.append("json_extract(record, '$.state') IN (" + ','.join('?' for _ in states) + ')')
    params.extend(states)
if terms:
    query += ' WHERE ' + ' AND '.join(terms)
```

- [x] **2.5** 重跑 Python 检查，核对 `2024-02-29`、四组状态、旧绑定、同名不同版本、空结果、最新摘要不受日期限制以及旧调用不变。提交「按业务日期和批次状态筛选后分页」。

## 任务 3 · 批次筛选与下一步操作

**文件**　修改 `static/js/platform/etl.js` 中的 `etlBatches`、`syncEtl` 和 `etlDetail`，以及 `static/css/etl.css`、`static/js/i18n/en.js`、`tests/etl_navigation.cjs`。依赖任务 2 的查询接口。

- [x] **3.1** 在浏览器回归中记录每次 GET 的 `params`。在已有的 `release.resolve()` 和乱序检查完成、回到全部记录后加入下列断言。给模拟接口的新增查询分支返回 `{enabled:true,training:true,workflows:flows,more:false,offset,runs:[]}`。先运行 `node tests/browser_smoke.cjs`，应因缺少筛选控件失败。

```js
const search=page.waitForRequest(r=>{
  const u=new URL(r.url());
  return u.pathname==='/api/etl'&&u.searchParams.get('day')==='2026-02-03'&&
    u.searchParams.get('group')==='attention'&&u.searchParams.get('offset')==='0';
});
await el('query-day').fill('2026-02-03');
await el('query-group').selectOption('attention');
assert.equal((await search).method(),'GET');
await el('empty').getByText('没有符合筛选条件的批次').waitFor();
assert.equal(await el('detail').textContent(),'');
await el('clear').click();
await el('preview').waitFor();
assert.equal(await el('query-day').inputValue(),'');
assert.equal(await el('query-group').inputValue(),'');
```

- [x] **3.2** 在 `.etl-filterbar` 的流程框后加入独立控件。保留 `#etl-all` 作为仅解除流程限制的操作，改名「全部工作流」。`#etl-clear` 清除三项条件，默认无条件时隐藏。`#etl-date` 仍只给新建表单使用。日期未完成或非法时用 `reportValidity()` 阻止查询。

```html
<label>业务日期<input id="etl-query-day" type="date"></label>
<label>批次状态<select id="etl-query-group">
  <option value="">全部状态</option><option value="active">执行中</option>
  <option value="attention">需处理</option><option value="ready">快照可用</option>
  <option value="closed">已停止或丢弃</option>
</select></label>
<button class="text-btn" id="etl-clear" hidden>清除筛选</button>
```

- [x] **3.3** 在 `syncEtl` 内增加 `let search={day:'',group:''}`。在 `install` 中注册事件，沿用 `openRecords` 重置列表和页码。每次 `load` 在创建 `URLSearchParams` 后追加当前查询。沿用 `revision` 丢弃旧响应。`setBusy` 同时禁用新控件。每次切换条件先清除旧的 `failedRead`，失败后只重试同一查询。

```js
// install 内
el('query-day').onchange=el('query-group').onchange=()=>{
  if(busy||!el('query-day').reportValidity())return;
  search={day:el('query-day').value,group:el('query-group').value};
  openRecords(el('filter').value);
};
// load 内，发出 GET 前
for(const [key,value] of Object.entries(search))if(value)params.set(key,value);
```

  为 `syncEtl` 增加以下函数。`#etl-clear` 触发 `clearSearch();return openRecords('');`。从工作流明确点击查看批次时传入 `id=>{clearSearch();return openRecords(id);}`，避免旧的日期挡住新流程。单纯切换页签、取消新建或从实例返回均保留原条件。新建或重跑成功后在 `load(0,result.id)` 前清掉日期和状态，让用户看到实际回执。

```js
function clearSearch(){
  search={day:'',group:''};
  el('query-day').value=el('query-group').value='';
  failedRead=null;
}
```

- [x] **3.4** 在 `updateScope` 与 `show` 中判断空结果。先判断 `search.day||search.group`，显示「没有符合筛选条件的批次」和清除提示。没有条件时沿用无绑定、普通未运行、原生等待三种说明。已有历史仍可读。新批次提示只针对当前查询，点击才回到第一页。轮询中状态移出所选组时保留已打开详情并提示「该批次状态已变化，刷新列表可更新结果」，显式刷新按条件重查，避免 `read(selected)` 把已移出范围的详情塞回空结果。

```js
// updateScope 内，仅按流程筛选时保留 #120 的返回入口，避免出现两个相同的重置按钮
el('clear').hidden=!(search.day||search.group);
el('all').hidden=!scope;
// reload 的显式刷新分支，保留失败重试逻辑
if(id==='etl-reload'){
  if(failedRead)return load(failedRead.offset,failedRead.selected);
  return load(config?.offset||0,current?.id);
}
// load 内，在替换 config 之前处理最后一页已清空的情况
if(data.enabled&&offset>0&&!data.runs.length&&!linked)return load(0);
if(data.enabled&&selected&&!run&&(linked||(!search.day&&!search.group)))run=await read(selected);
```

  为 `load(offset=0,selected='',background=false,linked=false)` 增加最后一参。原先的跨页 `read` 条件改为 `data.enabled&&selected&&!run&&(linked||(!search.day&&!search.group))`。冲突按钮传 `load(config.offset,run.conflict,false,true)`，显示「关联批次，不在当前结果中」。刷新取不到当前页且偏移大于零时仅回退到第 1 页一次。保留 `readCurrent` 读取同一记录时的输入与焦点保护。

- [x] **3.5** 将 `etlDetail` 中全部字段改为前六列和可展开的其余列。把 `show` 中原有的 `panel.querySelector('details')` 精确限定为 `details.etl-receipt`，另存字段展开状态，防止刷新时展开错项。保留预览、训练、建题的独立确认，异常沿用现有 `retry`、`active`、`native` 判断。确认窗口仍列出名称、版本和业务日期。

```js
const chips=names=>names.map(c=>`<code>${esc(c)}</code>`).join('');
const fields=ready?`<div class="etl-columns">${chips(r.columns.slice(0,6))}</div>`+
  (cols>6?`<details class="etl-more-columns"><summary>其余字段</summary>
    <div class="etl-columns">${chips(r.columns.slice(6))}</div></details>`:''):'';
```

- [x] **3.6** 将 `fields` 放在原 `.etl-columns` 位置。英文词条包括 `Business date`、`Batch status`、`Needs attention`、`Clear filters`、`Other columns` 以及空态和提示全文。复跑浏览器和语言检查，验证 7 列的 `amount` 可展开查看，切换表单日期不改变查询，筛选失败重试带原条件，筛选和清除只发 GET。提交「按业务日期和状态找批次并保留查阅上下文」。

## 任务 4 · 窄屏查阅与整体验收

**文件**　修改 `static/js/platform/etl.js`、`static/css/etl.css`、`static/js/i18n/en.js`、`tests/etl_navigation.cjs`、`tests/etl_smoke.cjs`，更新 `docs/etl.md`、`docs/screenshots/etl-studio.png`、`docs/screenshots/etl-received.png`、`docs/screenshots/etl-narrow.png` 及根目录待办。

- [x] **4.1** 在 `tests/etl_navigation.cjs` 初次 `await el('detail').waitFor()` 后执行下列测试。旧版没有返回按钮，应先失败。另在 390 像素深色英文下选第 2 页末条，核对返回后列表滚动、条目和筛选值未变。

```js
await page.setViewportSize({width:360,height:810});
const first=el('list').locator('[data-run]').first();
await first.click();
assert.equal(await el('list').isVisible(),false);
await el('to-list').click();
assert.ok(await first.evaluate(n=>document.activeElement===n));
assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
await page.setViewportSize({width:1366,height:768});
await el('detail').waitFor();
```

- [x] **4.2** 在 `#etl-history` 的详情之前插入 `<button type="button" id="etl-to-list" class="text-btn">返回批次列表</button>`，英文 `Back to batches`。复用已有 `760px` 断点。首次查找显示列表，明确选择记录、运行成功打开回执时进入详情。`show` 轮询不切换视图，`resetSelection` 回到列表。桌面始终两栏。桌面已明确选中记录后再缩窄时保留所读详情。桌面默认出现的首条记录未被点击时，缩窄先显示列表。

```css
#etl-to-list{display:none}
@media (max-width:760px){
  #etl-history[data-pane="detail"] .etl-index{display:none}
  #etl-history[data-pane="detail"] #etl-to-list{display:inline-flex}
  #etl-history:not([data-pane="detail"]) #etl-detail{display:none}
  #etl .etl-filterbar label{flex:1 1 145px;min-width:0}
  #etl .etl-filterbar label select{width:100%}
}
```

```js
// syncEtl 中；列表点击时先记录 scrollTop，show 完成后调用 showPane(true)
let listTop=0;
function showPane(detail){
  el('history').dataset.pane=detail?'detail':'list';
  if(!matchMedia('(max-width:760px)').matches)return;
  if(detail){el('detail').focus();return;}
  el('list').scrollTop=listTop;
  (el('list').querySelector('[aria-pressed=true]')||el('filter')).focus();
}
```

- [x] **4.3** 在列表点击分支写 `listTop=el('list').scrollTop`，返回分支调用 `showPane(false)`，不重新请求。重置时设 `listTop=0` 和 `el('history').dataset.pane='list'`。实例往返沿用 `showBatches`，恢复详情按钮。真实测试在 360 像素截取详情图前执行 `if(await find('#etl-list').isVisible())await click('#etl-list [aria-pressed=true]');`。自动选中首条时保留其高亮，不主动打开窄屏详情。验证 20 条长名称、切换语言、展开与 Esc、键盘返回、暗色对比度和页面无横向溢出。
- [x] **4.4** 依次执行下列检查，记录失败、跳过和复测范围。先跑纯批次再跑原生，避免并行项目触发海豚内存保护。确认 120 行 6 列与 120 行 7 列、两份节点回执、重启、两次定时、同日防重、远端停止及未保存离开提醒。浏览器测试检查原生与纯批次两种模式的中英文筛选名称。
- [x] **4.5** 用临时项目截图替换上述三图，更新接入指南、[架构页](../../platform-architecture.md#dolphin-actions)和[待办](../../../TODO.md#dolphin-actions)。验收全通过再勾选 #125，并按当时任务重算 D 组、P1、总数和下一步。单独提交「保留窄屏批次查阅位置并记录两种部署验收」。

## 复核补充

在 [Chrome 回归](../../../tests/etl_navigation.cjs)中补测无效日期、后台刷新恰好在填写表单时返回、确认提交后响应丢失。无效日期不改变已生效的工作流与状态。刷新后保留仍有效的表单选择，绑定已变化时要求重新选择。新建与重跑的响应丢失时，去掉旧状态限制，从第 1 页只读查找本次提交对应的工作流、版本和业务日期。

## 验收命令

在仓库根目录按[开发指南](../../development.md)安装测试依赖。每个提交前只暂存本任务差异，执行 `git diff --cached --stat` 和 `git diff --cached --check`。

```powershell
$env:PYTHON = (Resolve-Path '.\.venv\Scripts\python.exe').Path
$env:PYTHONUTF8 = '1'
$env:NODE_PATH = Join-Path $env:TEMP 'dataforge-ui-test\node_modules'
$env:DATAFORGE_CHROME_CHANNEL = 'chrome'
& $env:PYTHON -m unittest tests.test_etl tests.test_dolphin_ui tests.test_auth tests.test_frontend tests.test_layout -v
node tests/browser_smoke.cjs
node tests/language_smoke.cjs
node tests/agents_smoke.cjs
node tests/etl_smoke.cjs --upgrade
docker compose config --quiet
git diff --check
```

只验证任务 1 的原生模式时，在独立 PowerShell 测试窗口设置 `$env:DATAFORGE_TEST_DOLPHIN='1'` 后运行 `node tests/etl_smoke.cjs`。完成后关闭该测试窗口。部署 8773 属于单独的发布操作。
