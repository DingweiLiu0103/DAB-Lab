'use strict';

// A fresh workspace with no credentials. Nothing in this walkthrough should contact a model.
const assert=require('node:assert/strict');
module.exports=async function onboarding({page,at,click,close,has,shot}){
  async function widths(name){
    for(const width of [768,390,320]){
      await page.setViewportSize({width,height:width===320?640:844});
      await page.emulateMedia({colorScheme:width===390?'dark':'light'});
      const clipped=await page.evaluate(()=>{
        const items=document.querySelectorAll('html,.starter,.ds-draft-shelf,.assistant-panel,.assistant-options,.assistant-compose,.form-actions,dialog[open]');
        return [...items].filter(x=>x.scrollWidth>x.clientWidth+1)
          .map(x=>[x.className||x.tagName,x.scrollWidth,x.clientWidth]);
      });
      if(name==='first-attach'){
        const boxes=await page.evaluate(()=>['#assistant-model','#assistant-limit'].map(id=>document.querySelector(id).clientWidth));
        assert.ok(boxes[0]>=72&&boxes[1]>=71,'clipped model or call limit at '+width+'px '+boxes);
        assert.equal(await at('#assistant-feed').evaluate(feed=>feed.scrollTop),0);
        assert.ok(await at('.assistant-panel').evaluate(panel=>panel.scrollHeight<=panel.clientHeight+1),'assistant controls should fit at '+width);
      }
      await shot(name+'-'+width);
      assert.deepEqual(clipped,[],name+' overflow at '+width+'px '+JSON.stringify(clipped));
    }
    await page.setViewportSize({width:1360,height:950});
  }
  await has('.starter','配置第一个模型');
  assert.equal(await page.locator('[data-action=quick-retail]').count(),0);
  assert.equal(await at('.starter .demo-link').getAttribute('href'),'/demo');
  await at('#dialog[open] #guide-welcome').waitFor();
  await shot('first-start');
  await widths('first-start');
  await require('./guides.cjs')({page,at,click,close,has,shot});
  await click('.starter [data-action=add-model]');
  await at('.connection-form').waitFor();
  await close();
  await click('.starter [data-action=sample-draft]');
  await at('#sc-editor').waitFor();
  assert.ok(await at('#sc-generate').isDisabled());
  assert.ok(await page.locator('.sc-card').count()>=4);
  const title=await at('#sc-title').inputValue();
  await click('#guide-context');
  for(let i=0;i<3;i++)await click('[data-tour=next]');
  assert.equal(await at('#sc-reviewed').isChecked(),false);
  assert.ok(await at('#sc-publish').isDisabled());
  await close();
  await click('[data-nav=datasets]');
  await has('#ds-draft',title);
  await shot('draft-shelf');
  await widths('draft-shelf');
  await click('[data-action=resume-draft]');
  await at('#sc-editor').waitFor();
  assert.equal(await at('#sc-title').inputValue(),title);
  await close();
  await click('.import-menu summary');
  await click('[data-action=import-table]');
  await at('#sc-drop').waitFor();
  assert.ok(await at('#sc-start [value=table]').isChecked());
  await close();
  await click('.import-menu summary');
  await click('[data-action=import-scenario]');
  await at('#sc-package').waitFor();
  await close();
  await click('[data-action=discuss-draft]');
  await has('#assistant-attachment',title);
  await has('#assistant-sync','待配置');
  const input=at('#assistant-message');
  const unsent=await input.inputValue();
  assert.match(unsent,/检查题目/);
  assert.ok(await at('#assistant-send').isDisabled());
  await shot('first-attach');
  await widths('first-attach');
  await click('#assistant-notice [data-action=add-model]');
  const url=await page.evaluate(()=>state.models.find(m=>m.id==='default').base_url);
  assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/v1$/);
  await at('[name=base_url]').fill(url);
  await at('#provider-model').fill('reader-b');
  await at('[name=name]').fill('Reader B');
  await at('[name=api_key]').fill('local-fixture');
  await click('.connection-form [type=submit]');
  await has('#assistant-sync','已就绪');
  assert.equal(await page.locator('[name=api_key]').count(),0);
  assert.ok(await at('#assistant-send').isEnabled());
  // Practising with a working model and a pending prompt must never send it.
  await click('#guide-entry');
  await click('[data-action=guide-topic][data-id=assistant]');
  await has('.guide-card','从一个具体需求开始');
  assert.equal(await page.locator('[data-tour=fill]').count(),0);
  await input.press('Enter');
  await input.press('Control+Enter');
  await page.keyboard.press('Escape');
  await at('#guide-layer').waitFor({state:'detached'});
  assert.equal(await input.inputValue(),unsent);
  await has('#assistant-attachment',title);
  await click('[data-nav=experiments]');
  await click('[data-action=quick-retail]');
  await has('#run-estimate','1 次模型调用');
  assert.equal(await page.locator('[name=model_ids]:checked').count(),1);
  assert.ok(await at('#compare-next').isHidden());
  await click('[data-action=experiment-mode][data-id=performance]');
  await click('#guide-context');
  await has('.guide-card','并发性能测试');
  for(let i=0;i<4;i++)await click('[data-tour=next]');
  assert.ok(await at('#benchmark-form').isVisible());
  await click('[data-action=experiment-mode][data-id=dataset]');
  await has('#run-estimate','1 次模型调用');
  await click('[data-run-mode=pro]');
  await at('[name=architectures][value=react]').check();
  await at('[name=architectures][value=single]').uncheck();
  await has('#run-estimate','调用次数不限');
  await click('[data-run-limit=max_steps]');
  assert.equal(await page.evaluate(()=>document.activeElement.name),'max_steps');
  await at('[name=max_steps]').fill('3');
  await has('#run-estimate','最多 3 次模型调用');
  await click('.advanced summary');
  await widths('first-estimate');
  await close();
  await click('[data-nav=assistant]');
  await has('#assistant-attachment',title);
  assert.equal(await input.inputValue(),unsent);
  await require('./workflows.cjs').connection({page,click,at,has,close,url});
  console.log('PASS first run, no-key local example, drafts, imports, in-place connection and budget controls');
};
