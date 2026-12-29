# 海豚工作流与数据批次（#120）Implementation Plan

> **For agentic workers**　按 `superpowers:executing-plans` 逐项实施，也可用 `superpowers:subagent-driven-development` 分工。用 `- [ ]` 跟踪步骤。

**Goal**　首次使用能从设计走到可用快照，回访能直接找到原批次，排错后能回到同一条记录。

**Architecture**　沿用 [#123 侧栏](../../platform-architecture.md#sidebar)的 `#etl` 和[海豚网关](../../../dataforge/web/dolphin_ui.py)。原生画布负责定义、上线、调度和实例。DataForge 负责绑定、按版本查询批次、核对结果和使用快照。页面布局与五条路径见[页面分工](../../platform-architecture.md#dolphin-workspace)。

**Tech Stack**　原生 JavaScript、CSS、Python 3.12、SQLite、Node.js 24、Playwright、Docker Compose、DolphinScheduler 3.4.3 与 SeaTunnel 3.1.0。

## Global Constraints

- [#120](../../../TODO.md#dolphin-workspace) 为 P1。#112–#116 和 #123 已完成。页面可先实施，#13 负责基础自动回归。升级检查纳入开发流程后才能关闭 #120。#117 管项目授权，#119 管连接器表单，#122 管目标环境验收。
- 开始前运行 `git status --short --branch`。核对当前工作区包含 #112–#116 的 [绑定](../../../dataforge/etl/bindings.py)、[原生接收](../../../dataforge/etl/native.py)、[画布配置](../../../compose.dolphin.yaml)及网关。仅从 #123 提交检出会缺这些文件。保留已有改动，遵循[协作指南](../../../AGENTS.md)。
- 只对完整工作台管理员开放。沿用独立来源、项目限制、现有接口白名单及消息的来源窗口与来源地址双校验。只在临时项目运行合成订单，不向 8773 演示项目提交测试或改动定时计划。
- 切页、预选、刷新、重连、浏览器后退均不提交操作。保留已有确认、防重、快照指纹和停用历史。页面状态只在本次访问保存，退出账号即清除。禁存初始化码、令牌、节点脚本和样例数据。
- 每步先加失败用例，记录失败原因，完成后重跑。每个任务只提交本步差异，提交前检查 `git diff --cached --stat` 和 `git diff --cached --check`。同步 [TODO](../../../TODO.md#dolphin-workspace) 的实测结果。验收不全时保持未勾选。

---

## 交付记录

2026-12-28 已完成。[实测结果](../../../TODO.md#dolphin-workspace-check) · [工作流与批次使用指南](../../etl.md#studio)。导航与实例核对独立在 [etl-studio.js](../../../static/js/platform/etl-studio.js)，绑定查询使用 SQLite 表达式索引。升级时运行 `node tests/etl_smoke.cjs --upgrade`，依次验证纯批次、原生画布和定时接收。下文保留实施前的问题与测试设计。

## 现状与设计依据

[规划期验证](../../../TODO.md#dolphin-workspace-check)复现了两个问题。六个并列标签把「数据批次」放在最后，窄屏需要横滑才能看到。从海豚发来 `dolphin-batch` 时，当前代码只改 `#etl-flow` 和日期焦点，`show()` 仍可能展示另一个工作流的快照。

| 场景 | 打开时的主操作 | 必须保留的上下文 |
| --- | --- | --- |
| 新流程未上线 | 保存后上线，必要时再绑定输出 | 项目、定义、画布编辑状态 |
| 已上线未绑定 | 有编辑权限时可绑定输出，普通海豚流程仍可独立使用 | 唯一末端、版本、字段规则、原生接收默认不勾选 |
| 已绑定，手动取数 | 查看批次 → 新建批次 → 核对日期后运行 | 选择绑定只读，业务日期使用本地日期 |
| 只想看定时结果 | 查记录、核对实例和接收状态 | 不提示重复运行，区分定时已上线和允许原生接收 |
| 复用或排错 | 快照可用时选择用途，其余按状态给出下一步 | 工作流版本、业务日期、批次编号、实例、尝试次数和最近核对时间 |

## 任务 1 · 把两条常用路径放在首屏

**文件**　修改 [etlStudio、etlPage](../../../static/js/platform/etl.js)、[工作区样式](../../../static/css/etl.css) 和 [studio、delivery](../../../tests/etl_smoke.cjs)。保留原五个海豚路径、`data-studio=batch`、`#etl-expand` 和 iframe 标题。

- [x] **1.1** 在 `studio(page,config,shot)` 首次等待 `.dab-batch` 后加入以下检查。运行文末原生回归，旧版应在顶层按钮数量或文案处失败。

```js
const primary=page.locator('.etl-switch nav button');
assert.deepEqual(await primary.allTextContents(),['工作流','数据批次']);
const iframe=await page.locator('#etl iframe').elementHandle();
for(const width of [360,390,1440]){
  await page.setViewportSize({width,height:810});
  assert.ok(await primary.first().evaluate(b=>b.parentElement.scrollWidth<=b.parentElement.clientWidth+1));
  await tab('batch');
  await page.locator('#etl-batches').waitFor();
  await page.locator('#etl-workflows').click();
  assert.ok(await iframe.evaluate(node=>node===document.querySelector('#etl iframe')));
}
await page.setViewportSize({width:1440,height:960});
```

- [x] **1.2** 将原 `tabs` 拆成工作流工具栏和两个主入口。工作流工具栏放在 `.etl-console` 内，随面板一起隐藏。保留 `select(key)` 中的原生路径选择和详情判断。主入口返回时只显示原面板，不给 iframe 重新赋值。

```js
const tabs=[
  ['workflow-definition','工作流定义'],['workflow/instances','工作流实例'],
  ['task/instances','任务实例'],['workflow/timings','定时管理'],
  ['workflow/relation','工作流关系']
];
bar.innerHTML='<nav aria-label="海豚工作区">'+
  '<button type="button" id="etl-workflows">工作流</button>'+
  '<button type="button" data-studio="batch">数据批次</button></nav>'+
  '<button type="button" class="text-btn" id="etl-expand">展开工作区</button>';
const tools=document.createElement('nav');
tools.className='etl-tools';
tools.setAttribute('aria-label','工作流工具');
tools.innerHTML=tabs.map(([path,label])=>
  '<button type="button" data-studio="'+path+'">'+label+'</button>').join('');
panel.prepend(tools);
function paintSelection(key){
  const batch=key==='batch';
  bar.querySelector('#etl-workflows').setAttribute('aria-pressed',String(!batch));
  bar.querySelector('[data-studio=batch]').setAttribute('aria-pressed',String(batch));
  for(const button of tools.querySelectorAll('button'))
    button.setAttribute('aria-pressed',String(button.dataset.studio===selected));
}
tools.onclick=e=>{
  const button=e.target.closest('[data-studio]');
  if(button)select(button.dataset.studio);
};
bar.querySelector('#etl-workflows').onclick=()=>{if(panel.hidden)select(selected);};
```

将上述创建代码分别放在 `bar`、`panel` 内容初始化处。在 `select` 更新 `selected` 后调用 `paintSelection(key)`，在 `dolphin-view` 收到合法路径且面板可见时同样调用，替换原两处仅更新 `bar` 的循环。保持批次页上收到的迟到消息不会切页。已有 `delivery` 从批次回定义时先点击 `#etl-workflows`，再点二级工具。未启用画布时跳过整套切换栏。

- [x] **1.3** 工具栏窄屏换行，画布横向滚动只在 `.etl-viewport` 中发生。保留可见焦点、展开按钮与 Esc。将页头泛用的「表格处理」入口移至未配置 ETL 的文件提示，已保存的快照从详情按数据集编号进入。

```css
.etl-tools{display:flex;flex-wrap:wrap;gap:4px 12px;padding:8px 14px}
.etl-tools button{min-height:40px;color:var(--secondary);background:transparent;border:0}
.etl-tools button[aria-pressed=true]{color:var(--accent);font-weight:650}
.etl-switch nav button{min-height:42px}
```

- [x] **1.4** 运行两种页面回归。核对桌面、360 和 390 像素深色视口，切换后画布仍在同一节点，Tab 可到达两级按钮，抽屉与展开退出不冲突。提交「分开海豚工作流工具和数据批次入口」。

## 任务 2 · 按绑定查询批次，再分页

**接口**　修改 [server.py 的 GET /api/etl](../../../dataforge/web/server.py)、[Integration.status](../../../dataforge/etl/__init__.py)、[ledger.listing](../../../dataforge/etl/ledger.py)、[ETL 用例](../../../tests/test_etl.py)。增加可选 `workflow` 和 `version` 参数。省略两者保持原工作区历史，包括已停用绑定。

- [x] **2.1** 在 `ETL` 测试类中加入下例。运行 `python -m unittest tests.test_etl.ETL.test_binding_pages -v`，先确认旧版拒绝新参数。

```python
def test_binding_pages(self):
    from dataforge.etl import ledger
    run = self.successful()
    original = ledger.load(run['id'])
    for i in range(21):
        other = dict(original, id=f'{i:032x}', batch=f'other-{i}', binding='previous')
        self.assertTrue(ledger.reserve(other))
    self.assertNotIn(run['id'], [r['id'] for r in self.bridge.status()['runs']])
    page = self.bridge.status(0, workflow='orders', version=2)
    self.assertEqual([r['id'] for r in page['runs']], [run['id']])
    self.assertFalse(page['more'])
    self.assertNotIn('binding', page['runs'][0])
    self.safe(page)
    with self.assertRaises(ValueError):
        self.bridge.status(0, workflow='orders', version=1)
```

- [x] **2.2** 在现有完整权限检查之后解析参数。拒绝重复、空值、缺项、非正整数和过期版本。沿用现有 offset 范围和 `result['studio']` 注入。下面替换原 offset 解析至 status 调用。

```python
params = parse_qs(urlparse(self.path).query, keep_blank_values=True)
if any(len(params.get(k, [])) > 1 for k in ('offset', 'workflow', 'version')):
    raise ValueError('重复的批次查询参数')
offset = params.get('offset', ['0'])[0]
workflow = params.get('workflow', [None])[0]
version = params.get('version', [None])[0]
if not re.fullmatch('[0-9]{1,9}', offset):
    raise ValueError('无效的批次页码')
if workflow is not None or version is not None:
    if not workflow or not re.fullmatch('[1-9][0-9]{0,18}', version or ''):
        raise ValueError('请同时指定工作流与版本')
result = self.server.etl.status(int(offset), workflow, int(version) if version else None)
```

- [x] **2.3** 将 `status` 签名改为 `status(self, offset=0, workflow=None, version=None)`。在已启用分支中使用与 `_start`、`native` 相同的绑定摘要，调用 `ledger.listing(offset, binding)`。摘要只在服务端传递。避免固定模板换配置或同名重新绑定时读错记录。

```python
binding = None
if workflow is not None or version is not None:
    binding = s.digest([self.origin, self._flow(workflow, version)])
```

将 `listing(offset, binding=None)` 内原查询替换为下段。继续读取 21 条、返回前 20 条与 `more`、`offset`，保持 `public` 字段过滤。

```python
records = db.execute(
    """SELECT record FROM etl_runs
       WHERE (? IS NULL OR json_extract(record, '$.binding') = ?)
       ORDER BY rowid DESC LIMIT 21 OFFSET ?""",
    (binding, binding, offset),
).fetchall()
```

- [x] **2.4** 重跑 ETL、登录和网关用例。补测无过滤时第 2 页仍有旧记录、无匹配时列表为空、权限不足无法读指定绑定。提交「按当前工作流绑定筛选批次记录」。

## 任务 3 · 从工作流进入正确的记录，把新建操作独立出来

**文件**　[etl.js](../../../static/js/platform/etl.js) 的 `etlStudio`、`syncEtl`、`etlBinding`、`etlDetail`，[dolphin.js](../../../static/dolphin.js) 的 `decorate`，[适配样式](../../../static/dolphin.css)、[批次样式](../../../static/css/etl.css) 和 [etl_smoke.cjs](../../../tests/etl_smoke.cjs)。

- [x] **3.1** 在 `delivery` 内 `await bindOrders(page,true)` 后、填写日期前增加下列用例。这时普通订单已有两条记录，金额流程尚无记录。旧版应在金额流程的空状态处失败。保留原有显式提交和重启测试。

```js
const amountFlow=await page.inputValue('#etl-flow');
const before=(await status()).length;
await click('#etl-workflows');
const amountRow=page.frameLocator('#etl iframe').locator('tr').filter({hasText:'orders_with_amount'}).first();
await amountRow.locator('.dab-batch').click();
await page.locator('#etl-empty').waitFor();
assert.equal(await page.locator('#etl-list [data-run]').count(),0);
assert.equal(await page.locator('#etl-detail').textContent(),'');
assert.equal((await status()).length,before);
await click('#etl-new');
assert.equal(await page.inputValue('#etl-flow'),amountFlow);
```

- [x] **3.2** 将 `#etl-history`、`#etl-empty` 放在「批次记录」区域，共用「全部记录」「刷新记录」「新建批次」。现有 `.etl-start` 改成独立的「新建批次」区，保留原控件 ID，增加「返回记录」。`#etl-new` 和返回按钮只切换显示与焦点。刷新记录不清除筛选，全部记录清除筛选。停用放入「管理绑定」，只显示在可编辑绑定下，保持二次确认。无绑定且不可编辑时说明需联系部署人员。

| 进入方式 | 默认显示 | 操作 |
| --- | --- | --- |
| 顶层数据批次 | 上次浏览的记录范围，首次为全部 | 上方显示当前范围。可以切回全部、查看历史或新建 |
| 定义行「查看批次」 | 当前绑定的记录，最新一条展开 | 无记录显示流程名与「新建批次」，隐藏旧详情。允许原生接收时说明在哪里查看自动到达的结果 |
| 绑定成功 | 新建批次，已选新绑定 | 展示最终节点、版本和接收方式。保留返回记录入口，不能自动运行 |
| 新建或重跑成功 | 返回记录并定位接口返回的批次编号 | 若重复日期返回较早记录，复用 `read` 或接口返回值显示原批次。不要把旧记录冒充最新记录插入列表 |
| 已停用或换版 | 提示当前绑定变化，提供全部记录入口 | 只保留历史阅读，禁止把旧日期和确认迁移到新版本 |

- [x] **3.3** 在 `syncEtl` 内维护只读的记录范围，与 `flow()` 的待运行选项分开。将 `etlStudio(root,studio,openRecords)` 的第三个参数传为下方函数。收到已校验的 `dolphin-batch` 后先切到批次区域，再调用 `openRecords(msg.id)`，移除直接聚焦日期的代码。由 `load` 使用请求序号丢弃旧响应。等待时清空不同范围的旧详情，失败显示「重新读取」并保留目标范围。

```js
let scope=null, listRequest=0;
function recordsUrl(offset){
  const params=new URLSearchParams({offset:String(offset)});
  if(scope){
    params.set('workflow',scope.id);
    params.set('version',String(scope.version));
  }
  return '/api/etl?'+params;
}
function openRecords(id){
  const f=config.workflows.find(item=>item.id===id);
  if(id&&!f){message('绑定已变化，请刷新后重新选择');return;}
  scope=f?{id:f.id,version:f.version}:null;
  if(f){el('flow').value=f.id;describe();}
  el('history').hidden=true;
  el('start').closest('.etl-start').hidden=true;
  el('list').replaceChildren();
  el('detail').replaceChildren();
  el('empty').hidden=true;
  current=null;
  clearTimeout(timer);
  return load(0);
}
```

在 `load` 入口取 `const seq=++listRequest`，请求 `api(recordsUrl(offset))`。在正常和异常回调中检查 `alive() && seq===listRequest`。切换范围时也让旧的 `read` 响应失效，写操作处理期间禁用范围切换。停用、绑定替换后先清除失效范围再读配置。分页、轮询、刷新都复用 `recordsUrl`。刷新只跟随用户明确选中的编号。收到新记录时提供「查看新批次」，若所选项已移出本页，详情标明「当前所选不在本页」，通过 `read` 更新原编号。切换账号时销毁计时器与消息监听。

- [x] **3.4** 让父页的绑定选项、日期、检测结果在更换绑定时重新核对。重建配置时只替换批次内容，保留同一项目的 iframe。绑定变更后更新定义行状态，不能依赖首次注入的 `script.dataset.bindings` 永久有效。使用当前项目中定义的字符串编号关联，绑定 ID 和版本选取记录。仅在行与编号唯一匹配时显示快捷入口。重名、换版或无法识别的行退回手工选择。未绑定流程通过已有 `catalog` 和 `definition` 校验上线版本后打开 `etlBinding`，固定模板与只读账号不提供修改入口。

将绑定摘要放在工作流页的选中流程旁，显示名称、版本、输出节点、接收方式、最近批次的业务日期与状态。选择时按任务 2 查询第一页，避免每个表格行都发请求。只有用户点击「查看批次」才切页。原生流程仍由海豚控制手动运行与定时。绑定弹窗明确写出「确认绑定不会运行流程或开启定时」。

- [x] **3.5** 调整 `etlDetail`。首行并列流程名、业务日期、版本、触发方式与状态，实例号和最近核对时间紧随其后。哈希、节点回执、尝试次数保留在详情折叠区。按下表复用已有操作和服务端限制。

| 状态 | 首选动作 | 保护条件 |
| --- | --- | --- |
| pending、running、paused、stopping | 查看实例、同步进度 | 仅工作台发起且运行中或暂停时允许申请停止。停止中等待远端结果 |
| unknown、suspended 标记 | 核对原实例、恢复同步 | 无实例号才提供手工指定。不得另起运行 |
| invalid、conflict | 重新校验、查看已有批次 | 前者只重新校验，后者按冲突编号只读打开原记录 |
| failed、cancelled、discarded | 查看实例及节点，按原规则确认重跑 | 原生实例回海豚处理。停用或换版的绑定不自动替换 |
| ready | 预览前 5 行，按需保存训练集或创建题集草稿 | 训练服务未启用时仍支持题集。保留行列与大小限制、指纹、默认关闭样例共享。已有结果改为进入表格处理、打开题集草稿 |

- [x] **3.6** 同步 `exercise` 和 `delivery`。打开待运行表单前先点击可见的 `#etl-new`，停用前展开「管理绑定」。原来的 `#etl-flow` 首屏等待改成等待 `#etl-batches`。在 `#etl-check` 核对完成后返回记录再查看进度。增加以下断言并重跑两种部署。提交「从海豚定位同一流程的批次并分开新建与回看」。

```js
// exercise 中，第一次打开确认框并取消后
assert.equal(calls.filter(x=>['start','retry','cancel','training','scenario'].includes(x)).length,0);
// delivery 中，读到 multi 后，等待金额批次详情
await page.locator('#etl-detail[data-state=ready]').waitFor();
assert.match(await page.locator('#etl-detail h2').innerText(),/orders_with_amount/);
assert.equal(await page.locator('#etl-list [aria-pressed=true]').getAttribute('data-run'),multi.id);
```

## 任务 4 · 实例往返、离开提醒和升级验证

**文件**　修改 [画布适配](../../../static/dolphin.js)、[etlStudio](../../../static/js/platform/etl.js)、[routeChanged](../../../static/js/workspace.js)、[beforeunload](../../../static/js/main.js)、[浏览器回归](../../../tests/etl_smoke.cjs)、[使用指南](../../etl.md)和[开发指南](../../development.md)。用 [网关测试](../../../tests/test_dolphin_ui.py)核对现有权限边界。

- [x] **4.1** 在 `studio` 已连线、尚未保存时加入下列用例，先验证旧版切换会丢失编辑现场。使用一次性对话框监听，分别测取消离开和确认离开。

```js
await tab('batch');
await page.locator('#etl-workflows').click();
assert.equal(await graph.locator('.x6-node').count(),2);
page.once('dialog',dialog=>dialog.dismiss());
await tab('workflow/instances');
await graph.locator('.x6-edge').first().waitFor({state:'attached'});
assert.equal(await graph.locator('.x6-node').count(),2);
```

- [x] **4.2** 在 `static/dolphin.js` 内跟踪编辑器中用户输入、拖入节点、连线、移动和删除。利用已有 `send` 发送 `{type:'dolphin-dirty',dirty:true}`，只在确认保存成功或明确放弃后清除。仅展示、缩放和切回画布不能标脏。切往批次只隐藏画布，不需要离开确认。绑定更新需要刷新画布时暂缓并提示。原生保存失败和取消保存均保留提醒。

在 `receive` 完成来源与窗口校验后增加以下分支。在修改 iframe 地址或离开 `#etl` 的路由前调用同一个检查函数。路由取消时在 `routeChanged` 关闭弹窗前用 `history.replaceState` 恢复原散列并返回。复用 `main.js` 的卸载提醒，账号锁定和撤权仍立即清理。

```js
if(msg?.type==='dolphin-dirty'&&typeof msg.dirty==='boolean'){
  root.dataset.dirty=String(msg.dirty);
  return;
}
```

```js
function canLeaveEtl(){
  const root=document.querySelector('#etl[data-dirty=true]');
  return !root||locking||window.confirm('工作流有未保存的更改，确定离开并放弃更改吗？');
}
```

- [x] **4.3** 在批次详情提供「查看工作流实例」和「返回所选批次」。先核对当前项目、流程编号与版本、实例编号，再从工作流实例定位任务实例。使用现有受限网关读取实例与任务，匹配成功才定位失败节点。缺少编号、权限不足、原生版本不支持定位时，显示已知实例号和可手工查询的列表入口。只接收白名单页面和已核实的编号，消息不能携带可导航的任意 URL。返回时保留页码、列表滚动、折叠状态和触发按钮焦点。

- [x] **4.4** 打开画布后等已有 `dolphin-view` 消息确认就绪。15 秒无响应时显示「重新加载工作流」「查看数据批次」，收到合法消息或离开时清理超时。登录失效走已有登录流程，接口不兼容保留批次入口。重新加载前检查未保存改动，只重开页面和读记录。在临时项目中用以下方式单独验证超时，恢复后确认写请求数不变。

```js
// exercise 内，仅在 cfg.studio 存在时用下段替换首次点击 ETL 的操作
const blocked='**/dolphinscheduler/ui/projects/*/workflow-definition';
await page.route(blocked,r=>r.abort());
try{
  await click('[data-nav=etl]');
  await find('#etl-reload-frame').waitFor({timeout:20000});
  await click('[data-studio=batch]');
  await find('#etl-batches').waitFor();
  assert.equal(calls.filter(x=>['start','retry','cancel','bind','unbind'].includes(x)).length,0);
}finally{
  await page.unroute(blocked);
}
await click('#etl-workflows');
await click('#etl-reload-frame');
await page.frameLocator('#etl iframe').locator('.dab-batch').waitFor();
```

- [x] **4.5** 按下方命令完整验收。更新接入指南的「在工作台使用海豚画布」「绑定双节点输出与接收定时结果」「试跑订单批次」「断线、停止和重跑」四节与临时工作区截图。开发指南列明升级时需要执行的原生检查。#13 的基础回归覆盖离线检查，原生检查在支持 Linux 容器的隔离环境单独执行。同步 #120 结果、分组与总数。提交「保护画布编辑并验证海豚实例与批次往返」。

## 验收命令与通过条件

在仓库根目录按[开发指南](../../development.md)准备浏览器依赖。每条命令失败先排查，本轮失败不得用上一次通过记录替代。

```powershell
$env:PYTHON = (Resolve-Path '.\.venv\Scripts\python.exe').Path
$env:PYTHONUTF8 = '1'
$env:NODE_PATH = Join-Path $env:TEMP 'dataforge-ui-test\node_modules'
$env:DATAFORGE_CHROME_CHANNEL = 'chrome'
& $env:PYTHON -m unittest tests.test_etl tests.test_dolphin_ui tests.test_auth tests.test_frontend tests.test_layout -v
node tests/browser_smoke.cjs
node tests/agents_smoke.cjs
$env:DATAFORGE_TEST_DOLPHIN = '0'
$env:DATAFORGE_TEST_SCHEDULE = '0'
node tests/etl_smoke.cjs
$env:DATAFORGE_TEST_DOLPHIN = '1'
$env:DATAFORGE_TEST_SCHEDULE = '1'
node tests/etl_smoke.cjs
Remove-Item Env:DATAFORGE_TEST_DOLPHIN, Env:DATAFORGE_TEST_SCHEDULE
git diff --check
```

| 验收对象 | 通过条件 |
| --- | --- |
| 空工作区、关闭画布、仅训练入口 | 未配置 ETL 时可继续导入文件。只有批次服务时没有空白画布。受限入口看不到菜单，直连 API 被拒绝 |
| 固定模板与双节点流程 | `daily_orders` 120 行 6 列，`orders_with_amount` 120 行 7 列、两份节点回执、30 位买家、东区金额合计 1,000。任一流程不能展示另一流程的快照 |
| 跨页与竞态 | 混排超过 20 条历史，切换范围后旧请求晚到、绑定换版、停用、同名记录与空结果均不会选错。收到新批次时原选择、输入和焦点保持 |
| 工作流与数据批次往返 | 拖拽、保存、上线、定时、实例、失败节点、返回批次均能操作。拒绝错误来源的消息。保留键盘、展开、深色以及窄屏画布内部滚动 |
| 断线及副作用 | 关闭确认框、重连、Web 重启、界面重载均不重提。核对远端停止、定时两次触发、同日防重和计划下线。预览不保存，保存不自动训练，创建草稿不发布或调用模型 |
