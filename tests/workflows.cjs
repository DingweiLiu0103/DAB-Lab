'use strict';

// Shares the browser fixture, its loopback-only request rules and assertions.
const assert=require('node:assert/strict');
const fs=require('node:fs');

async function connection({page,click,at,has,close,url}){
  await click('[data-nav=experiments]');
  await click('[data-action=quick-retail]');
  await click('[data-run-mode=pro]');
  await at('#run-repeats').fill('3');
  await at('#modal-form [name=name]').fill('未完成的对比');
  await click('#run-connect');
  await at('[name=api_key]').fill('discard-this-key');
  await page.keyboard.press('Escape');
  assert.equal(await at('#run-repeats').inputValue(),'3');
  assert.equal(await at('#modal-form [name=name]').inputValue(),'未完成的对比');
  await click('#run-connect');
  await at('[name=base_url]').fill(url);
  await at('#provider-model').fill('reader-c');
  await at('[name=name]').fill('Reader C');
  await at('[name=api_key]').fill('fixture-new-key');
  await click('.connection-form [type=submit]');
  await has('#run-estimate','6 次试验');
  await click('[data-run-mode=quick]');
  await has('#run-estimate','2 次试验');
  await click('[data-run-mode=pro]');
  await has('#run-estimate','6 次试验');
  await click('#run-library');
  await at('#recipe-name').fill('我的回归模板');
  await click('#save-recipe');
  await has('#run-feedback','已保存模板');
  await close();
  // Fail a static dependency once. Recovery must not send a model request.
  await page.route('**/reports.js',r=>r.abort('failed'),{times:1});
  await page.reload();
  await click('[data-action=flow-resume]');
  await has('#run-estimate','6 次试验');
  assert.equal(await at('#modal-form [name=name]').inputValue(),'未完成的对比');
  await close();
  await click('[data-action=flow-templates]');
  await click('[data-recipe][aria-label="应用我的回归模板"]');
  await has('#run-estimate','6 次试验');
  assert.equal(await at('#run-repeats').inputValue(),'3');
  await close();
  assert.doesNotMatch(await page.evaluate(()=>JSON.stringify([sessionStorage,localStorage])),/fixture-new-key|discard-this-key|local-fixture/);
  await click('[data-action=flow-toggle]');
  assert.ok(await at('#quick-actions').isHidden());
  await page.reload();
  await at('[data-action=flow-toggle]').waitFor();
  assert.ok(await at('#quick-actions').isHidden());
  await click('[data-action=flow-toggle]');
  await page.evaluate(()=>{
    const templates=savedRecipes();
    templates[0].models.push('removed-connection');
    templates[0].sets[0].revision='retired-revision';
    localStorage.setItem(recipeKey(),JSON.stringify(templates));
  });
  await click('[data-action=flow-templates]');
  await click('[aria-label="应用我的回归模板"]');
  await has('#run-feedback','缺少部分模型');
  await has('#run-feedback','题集版本已变');
  assert.ok(await at('#modal-form [type=submit]').isDisabled());
  await close();
  console.log('PASS inline model cancel/save, modes, template and tab recovery without credentials');
}

async function budget({page,click,el,requests}){
  const sent=()=>requests.filter(url=>url.endsWith('/api/batches')).length;
  const before=sent();
  let message;
  page.once('dialog',async dialog=>{message=dialog.message();await dialog.dismiss();});
  await click('#modal-form [type=submit]');
  assert.match(message,/上限为 1 次/);
  assert.equal(sent(),before);
  await el('[name=max_batch_calls]').fill('1');
  await page.setViewportSize({width:320,height:568});
  await click('[data-budget-cover]');
  await page.setViewportSize({width:1360,height:950});
  assert.equal(await el('[name=max_batch_calls]').inputValue(),'2');
}

async function reading({page,el,click,has}){
  assert.equal(await page.locator('[data-action=history-open]').count(),0);
  assert.match(await el('.heading-actions .primary').innerText(),/退步/);
  await has('.report-brief','Pass@1');
  await has('.report-brief','平均');
  await has('.report-brief','费用');
  await click('.heading-actions .primary');
  await has('.q-table','revenue');
  await el('#q-query').fill('revenue');
  await page.setViewportSize({width:390,height:620});
  await el('[data-q-check]').check();
  const y=await page.evaluate(()=>{window.scrollTo(0,500);return window.scrollY;});
  assert.ok(y>0);
  await page.reload();
  await has('.q-table','revenue');
  await page.waitForFunction(top=>Math.abs(scrollY-top)<3,y);
  assert.equal(await el('#q-query').inputValue(),'revenue');
  assert.equal(await el('[data-action=q-filter][aria-pressed=true]').getAttribute('data-id'),'loss');
  assert.equal(await el('[data-q-check]').isChecked(),false);
  await page.setViewportSize({width:1360,height:950});
  await el('#q-query').fill('');
  console.log('PASS smart report link, refresh of filter, query and scroll, clear paid replay selection');
}

async function background({page,click,el,visible,has,shot}){
  await click('[data-nav=datasets]');
  await click('[data-action=build-scenario]');
  await el('#sc-title').fill('草稿恢复');
  await el('#sc-brief').fill('按紧急程度分类');
  await page.keyboard.press('Escape');
  await page.reload();
  await click('[data-action=build-scenario]');
  assert.equal(await el('#sc-title').inputValue(),'草稿恢复');
  assert.equal(await el('#sc-brief').inputValue(),'按紧急程度分类');
  await click('#sc-create');
  await el('#sc-instruction').fill('先问清规则');
  let calls=0,release;
  const gate=new Promise(resolve=>{release=resolve;});
  const path='**/api/scenarios/generate';
  const delay=async route=>{calls++;await gate;await route.abort('failed');};
  await page.route(path,delay);
  try{
    await click('#sc-generate');
    await visible('#job-time');
    await click('.generating [data-action=close]');
    await click('.task-links [data-action=task-open]');
    await visible('#job-time');
    await click('#close-dialog');
    await click('#rail [data-action=new]');
    await el('#modal-form [name=name]').fill('切换页面不打断');
    release();
    await page.waitForFunction(()=>document.querySelector('#sync-state')?.textContent.includes('出题未确认'));
    assert.equal(await el('#modal-form [name=name]').inputValue(),'切换页面不打断');
    await click('#close-dialog');
    await click('.task-links [data-action=task-open]');
    await visible('#sc-editor .error-retry');
    assert.equal(await el('#sc-instruction').inputValue(),'先问清规则');
    await click('#sc-editor .error-retry');
    await has('#sc-status','暂未收到新题目');
    assert.equal(calls,1);
    await shot('generation-recovery');
    await click('#close-dialog');
  }finally{
    release();
    await page.unroute(path,delay);
  }
  console.log('PASS background generation, lost response, manual read-only recovery, no duplicate request');
}

async function versions({page,click,el,visible,has,narrow,shot}){
  const ids=await page.evaluate(async()=>{
    const example=await scenarioApi('example',{kind:'text'});
    const doc=await scenarioApi('edit',{...scenarioKey(example),title:'版本匹配测试'});
    const first=await scenarioApi('publish',{...scenarioKey(doc),reviewed:true});
    const tasks=doc.tasks.slice(1);
    tasks[0]={...tasks[0],expected:'不同答案',tags:['唯一新标签']};
    const second=await scenarioApi('edit',{...scenarioKey(first.draft),tasks});
    const result=await scenarioApi('publish',{...scenarioKey(second),reviewed:true});
    return [first.dataset.id,result.dataset.id];
  });
  await page.reload();
  await el('#ds-source').selectOption('text');
  await page.keyboard.press('Control+k');
  assert.equal(await page.evaluate(()=>document.activeElement.id),'ds-search');
  await el('#ds-search').fill('唯一新标签');
  assert.equal(await page.locator('.ds-item').count(),1);
  await el('#ds-search').fill('版本匹配测试');
  await click('[data-action=bank-toggle]');
  await el('#ds-select-visible').check();
  await has('.ds-batch','已选 2 组 · 11 题');
  const download=page.waitForEvent('download');
  await click('[data-action=bank-export]');
  const items=JSON.parse(fs.readFileSync(await (await download).path(),'utf8'));
  assert.deepEqual(items.map(r=>r.id).sort(),ids.slice().sort());
  for(const item of items)assert.deepEqual(Object.keys(item).sort(),['count','id','name','revision','source']);
  await shot('batch-datasets');
  await narrow('batch-datasets');
  await click('[data-action=bank-diff]');
  await el('#v-left').selectOption(ids[0]);
  await el('#v-right').selectOption(ids[1]);
  await has('#v-result','移除 1 · 修改 1 · 相同 4');
  await click('#v-result details summary');
  await has('.version-tasks','不同答案');
  await shot('dataset-diff');
  await narrow('dataset-diff');
  await click('#v-swap');
  await has('#v-result','新增 1 · 移除 0');
  await click('#close-dialog');
  await click('[data-action=bank-run]');
  assert.equal(await page.locator('[name=dataset_ids]:checked').count(),2);
  await has('#run-estimate','11 次试验');
  await click('#close-dialog');
  await click('[data-action=bank-toggle]');
  await click('[data-ds-manage="'+ids[0]+'"]');
  await click('[data-action=bank-copy]');
  await has('.sc-header','副本');
  await has('#sc-size','6 题');
  assert.ok(await el('#sc-publish').isDisabled());
  await click('#close-dialog');
  await visible('#ds-draft-filter');
  await el('#ds-draft-filter').fill('版本匹配测试 · 副本');
  await has('#ds-draft-count','1');
  await click('[data-action=bank-copy-draft]');
  await has('.sc-header','副本 · 副本');
  await click('#close-dialog');
  console.log('PASS dataset and draft search, multi-select, export, aligned version diff and independent copies');
}

module.exports={connection,budget,reading,background,versions};
