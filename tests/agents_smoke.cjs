'use strict';

// Exercise the actual DSH worker, UI, HTTP adapter and evaluator against isolated local fixtures.
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {randomUUID}=require('node:crypto');
const {createInterface}=require('node:readline');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');

async function run(firstRun){
  const env={...process.env,DATAFORGE_TEST_FIRST_RUN:firstRun?'1':'0'};
  const child=spawn(process.env.PYTHON||'python',['-m','tests.browser_fixture'],{env,stdio:['pipe','pipe','inherit'],windowsHide:true});
  const output=createInterface({input:child.stdout})[Symbol.asyncIterator]();
  let browser,page,passed=false;
  const issues=[];
  const shot=async name=>{
    if(page&&process.env.DATAFORGE_TEST_SHOTS)await page.screenshot({path:path.join(process.env.DATAFORGE_TEST_SHOTS,name+'.png'),animations:'disabled'});
  };
  try{
    const {port,code}=JSON.parse((await output.next()).value);
    const base='http://127.0.0.1:'+port;
    browser=await chromium.launch({channel:process.env.DATAFORGE_CHROME_CHANNEL||'chrome',headless:true});
    page=await browser.newPage({viewport:{width:1360,height:950},locale:'zh-CN',colorScheme:'light'});
    page.setDefaultTimeout(12000);
    page.on('pageerror',e=>issues.push(e.message));
    page.on('response',r=>{if(r.status()>=400)issues.push(r.status()+' '+r.url());});
    page.on('dialog',d=>d.accept());
    await page.route('**/*',route=>{
      const url=route.request().url();
      if(url.startsWith(base+'/')||/^(blob|data):/.test(url))return route.continue();
      issues.push(url);
      return route.abort();
    });
    const at=sel=>page.locator(sel).first();
    const click=require('./rail.cjs').clickIn(page);
    const has=(sel,text)=>page.locator(sel).filter({hasText:text}).first().waitFor({state:'visible'});
    const close=()=>click('#close-dialog');
    async function assistantLayout(){
      const layout=await at('.assistant-panel').evaluate(node=>{
        const s=getComputedStyle(node);
        return {
          border:parseFloat(s.borderInlineStartWidth)+parseFloat(s.borderInlineEndWidth),
          shadow:s.boxShadow,
          fits:document.documentElement.scrollHeight<=innerHeight+1,
          composer:document.querySelector('#assistant-send').getBoundingClientRect().bottom<=innerHeight+1
        };
      });
      assert.deepEqual(layout,{border:0,shadow:'none',fits:true,composer:true});
    }
    async function mobile(name){
      await page.setViewportSize({width:390,height:844});
      await page.emulateMedia({colorScheme:'dark'});
      await shot(name+'-mobile');
      await assistantLayout();
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1&&!Array.from(document.querySelectorAll('.assistant-compose,#assistant-feed,.assistant-options')).some(el=>el.scrollWidth>el.clientWidth+1)),name+' overflow');
      await page.emulateMedia({colorScheme:'light'});
      await page.setViewportSize({width:1360,height:950});
    }
    async function send(prompt,expected){
      if(prompt)await at('#assistant-message').fill(prompt);
      await click('#assistant-send');
      await has('.assistant-reply',expected);
      await page.waitForFunction(()=>!assistantState.data.busy&&!assistantState.sending&&document.querySelector('#assistant-sync')?.textContent==='已就绪');
      assert.equal(await at('#assistant-message').inputValue(),'');
    }
    await page.goto(base+'/#experiments');
    const password=randomUUID();
    await at('#code').fill(code);
    await at('#username').fill('lab-test');
    await at('#password').fill(password);
    await at('#confirm').fill(password);
    await click('#login-submit');
    await at('.starter').waitFor();
    if(firstRun){
      await require('./onboarding.cjs')({page,at,click,close,has,shot});
      assert.deepEqual(issues,[]);
      passed=true;
      return;
    }
    await at('#dialog[open] #guide-welcome').waitFor();
    await page.keyboard.press('Escape');
    await at('#dialog').waitFor({state:'hidden'});
    await click('[data-nav=assistant]');
    await has('#assistant-sync','已就绪');
    await at('.assistant-intro').waitFor();
    await shot('assistant-start');
    await assistantLayout();
    await mobile('assistant-start');
    await click('[data-action=assistant-example]');
    assert.match(await at('#assistant-message').inputValue(),/工单/);
    await send('请为售后工单分流设计两道题，覆盖单一诉求与多重诉求。请检查标准答案并申请发布。','已生成 2 道');
    assert.equal(await page.locator('.assistant-step').count(),3);
    await has('#assistant-progress','核对 2 题');
    await click('#assistant-track-toggle');
    await has('#assistant-track','已写入 2 题');
    await click('#assistant-track-toggle');
    await has('.assistant-preview','退款');
    assert.equal(await page.locator('[data-action=assistant-review]').count(),1);
    assert.equal(await at('#assistant-inbox').innerText(),'操作记录');
    await at('.assistant-step').waitFor({state:'hidden'});
    await click('[data-turn-process]');
    await at('.assistant-step').waitFor({state:'visible'});
    await click('[data-turn-process]');
    await at('.assistant-step').waitFor({state:'hidden'});
    assert.ok(await at('[data-action=assistant-review]').isVisible());
    assert.equal(await page.locator('.assistant-error').count(),0);
    await shot('assistant-draft');
    await mobile('assistant-draft');
    await click('[data-action=assistant-review]');
    await at('#assistant-reviewed').waitFor();
    assert.equal(await page.locator('#dialog .assistant-questions li').count(),2);
    await shot('assistant-publish');
    await click('#answer-check summary');
    await at('#answer-check select').selectOption('second');
    await click('#answer-check button');
    await has('#answer-check [role=status]','待复核 1 题');
    await shot('answer-review');
    assert.ok(await at('#assistant-reviewed').isDisabled());
    await at('#answer-check input').check();
    assert.ok(await at('#assistant-reviewed').isEnabled());
    const first=await at('[data-action=assistant-review]').getAttribute('data-id');
    await at('#assistant-reviewed').check();
    await click('#review-edit');
    await at('.agent-revision .sc-question').fill('客户表示退款迟迟未到账，应选退款还是换货？');
    await at('.agent-revision .sc-tags').fill('资金到账');
    await shot('review-edit');
    await click('.agent-revision [type=submit]');
    await has('#dialog .assistant-questions','资金到账');
    assert.equal(await at('#assistant-reviewed').isChecked(),false);
    await close();
    await has('.assistant-preview','资金到账');
    assert.notEqual(await at('[data-action=assistant-review]').getAttribute('data-id'),first);
    assert.equal(await page.locator('[data-action=assistant-review]').count(),1);
    assert.equal(await page.evaluate(()=>state.datasets.filter(d=>d.source==='scenario-text').length),0);
    await click('[data-action=assistant-review]');
    await at('#assistant-reviewed').check();
    await click('#modal-form button[type=submit]');
    await has('#assistant-progress','已发布 2 题');
    await click('[data-action=assistant-compare]');
    await send(null,'共 2 道题、4 次请求');
    await click('[data-action=assistant-review]');
    await has('.assistant-facts','Reader B');
    assert.ok((await at('#assistant-progress').textContent()).includes('确认评测'));
    await shot('assistant-approval');
    await click('#modal-form button[type=submit]');
    await at('[data-action=assistant-analyze]').waitFor();
    await page.waitForFunction(()=>state.experiments.length===1&&state.experiments[0].status==='completed');
    await has('#assistant-progress','评测已完成');
    await click('[data-action=assistant-analyze]');
    await send(null,'Reader B 通过一题');
    await at('#assistant-progress [data-action=assistant-supplement]').waitFor();
    assert.equal(await page.locator('.assistant-turn .assistant-card').count(),0);
    await shot('assistant-results');
    await mobile('assistant-results');
    await click('.assistant-links a[href^="#report/"]');
    await at('#report-content').waitFor();
    await shot('assistant-report-handoff');
    const reportUrl=page.url();
    await has('.report-brief','少答对 1 题');
    await click('[data-action=assistant-supplement]');
    await has('#extra-questions','case-02');
    assert.equal(await page.locator('#extra-questions li').count(),1);
    await close();
    await click('[data-action=assistant-from-report]');
    await has('.assistant-reply','Reader B 通过一题');
    await has('#assistant-references','售后工单');
    assert.match(await at('#assistant-message').inputValue(),/分析引用实验/);
    assert.equal(await page.locator('.assistant-turn').count(),3);
    await click('[data-action=assistant-unref]');
    console.log('PASS DSH create, validate, approve publication, run two models, compare and open report');

    const sceneCount=()=>page.evaluate(()=>state.datasets.filter(d=>d.source==='scenario-text').map(d=>d.task_count).sort());
    const sizes=await sceneCount();
    await at('#assistant-message').fill('');
    await page.goto(reportUrl);
    await click('[data-action=q-jump]');
    await at('[data-q-check]').check();
    await click('[data-action=assistant-supplement]');
    await has('#extra-scope','勾选题目');
    await has('#extra-questions','case-02');
    await at('#extra-count').fill('1');
    await page.setViewportSize({width:375,height:812});
    await shot('supplement-375');
    assert.ok(await page.evaluate(()=>document.querySelector('#dialog').scrollWidth<=document.querySelector('#dialog').clientWidth+1));
    await click('#modal-form button[type=submit]');
    await has('#assistant-references','Reader A');
    await has('#assistant-references','Reader B');
    await has('#assistant-attachment','副本');
    assert.match(await at('#assistant-message').inputValue(),/case-02/);
    assert.doesNotMatch(await at('#assistant-message').inputValue(),/case-01|退款|换货/);
    assert.equal(await page.locator('.assistant-turn').count(),3);
    assert.deepEqual(await sceneCount(),sizes);
    await send(null,'已追加 1 题');
    await has('.assistant-preview','包裹有破损');
    assert.equal(await page.locator('[data-action=assistant-review]').count(),1);
    await click('[data-action=assistant-review]');
    await at('#assistant-reviewed').waitFor();
    assert.equal(await page.locator('#dialog .assistant-questions li').count(),3);
    assert.equal(await at('#assistant-reviewed').isChecked(),false);
    await at('#assistant-reviewed').check();
    await click('#modal-form button[type=submit]');
    await has('#assistant-progress','按原模型复测');
    assert.deepEqual(await sceneCount(),[...sizes,3].sort());
    // One connection can still represent two thinking modes in the original batch.
    // Exercise preflight only, then return to the unmodified two-model experiment.
    await page.evaluate(()=>{
      const data=structuredClone(assistantState.data);
      const source=data.turns.findLast(t=>t.references.some(r=>r.kind==='experiment'));
      source.references=source.references.filter(r=>r.id!=='second');
      const id=document.querySelector('#assistant-progress [data-action=assistant-start]').dataset.id;
      const original=state.experiments,run=original[0];
      try{
        state.experiments=['off','on'].map((mode,i)=>({...run,id:i?'paired':run.id,
          batch_id:'thinking-pair',models:run.models.slice(0,1),config:{...run.config,thinking_mode:mode,
            thinking_api:'template',max_tokens:3072,max_batch_calls:12,repeats:2,concurrency:2}}));
        const retest=retestPlan(data,id);
        newExperiment(null,[],id,null,{compare:true,modelIds:retest.models.map(m=>m.id),retest});
      }finally{state.experiments=original;}
    });
    for(const [field,value] of Object.entries({thinking_mode:'compare',thinking_api:'template',repeats:'2',
      concurrency:'2',max_tokens:'3072'}))assert.equal(await at('[name='+field+']').inputValue(),value);
    await has('#run-estimate','12 次试验');
    await click('#modal-form button[type=submit]');
    await has('.run-review','核对思考模式对比');
    assert.doesNotMatch(await at('.run-review').innerText(),/与原批次不同|单模型试跑/);
    await click('.run-review .ghost');
    await close();
    await click('#assistant-progress [data-action=assistant-start]');
    await has('#run-estimate','6 次试验');
    assert.equal(await at('[name=max_tokens]').inputValue(),'2048');
    assert.equal(await at('[name=trial_timeout]').inputValue(),'300');
    assert.equal(await at('[name=max_batch_calls]').inputValue(),'4');
    await has('#run-estimate','上限不足');
    await click('[data-budget-cover]');
    assert.equal(await page.locator('[name=model_ids]:checked').count(),2);
    assert.equal(await at('#baseline').inputValue(),'default');
    await click('#modal-form button[type=submit]');
    await has('.run-review','6 次模型调用');
    await has('.run-review','与原批次不同 · 调用预算');
    await shot('retest-375');
    await click('.run-review .ghost');
    assert.equal(await page.evaluate(()=>state.experiments.length),1);
    await click('#modal-form button[type=submit]');
    await click('.run-review .primary');
    await page.waitForFunction(()=>state.experiments.length===2&&state.experiments.every(e=>e.status==='completed'));
    const newUrl=await page.evaluate(()=>reportHref(state.experiments[0]));
    await page.goto(base+'/'+newUrl);
    await has('.report-brief','3 题');
    await has('.retest-summary','新增题');
    const partition=await page.evaluate(()=>reportView.result.retest);
    assert.equal(partition.length,2);
    for(const {groups,paired} of partition){
      assert.deepEqual([groups.same.questions,groups.changed.questions,groups.added.questions],[2,0,1]);
      assert.equal(paired.questions,2,paired.reason);
      assert.equal(paired.delta,paired.after-paired.before);
      assert.equal(paired.budget_changed,true);
    }
    await has('.retest-summary','批次调用上限已调整');
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth),true);
    await shot('retest-report');
    await page.setViewportSize({width:1360,height:950});
    await page.goto(base+'/#assistant');
    console.log('PASS scoped question outcomes, targeted copy, human approval, original model selection and separate retest');

    await click('[data-action=assistant-reset]');
    await at('.assistant-intro').waitFor();
    await at('#assistant-message').fill('测试已保存的工单中断恢复');
    await click('#assistant-send');
    await has('#assistant-progress','已保存 2 题');
    await click('[data-action=assistant-recover]');
    await at('#assistant-reviewed').waitFor();
    assert.equal(await at('#assistant-reviewed').isChecked(),false);
    assert.equal(await page.locator('#dialog .assistant-questions li').count(),2);
    await at('#assistant-reviewed').check();
    await click('#modal-form button[type=submit]');
    await has('#assistant-progress','已发布 2 题');
    await at('#assistant-progress [data-action=assistant-recover]').waitFor({state:'hidden'});
    await click('[data-action=assistant-reset]');
    await at('.assistant-intro').waitFor();
    await click('[data-action=assistant-attach]');
    await at('#assistant-file').setInputFiles({name:'private-file.csv',mimeType:'text/csv',buffer:Buffer.from('id,amount\nprivate-row,22\nc,13')});
    await at('#modal-form [name=title]').fill('门店经营分析');
    await at('#modal-form [name=brief]').fill('设计一道计数题');
    await click('#modal-form button[type=submit]');
    await has('#assistant-attachment','门店经营');
    await send('请按已选表格结构设计一道计数题。','已检查所选资料');
    await has('[data-action=assistant-draft]','1 题');
    await click('[data-action=assistant-draft]');
    await has('#sc-size','1 题');
    await click('#sc-assistant');
    await has('#assistant-attachment','1 题');
    await click('[data-action=assistant-detach]');
    await click('[data-action=assistant-attach]');
    await click('#assistant-package');
    await at('#sc-package').setInputFiles('docs/examples/support.scenario.json');
    await click('#sc-load-package');
    await has('#assistant-attachment','6 题');
    await click('[data-action=assistant-detach]');
    await click('[data-action=assistant-connect]');
    await at('#agent-grant [value=datasets]').check();
    await at('#agent-grant [value=experiments]').check();
    await shot('assistant-connections');
    await click('#assistant-issue');
    await at('#agent-secret').waitFor();
    const secret=await at('#agent-secret').inputValue();
    assert.ok(secret.startsWith('dab_'));
    await at('#agent-format').selectOption('mcp');
    const settings=JSON.parse(await at('#agent-secret').inputValue());
    assert.equal(settings.mcpServers['dataforge'].url,base+'/mcp/lab');
    await at('#agent-format').selectOption('dsh');
    assert.ok((await at('#agent-secret').inputValue()).includes('/mcp/lab'));
    const download=page.waitForEvent('download');
    await click('#assistant-spec');
    const spec=fs.readFileSync(await (await download).path(),'utf8');
    assert.ok(!spec.includes(secret)&&spec.includes('/api/v1/tools/request_experiment'));
    await close();
    await page.locator('#agent-secret').waitFor({state:'detached'});
    assert.ok(!await page.evaluate(key=>JSON.stringify(localStorage).includes(key)||JSON.stringify(sessionStorage).includes(key),secret));
    await click('[data-nav=models]');
    const external=await fetch(base+'/api/v1/tools/request_experiment',{
      method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+secret},
      body:JSON.stringify({name:'外部评测申请',dataset_id:'demo-retail',model_ids:['second']})
    });
    assert.equal((await external.json()).status,'pending');
    await has('[aria-controls=nav-experiments] b','1');
    await require('./rail.cjs').reveal(page,'[data-nav=assistant]');
    await has('#agent-pending','1');
    await click('[data-nav=assistant]');
    await has('#assistant-inbox','待确认');
    await click('#assistant-inbox');
    await has('#dialog .assistant-card','外部评测申请');
    await click('#dialog [data-action=assistant-review]');
    await click('#assistant-reject');
    await at('#agent-pending').waitFor({state:'hidden'});
    assert.equal(await page.evaluate(()=>state.experiments.length),2);
    await click('[data-action=assistant-connect]');
    await click('[data-revoke]');
    await page.locator('[data-revoke]').waitFor({state:'detached'});
    await close();
    await require('./assistant_live.cjs')({page,shot,click,has,mobile});
    const touch=await browser.newPage({
      storageState:await page.context().storageState(),isMobile:true,hasTouch:true,locale:'zh-CN',
      viewport:{width:360,height:780},colorScheme:'dark'
    });
    touch.setDefaultTimeout(12000);
    touch.on('dialog',d=>d.accept());
    touch.on('pageerror',e=>issues.push(e.message));
    touch.on('response',r=>{if(r.status()>=400)issues.push(r.status()+' '+new URL(r.url()).pathname);});
    touch.on('requestfailed',r=>{if(r.resourceType()==='script')issues.push(new URL(r.url()).pathname+' '+r.failure()?.errorText);});
    await touch.route('**/*',r=>{
      const url=r.request().url();
      if(url.startsWith(base+'/'))return r.continue();
      issues.push(url);
      return r.abort();
    });
    await touch.goto(base+'/#assistant');
    await touch.locator('.assistant-text h3').waitFor();
    await touch.locator('[data-action=assistant-reset]').tap();
    await touch.locator('.assistant-intro').waitFor();
    const compose=touch.locator('#assistant-message');
    await compose.fill('安全渲染测试');
    await compose.press('Enter');
    assert.equal(await compose.inputValue(),'安全渲染测试\n');
    assert.equal(await touch.locator('.assistant-turn').count(),0);
    await touch.locator('#assistant-mention').tap();
    await touch.locator('#assistant-menu [role=option]').filter({hasText:'Retail'}).first().tap();
    await touch.locator('#assistant-references').filter({hasText:'Retail'}).waitFor();
    assert.equal(await compose.inputValue(),'安全渲染测试\n');
    await touch.locator('#assistant-send').tap();
    await touch.locator('.assistant-text h3').waitFor();
    assert.equal(await touch.locator('.assistant-turn').count(),1);
    assert.ok(await touch.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
    await touch.close();
    console.log('PASS touch keyboard newline, reference picker and explicit send');
    assert.deepEqual(issues,[]);
    console.log('PASS local upload privacy, package restore, scoped connection, OpenAPI download and revocation');
    passed=true;
  }catch(e){
    if(page&&!await page.locator('#agent-secret').count())await shot('agent-failure');
    if(issues.length)console.error(issues.slice(0,4));
    throw e;
  }finally{
    await browser?.close();
    child.stdin.end('\n');
    const end=await output.next();
    if(passed){
      const {requests,declined,reconnected}=JSON.parse(end.value);
      if(firstRun)assert.equal(requests,0);
      else{
        assert.equal(declined,1,'no automatic retries after HTTP 422');
        assert.equal(reconnected,1,'reconnecting the event stream must not rerun a model');
      }
      console.log('PASS isolated model HTTP requests',requests);
    }
  }
}
run(true).then(()=>run(false)).catch(e=>{console.error(e.stack?.slice(-1250));process.exitCode=1;});
