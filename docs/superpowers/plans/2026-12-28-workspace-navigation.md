# 工作台左侧菜单顺序与命名（#123）Implementation Plan

> **For agentic workers**　按 `superpowers:executing-plans` 逐项实施。选择分工时可用 `superpowers:subagent-driven-development`。用 `- [ ]` 跟踪步骤。

**Goal**　第一次评测能依次找到连接、题集和实验，训练时能区分数据、配置、任务和产物，回访时可直接打开已有报告。

**Architecture**　沿用 [`canVisit` 与 `workspaceLink`](../../../static/js/platform/shell.js)，按部署确定分组顺序，再按当前账号筛选。原散列地址和 `data-nav` 作为稳定标识，菜单、页标题与跳转文案共用 [`names`](../../../static/js/shared.js)。

**Tech Stack**　原生 JavaScript、现有 CSS、Windows Python 3.12、Node.js 24、Playwright 与 Chrome。

## Global Constraints

- [#123](../../../TODO.md#sidebar) 属于 P1，依赖已完成的 #17、#19，能与 #64 并行。下文是[侧栏方案](../../platform-architecture.md#sidebar)的实施步骤。已于 2026-12-28 完成实现和[交付验收](../../../TODO.md#sidebar-check)。
- 先按[协作指南](../../../AGENTS.md)核对工作树，保留已有改动。有正式实验时在独立工作树实施。用临时账号、合成数据和本机模拟模型，禁止记录初始化码、密钥或真实数据。
- 保留 `#rail`、`#workspace-nav`、[历史搜索与页脚](../../../static/index.html)、[路由与详情高亮](../../../static/js/workspace.js)和[键盘交互](../../../static/js/main.js)。不增加页面、服务端权限、持久化偏好或业务请求。#120 负责海豚内部导航，#73 负责报告来源追溯。

---

## 入口对照

下表按启用训练的完整工作台排序。未启用训练时，仅将「大模型评测」整组移至「报告中心」之后。表内顺序表示入口位置，用户可直接选用样例、上传本地文件或打开已有结果。

| 分组 | 原地址 | 原菜单 | 现菜单 |
| --- | --- | --- | --- |
| 顶部 | `#home` | 工作台首页 | 工作台首页 |
| 顶部 | `#reports` | 评测报告 | 报告中心 |
| 数据准备 | `#etl` | 数据接入与 ETL | ETL 工作流与批次 |
| 数据准备 | `#training-data` | 数据集管理 | 训练数据集 |
| 数据准备 | `#workbench` | 数据处理工作台 | 表格处理 |
| 小模型训练 | `#algorithms` | 算法中心 | 算法库 |
| 小模型训练 | `#designer` | 模型编辑工作台 | 网络结构设计 |
| 小模型训练 | `#training` | 模型训练 | 手动训练 |
| 小模型训练 | `#automl` | AutoML 自动选模 | 自动选模 |
| 小模型训练 | `#jobs` | 训练任务 | 训练任务 |
| 小模型训练 | `#registry` | 模型管理 | 已训练模型 |
| 大模型评测 | `#models` | 模型连接 | 模型连接 |
| 大模型评测 | `#datasets` | 评测题集 | 评测题集 |
| 大模型评测 | `#experiments` | 实验记录 | 实验记录 |
| 大模型评测 | `#assistant` | 评测助手 | 评测助手 |
| 大模型评测 | `#protocol` | 评测说明 | 评测说明 |
| 算力与运维 | `#compute` | GPU 监控 | 算力监控 |
| 算力与运维 | `#scheduler` | 资源调度 | 队列与配额 |
| 算力与运维 | `#operations` | 服务器运维 | 服务器运维 |
| 系统管理 | `#users` | 用户管理 | 用户管理 |
| 系统管理 | `#settings` | 系统设置 | 系统设置 |

- **训练**　批次可保存成训练集再处理，CSV、XLSX 可直接进入表格处理。手动训练和自动选模是两条路径。网络结构设计只在需要自定义网络时使用。独立测试仍从「已训练模型 → 模型评估中心」进入。
- **评测**　按「模型连接 → 评测题集 → 新建实验 → 实验记录」操作。组标题旁的加号打开[新建实验](../../../static/js/experiments/create.js)时，题目从空选开始。浏览过题集不代表选中它。只有明确试跑示例或从指定题集发起时才可预选。助手可在实验前出题、实验后解读。「发起模型对比」和「对比已有实验」继续分开。
- **回看**　报告中心汇集已有评测实验与训练验证。训练成员和仅训练入口的管理员仍经「已训练模型」查看有权访问的验证报告。保留训练任务、助手待确认角标和最近实验的直接链接。

## 任务 1 · 验证分组顺序与权限

**文件与接口**　在 `static/js/platform/shell.js` 增加 `workspaceNavHtml(workspace)`，输入 `/api/workspace` 提供的 `admin`、`can_evaluate`、`training_enabled`，返回主导航 HTML 字符串。`tests/render_frontend.cjs` 直接检查输出。

- [x] **1.1** 在 `tests/render_frontend.cjs` 的 `vm.runInContext` 异步函数内，紧接 `const adminState=state;` 插入以下独立代码块。运行 `.\.venv\Scripts\python.exe -m unittest tests.test_frontend -v`，先确认缺少 `workspaceNavHtml` 时测试失败。

```js
{
  const prepare='etl training-data workbench';
  const train='algorithms designer training automl jobs registry';
  const evaluate='models datasets experiments assistant protocol';
  const manage='compute scheduler operations users settings';
  const limited='home training-data workbench '+train+' compute scheduler settings';
  for(const [admin,can_evaluate,training_enabled,order] of [
    [true,true,true, ['home reports',prepare,train,evaluate,manage].join(' ')],
    [true,true,false,['home reports',evaluate,prepare,train,manage].join(' ')],
    [true,false,true,limited],
    [false,false,true,limited]
  ]){
    const html=workspaceNavHtml({admin,can_evaluate,training_enabled});
    const ids=Array.from(html.matchAll(/data-nav="([^"]+)"/g),m=>m[1]);
    assert.equal(ids.join(' '),order);
    assert.equal(new Set(ids).size,ids.length);
    assert.equal((html.match(/data-action="new"/g)||[]).length,Number(can_evaluate));
    assert.equal(html.includes('aria-label="大模型评测"'),can_evaluate);
  }
}
```

- [x] **1.2** 用以下函数替换 `shell.js` 的 `const workspaceGroups` 声明。依据筛选后是否有 `experiments` 放置加号，消除现有 `title==='模型评测'` 对中文标题的依赖。仅使用 `training_enabled` 排序，训练进程离线、任务状态和角标变化不能导致重排。

```js
function workspaceNavHtml(workspace){
  const data=['数据准备',['etl','training-data','workbench']];
  const train=['小模型训练',['algorithms','designer','training','automl','jobs','registry']];
  const evaluate=['大模型评测',['models','datasets','experiments','assistant','protocol']];
  const groups=workspace.training_enabled?[data,train,evaluate]:[evaluate,data,train];
  groups.push(['算力与运维',['compute','scheduler','operations']],['系统管理',['users','settings']]);
  const allowed=page=>canVisit(page,workspace);
  const top=['home','reports'].filter(allowed).map(workspaceLink).join('');
  return top+groups.map(([title,items])=>{
    const visible=items.filter(allowed);
    if(!visible.length)return '';
    const add=visible.includes('experiments')?`<button type="button" data-action="new" title="新建实验" aria-label="新建实验">${icon('plus')}</button>`:'';
    return `<div class="nav-group" role="group" aria-label="${title}">
      <div class="nav-caption"><span>${title}</span>${add}</div>${visible.map(workspaceLink).join('')}</div>`;
  }).join('');
}
```

- [x] **1.3** 在 `syncWorkspaceNav()` 内保留 `const nav=$('#workspace-nav');`，将其后的第一个条件块替换为 `if(!nav.children.length)nav.innerHTML=workspaceNavHtml(state);`。保留下方历史记录和角标刷新逻辑。重跑 `tests.test_frontend`，四组顺序均应通过。训练成员和从仅训练入口登录的管理员均只显示 12 项，无评测组、报告中心、用户管理、ETL 或运维入口。
- [x] **1.4** 核对仅包含本步差异后提交。用 `git add -p -- static/js/platform/shell.js tests/render_frontend.cjs` 选择改动，检查 `git diff --cached --stat` 和 `git diff --cached --check`，执行 `git commit -m "按工作区与权限排列工作台主导航"`。

## 任务 2 · 统一页面、引导与文档用语

**文件与接口**　`static/js/shared.js` 的 `names[page]` 同时供侧栏、标签页和首页常用工具读取。列表页 `heading(title, subtitle, controls)` 的第一项使用相同名称。实验名、任务名、模型比较等详情标题保留原意。

- [x] **2.1** 在 `tests/browser_smoke.cjs` 首次登录、关闭欢迎窗口且 `await visible('.overview');` 之后加入以下断言。按[开发指南](../../development.md#浏览器端到端检查)准备 Playwright，运行 `node tests/browser_smoke.cjs`，旧版应先在「评测报告」与「报告中心」的差异处失败。

```js
for(const [id,label] of Object.entries({
  reports:'报告中心',etl:'ETL 工作流与批次','training-data':'训练数据集',
  workbench:'表格处理',algorithms:'算法库',designer:'网络结构设计',
  training:'手动训练',automl:'自动选模',registry:'已训练模型',
  datasets:'评测题集',compute:'算力监控',scheduler:'队列与配额'
})){
  const link=page.locator('#workspace-nav [data-nav="'+id+'"]');
  assert.equal(await link.getAttribute('href'),'#'+id);
  assert.equal(await link.getAttribute('aria-label'),label);
  assert.equal(await link.getAttribute('title'),label);
  assert.equal(await link.innerText(),label);
  await link.click();
  await page.locator('#workspace-nav [data-nav="'+id+'"][aria-current="page"]').waitFor();
  assert.equal(await page.locator('#main h1').first().innerText(),label);
  assert.ok((await page.title()).endsWith(' · '+label));
}
await click('[data-nav=home]');
await visible('.overview');
```

- [x] **2.2** 在 `names` 原声明中改动下列 11 个值，保留其余键。以下代码供独立预览，正式实现直接改原值，避免维护两份字典。

```js
Object.assign(names,{
  reports:'报告中心', etl:'ETL 工作流与批次', 'training-data':'训练数据集',
  workbench:'表格处理', algorithms:'算法库', designer:'网络结构设计',
  training:'手动训练', automl:'自动选模', registry:'已训练模型',
  compute:'算力监控', scheduler:'队列与配额'
});
```

- [x] **2.3** 按下表修改硬编码标题和指路文字。`#datasets` 侧栏已叫「评测题集」，页标题还叫「数据集」，这是第 12 处。重跑步骤 2.1，核实标签页、菜单提示、无障碍名称、页面标题与地址。

| `static/js/` 下的文件 | 具体改动 |
| --- | --- |
| `datasets/catalog.js`、`workspace.js` | 将 `datasetsPage` 中 `heading` 的首个参数改为 `names.datasets`，评测说明里指向 `#datasets` 的链接显示「评测题集」。保留官方数据集、评分分母等专业术语 |
| `platform/overview.js`、`platform/jobs.js`、`platform/comparison.js` | `reportIndexPage` 和 `registryPage` 分别用 `names.reports`、`names.registry`。比较页的返回链接用 `'返回'+names.registry`。保留「模型评估中心」的独立测试入口 |
| `platform/training.js`、`platform/workbench.js`、`platform/automl.js`、`platform/etl.js` | 算法、训练数据和手动训练的标题分别用 `names.algorithms`、`names['training-data']`、`names.training`。更新相互跳转、处理提示和保存确认中的页名。自动选模页说明保留 AutoML 术语 |
| `platform/compute.js` | 监控、调度两页标题及互链用 `names.compute`、`names.scheduler`。GPU 指标、调度动作及成员只读限制保持原样 |
| `guide.js`、`experiments/list.js` | 成员引导写「训练数据集 → 手动训练 → 训练任务 → 已训练模型」。首次评测卡片按「模型连接、评测题集、评测助手」排列，保留引导目标选择器和现有示例选题条件 |

在 `tests/render_frontend.cjs` 同步检查成员首页。将原有 `memberHome` 断言改为以下两行，避免只检查旧文案而漏掉越权入口。

```js
assert.doesNotMatch(memberHome,/新建实验|实验记录|评测报告|报告中心|查看示例报告/);
assert.ok(!memberHome.includes('href="#reports"'));
```

- [x] **2.4** 更新 `README.md`、`README_en.md`、`docs/usage.md`、`docs/training.md`、`docs/etl.md`、`docs/operations.md` 中的菜单路径。例如「数据准备 → ETL 工作流与批次 → 数据批次」「小模型训练 → 已训练模型 → 模型评估中心」「算力与运维 → 服务器运维」。检查旧锚点和示例截图，只更新显示过期导航的截图，使用临时工作区。
- [x] **2.5** 通过下方验收后，逐文件用 `git add -p` 选择本次改动，核对 `git diff --cached --stat` 和 `git diff --cached --check`。提交说明用「统一工作台左侧菜单、页面标题与使用引导」。仅在实际交付后勾选 #123，同步统计、验收结果及下一步。

## 交付验收

在仓库根目录按[开发指南](../../development.md)使用隔离环境。`tests/agents_smoke.cjs` 通过 `tests/onboarding.cjs` 加载 `tests/guides.cjs`，验证首次使用。`tests/browser_smoke.cjs` 另测同事登录已有实验的工作区。训练和 ETL 的集成测试使用各自的临时 Compose 项目。

```powershell
$env:PYTHON = (Resolve-Path '.\.venv\Scripts\python.exe').Path
$env:PYTHONUTF8 = '1'
$env:NODE_PATH = Join-Path $env:TEMP 'dataforge-ui-test\node_modules'
& $env:PYTHON -m unittest tests.test_frontend tests.test_layout -v
node tests/browser_smoke.cjs
node tests/agents_smoke.cjs
node tests/training_smoke.cjs
node tests/etl_smoke.cjs
git diff --check
```

| 场景 | 通过条件 |
| --- | --- |
| 首次评测与回访 | 关闭引导、打开或取消「新建实验」均无模型调用。新建对比需显式选题。最近实验可搜索，`#experiments/…` 高亮实验记录，`#report/…` 高亮报告中心，浏览器后退恢复原位置 |
| 训练与成员 | `/training`、`#workbench?dataset=…`、`#registry/compare/…` 等书签仍可用。`#validation/…` 在完整工作台高亮报告中心，在受限入口高亮已训练模型。无权直达的页面回到首页。用户切换后无前一账号的菜单、记录或角标 |
| 移动与键盘 | 1366×768、1440×900 检查展开与折叠，390×844 深色检查抽屉。Tab 顺序与视觉一致，图标有可读名称，Esc 关闭抽屉后焦点回到打开按钮。所有入口可滚动到达。任务与待确认数更新时不重建菜单或抢焦点 |
| 可选服务 | 未启用训练时优先看到评测并可查看启用说明。离线时次序稳定。未启用 ETL 或运维时仍有说明。已启用时点击入口不会自动运行批次、启动训练或登录服务器 |

## 规划期验证 · 2026-12-28（历史对照）

用[本机模拟工作区](../../../tests/browser_fixture.py)在 Chrome 临时替换页面脚本，对照原版与预览。只统计主导航链接，包含首页，排除分组标题和按钮。

| 入口 | 当前 | 基础评测预览 | 启用训练的布局预览 |
| --- | ---: | ---: | ---: |
| 报告中心（原评测报告） | 15 | 2 | 2 |
| 模型连接 | 14 | 3 | 12 |
| 评测题集 | 13 | 4 | 13 |
| 实验记录 | 11 | 5 | 14 |

在上述三个视口中，预览均能首屏看到这四项。390×844 下完整布局首屏显示 14 个链接，评测助手紧随实验记录，需向下滚动。四种权限与部署组合用合成状态核对，链接数依次为 21、21、12、12。

步骤 2.1 的 12 组名称与标题均通过。折叠后可打开报告中心，深色手机抽屉中 Tab 依次经过「新建实验」和「模型连接」，Esc 能返回菜单按钮。浏览题集后从侧栏打开新建实验仍显示「已选 0 题」，取消后模型请求为 0。

在临时副本加入步骤 1.1 的断言，确认原版缺少函数时测试失败。加入菜单函数、名称和成员首页断言后，`tests.test_frontend` 通过。另在两套浏览器回归的主页面加载预览，工作台 19 组、助手 15 组通过，仅使用本机模拟模型。预览覆盖分组、名称与页面标题。后续引导文案、训练成员、仅训练 HTTPS 会话与 ETL 的实际验收见[回归基线](../../../TODO.md#sidebar-check)。
