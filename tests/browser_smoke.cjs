'use strict';

// Optional end-to-end test. Uses an ephemeral account, a loopback model and synthetic documents.
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const assert=require('node:assert/strict');
const {createInterface}=require('node:readline');
const path=require('node:path');
const fs=require('node:fs');
const {pathToFileURL}=require('node:url');

async function offlineDemo(browser,preview){
  const context=await browser.newContext({offline:true,viewport:{width:1360,height:950},locale:'zh-CN'});
  try{
    const page=await context.newPage(), errors=[];
    page.setDefaultTimeout(10000);
    page.on('pageerror',e=>errors.push(e.message));
    page.on('request',r=>{if(!/^(file|data|blob):/.test(r.url()))errors.push(r.url());});
    // A downloaded example must still work with site storage and network access blocked.
    await page.addInitScript(()=>Object.defineProperty(window,'localStorage',{get(){throw new Error('blocked');}}));
    await page.goto(preview);
    await page.locator('[data-action=q-jump][data-id$=":loss"]').first().click();
    const rows=page.locator('.q-table tbody tr');
    assert.equal(await rows.count(),3);
    await page.locator('[data-action=q-swap]').click();
    assert.equal(await rows.count(),9);
    await page.locator('[data-action=q-detail]').first().click();
    await page.locator('#q-contents').filter({hasText:'active = 1'}).waitFor();
    await page.locator('#close-dialog').click();
    await page.locator('#report-tab-overview').click();
    const event=page.waitForEvent('download');
    await page.locator('[data-action=export-report]').click();
    const doc=JSON.parse(fs.readFileSync(await (await event).path(),'utf8'));
    assert.equal(doc.groups[0].pairs[0].losses,3);
    await page.locator('.guide-demo-start').click();
    for(let i=1;i<=4;i++){
      await page.locator('.guide-step').filter({hasText:i+' / 4'}).waitFor();
      await page.locator('[data-tour=next]').click();
    }
    assert.equal(await page.locator('#guide-layer').count(),0);
    assert.equal(await rows.count(),3);
    const snippets=await page.locator('#q-contents .q-columns .q-first').allInnerTexts();
    assert.equal(snippets.length,2);
    assert.match(snippets[0],/paid = 1/);
    assert.doesNotMatch(snippets[1],/paid = 1/);
    assert.deepEqual(errors,[]);
    console.log('PASS offline example, swap, SQL, JSON export and guided replay without storage');
  }finally{await context.close();}
}

async function run(){
  const child=spawn(process.env.PYTHON||'python',['-m','tests.browser_fixture'],{stdio:['pipe','pipe','inherit'],windowsHide:true});
  const output=createInterface({input:child.stdout})[Symbol.asyncIterator]();
  let browser,page,finished=false;
  const errors=[],requests=[],external=[];
  const shot=async name=>{
    if(!process.env.DAB_TEST_SHOTS||!page)return;
    await page.screenshot({path:path.join(process.env.DAB_TEST_SHOTS,name+'.png'),fullPage:!(await page.locator('dialog[open]').count()),animations:'disabled'});
  };
  try{
    const start=await output.next();
    assert.ok(start.value,'Browser fixture failed to start');
    const {port,code,ocr,answer_book,preview}=JSON.parse(start.value);
    const base='http://127.0.0.1:'+port;
    browser=await chromium.launch({channel:process.env.DAB_CHROME_CHANNEL||'chrome',headless:true});
    await offlineDemo(browser,process.env.DAB_TEST_DEMO?pathToFileURL(process.env.DAB_TEST_DEMO).href:preview);
    page=await browser.newPage({viewport:{width:1360,height:950},locale:'zh-CN',colorScheme:'light'});
    page.setDefaultTimeout(14000);
    page.on('pageerror',e=>{errors.push(e.message);console.warn('PAGE',e.message);});
    page.on('response',r=>{if(r.status()>=400)errors.push(r.status()+' '+r.url());});
    await page.route('**/*',route=>{
      const url=route.request().url();
      if(url.startsWith(base+'/')||url.startsWith('blob:')||url.startsWith('data:')){
        requests.push(url);
        return route.continue();
      }
      external.push(url);return route.abort();
    });
    const el=selector=>page.locator(selector).first();
    const click=selector=>el(selector).click();
    const visible=selector=>el(selector).waitFor({state:'visible'});
    const has=(selector,part)=>page.locator(selector).filter({hasText:part}).first().waitFor({state:'visible'});
    async function unframed(selector){
      await visible(selector);
      const frames=await page.locator(selector).evaluateAll(nodes=>nodes.filter(node=>{
        const style=getComputedStyle(node);
        return parseFloat(style.borderInlineStartWidth)||parseFloat(style.borderInlineEndWidth)||
          style.boxShadow!=='none'||!['rgba(0, 0, 0, 0)',getComputedStyle(document.body).backgroundColor].includes(style.backgroundColor);
      }).map(node=>node.className||node.id));
      assert.deepEqual(frames,[],selector+' has a page frame');
    }
    async function narrow(name){
      await page.setViewportSize({width:390,height:844});
      await page.emulateMedia({colorScheme:'dark'});
      await shot(name+'-mobile');
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),name+' page overflows');
      await page.emulateMedia({colorScheme:'light'});
      await page.setViewportSize({width:1360,height:950});
    }
    async function complete(){
      await visible('#main .badge.completed');
      assert.deepEqual(errors,[]);
    }
    async function submit(){
      const response=page.waitForResponse(r=>r.url().endsWith('/api/batches'));
      await click('#modal-form [type=submit]');
      const r=await response;
      assert.ok(r.ok(),await r.text());
      const data=await r.json();
      await page.waitForURL('**/#experiments/'+data.experiments[0].id);
      await complete();
      return data;
    }
    await page.goto(base+'/');
    await visible('#login-submit');
    await shot('login');
    await click('a[href="/demo"]');
    const before=requests.length;
    await has('.report-scope','50%');
    await shot('demo');
    await click('[data-action=q-jump]');
    await visible('.q-table');
    assert.equal(await page.locator('.q-table tbody tr').count(),3);
    await shot('questions');
    await narrow('questions');
    await click('[data-action=q-detail]');
    await has('#q-contents','paid = 1');
    await has('#q-first-note','第 1 次');
    assert.equal(await page.locator('#q-contents section').count(),2);
    await el('#q-repeat').selectOption('4');
    await shot('trial');
    await narrow('trial');
    await click('#close-dialog');
    for(const tab of ['datasets','tags','costs','failures','overview'])await click('#report-tab-'+tab);
    assert.equal(requests.slice(before).filter(u=>u.includes('/api/')).length,0);
    assert.deepEqual(errors,[]);
    console.log('PASS demo, all report tabs, question drill-down, mobile and dark scheme');
    await click('.report-back');
    await el('#code').fill(code);
    await el('#username').fill('browser-test');
    await el('#password').fill('disposable-login');
    await el('#confirm').fill('disposable-login');
    await click('#login-submit');
    await visible('#dialog[open] #guide-welcome');
    await click('#close-dialog');
    await visible('.overview');
    await click('[data-nav=experiments]');
    await visible('.starter');
    await shot('starter');
    await unframed('.starter');
    await click('#rail-toggle');
    for(const [nav,selector] of [['datasets','.ds-panel'],['models','.model-records'],['protocol','.protocol>details'],['experiments','.starter']]){
      await click('[data-nav="'+nav+'"]');
      await unframed(selector);
    }
    await click('#rail-toggle');
    console.log('PASS workspace pages and collapsed navigation');
    const workflows=require('./workflows.cjs');
    const controls={page,click,el,visible,has,shot,narrow,requests};
    const scenarios=()=>require('./scenarios_smoke.cjs')({page,base,shot,narrow,visible,el,click,has,submit,errors,external});
    if(process.env.DAB_TEST_SCENARIO_ONLY){
      await scenarios();
      assert.deepEqual(errors,[]);
      assert.deepEqual(external,[]);
      finished=true;return;
    }
    await click('[data-action=quick-retail]');
    await has('#run-estimate','1 次试验');
    await has('#compare-next','Reader B');
    await click('#compare-next');
    assert.ok(await el('#modal-form [name=model_ids][value=second]').isChecked());
    assert.equal(await el('#baseline').inputValue(),'default');
    await click('[data-run-mode=pro]');
    await el('#modal-form [name=name]').fill('Retail · A 与 B');
    await click('.advanced summary');
    await el('[name=max_batch_calls]').fill('1');
    await click('.advanced summary');
    await has('#run-estimate','至少 1 次试验无法调用模型');
    await click('[data-run-limit=max_batch_calls]');
    assert.equal(await page.evaluate(()=>document.activeElement.name),'max_batch_calls');
    await workflows.budget(controls);
    await has('#run-estimate','2 次模型调用');
    assert.equal(await page.locator('.run-shortfall').count(),0);
    await shot('retail');
    // The server commits the batch, but its response and the first receipt lookup are lost.
    let batch,submission,attempts=0;
    await page.route('**/api/batches',async route=>{
      attempts++;
      const payload=route.request().postDataJSON();
      submission=payload.submission_id;
      const response=await route.fetch();
      batch=await response.json();
      await route.abort();
    });
    await page.route('**/api/submissions/*',route=>route.abort(),{times:1});
    await click('#modal-form [type=submit]');
    await has('#form-error','提交结果未知');
    await page.reload();
    await has('#main',submission.slice(-8));
    await click('[data-action=lookup-run]');
    await page.waitForURL('**/#experiments/'+batch.experiments[0].id);
    await complete();
    assert.equal(attempts,1);
    await page.unroute('**/api/batches');
    console.log('PASS read-only recovery after lost batch response and page reload');
    assert.equal(batch.experiments[0].config.max_batch_calls,2);
    await has('.failure-replay','2 / 2');
    // Another browser signs into the same workspace after it already has experiments.
    const colleague=await browser.newPage({isMobile:true,hasTouch:true,viewport:{width:320,height:568},locale:'zh-CN'});
    try{
      colleague.setDefaultTimeout(10000);
      colleague.on('pageerror',e=>errors.push(e.message));
      const find=selector=>colleague.locator(selector).first();
      async function login(){
        await find('#username').fill('browser-test');
        await find('#password').fill('disposable-login');
        await find('#login-submit').tap();
        await find('.records').waitFor();
      }
      await colleague.goto(base+'/#experiments');
      await login();
      await find('#dialog[open] #guide-welcome').waitFor();
      assert.ok(await find('#guide-skip').evaluate(b=>b.getBoundingClientRect().bottom<=innerHeight));
      await find('#guide-skip').tap();
      await find('#rail-open').tap();
      await find('.account-menu summary').tap();
      await find('[data-action=logout]').tap();
      await login();
      assert.ok(await find('#dialog').isHidden());
      await find('#rail-open').tap();
      await find('#guide-entry').tap();
      await find('.guide-menu').waitFor();
      await find('[data-action=guide-topic][data-id=workspace]').tap();
      await find('.guide-card').waitFor();
      await find('[data-tour=skip]').tap();
      assert.ok(await find('.records').isVisible());
      console.log('PASS first login with existing experiments, skip, sign out, sign in and mobile replay');
    }finally{await colleague.close();}
    await click('a[href="#report/'+batch.id+'"]');
    await unframed('#report-content');
    await page.setViewportSize({width:320,height:568});
    await unframed('#report-content');
    assert.ok(await el('.selection-report .tabs').evaluate(n=>n.scrollWidth<=n.clientWidth+1));
    await click('[data-action=figure-zoom]');
    const key=el('.scroll-legend');
    await visible('.scroll-legend');
    const startX=(await key.boundingBox()).x;
    const moved=await el('.figure-sheet').evaluate(n=>{n.scrollLeft=n.scrollWidth;return n.scrollLeft});
    assert.ok(moved>0&&Math.abs((await key.boundingBox()).x-startX)<1);
    assert.equal(await el('.plot-legend').isVisible(),false);
    await click('[data-action=figure-zoom]');
    await page.setViewportSize({width:1360,height:950});
    await workflows.reading(controls);
    await click('[data-action=q-detail]');
    await has('#q-contents','470');
    await has('#q-first-note','首次不同');
    await click('#close-dialog');
    await click('[data-action=q-replay]');
    await has('#dialog-title','诊断复跑');
    await has('#run-estimate','2 次试验');
    await shot('diagnostic');
    const diagnostic=await submit();
    assert.equal(diagnostic.experiments[0].diagnostic.kind,'regressions');
    assert.deepEqual(diagnostic.experiments[0].diagnostic.experiment_ids,[batch.experiments[0].id]);
    await has('#main','诊断复跑 · 来源');
    await unframed('.metrics');
    console.log('PASS sign-in, actual SQL, API trial, budget counter and diagnostic replay');
    await page.goto(base+'/#datasets');
    await click('.import-menu summary');
    await click('[data-action=import-invoices]');
    await el('#invoice-name').fill('合成差旅票据');
    const files=ocr.files.map(f=>({name:f.name,mimeType:f.name.endsWith('pdf')?'application/pdf':f.name.endsWith('jpeg')?'image/jpeg':'image/png',buffer:Buffer.from(f.content,'base64')}));
    await el('#invoice-files').setInputFiles(files.slice(0,2));
    const transfer=await page.evaluateHandle(f=>{
      const d=new DataTransfer();
      const data=Uint8Array.from(atob(f.content),c=>c.charCodeAt(0));
      d.items.add(new File([data],f.name,{type:'image/jpeg'}));return d;
    },ocr.files[2]);
    await el('#invoice-drop').dispatchEvent('drop',{dataTransfer:transfer});
    await has('#invoice-count','3 份');
    const template=page.waitForEvent('download');
    await click('#invoice-template');
    assert.equal((await template).suggestedFilename(),'票据答案.xlsx');
    await el('#invoice-sheet').setInputFiles({name:'labels.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(ocr.answers))});
    await has('#invoice-status','已读入');
    assert.equal(await el('[data-row="0"][data-cell="0"]').inputValue(),'000048');
    assert.equal(await el('[data-kind="1"]').inputValue(),'money');
    await shot('invoice');
    await narrow('invoice');
    await click('#modal-form [type=submit]');
    await has('.ds-item','合成差旅票据');
    await click('.ds-item .row-title');
    await visible('.invoice-image img');
    await page.waitForFunction(()=>document.querySelector('.invoice-image img')?.naturalWidth>0);
    await click('#close-dialog');
    await click('.ds-item [data-action=run-dataset]');
    await has('#run-estimate','3 次试验');
    assert.ok((await el('#ocr-instructions').inputValue()).includes('票号'));
    await el('#modal-form [name=name]').fill('票据 · 原提示词');
    await shot('invoice-run');
    await submit();
    await has('.ocr-metrics','66.7%');
    await el('#ocr-field').selectOption('票号');
    const csv=page.waitForEvent('download');
    await click('[data-action=ocr-csv]');
    assert.ok(fs.readFileSync(await (await csv).path(),'utf8').includes('000048'));
    await click('.ocr-list [data-action=ocr-review]');
    await has('.invoice-fields','000048');
    await click('#close-dialog');
    await click('[data-action=clone]');
    await el('#ocr-instructions').fill((await el('#ocr-instructions').inputValue())+' 核对号码');
    await el('#modal-form [name=name]').fill('票据 · 强调号码');
    const newer=await submit();
    await click('a[href="#report/'+newer.id+'"]');
    await click('#main .heading-actions .dropdown summary');
    const sharing=page.waitForEvent('download');
    await click('[data-action=share-report]');
    const summary=fs.readFileSync(await (await sharing).path(),'utf8');
    assert.match(summary,/字段准确率/);
    assert.doesNotMatch(summary,/reader-a|Reader A|000048|本地-PDF|核对号码/);
    await click('[data-action=prompt-open]');
    await click('[name=add]');
    await click('#modal-form [type=submit]');
    await has('.prompt-pair','B · 当前提示词');
    await has('.prompt-turns','整票改对 1 份');
    await shot('prompts');
    await narrow('prompts');
    await click('[data-action=prompt-questions][data-id="总额"]');
    await visible('.q-table');
    assert.equal(await page.locator('.q-table tbody tr').count(),2);
    await click('[data-action=q-detail]');
    await has('#q-contents','1123.50');
    const prompts=await page.locator('#q-contents .ocr-prompt-view').allTextContents();
    assert.equal(prompts.length,2);
    assert.ok(!prompts[0].includes('核对号码')&&prompts[1].includes('核对号码'));
    await shot('invoice-diff');
    await narrow('invoice-diff');
    await click('.q-invoice summary');
    await page.waitForFunction(()=>document.querySelector('.q-invoice img')?.naturalWidth>0);
    await click('#close-dialog');
    await el('#q-query').fill('本地-PNG');
    await has('.q-table','本地-PNG.png');
    assert.equal(await page.locator('.q-table tbody tr').count(),1);
    await click('#report-tab-history');
    await click('[data-action=prompt-turn][data-id=fixed]');
    await has('.q-table','本地-PDF.pdf');
    assert.equal(await page.locator('.q-table tbody tr').count(),1);
    console.log('PASS PDF/JPG/PNG, drop, template, label grid, OCR images, CSV and controlled prompt comparison');
    await page.goto(base+'/#datasets');
    await click('.import-menu summary');
    await click('[data-action=import-invoices]');
    await el('#invoice-name').fill('合成车票');
    await el('#invoice-files').setInputFiles(files.slice(1,2));
    await el('#invoice-sheet').setInputFiles({name:'我的车票.xlsx',mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:Buffer.from(answer_book,'base64')});
    await has('#invoice-status','已读入');
    assert.equal(await el('[data-row="0"][data-cell="0"]').inputValue(),'G001');
    assert.equal(await el('[data-kind="1"]').inputValue(),'money');
    await el('[data-row="0"][data-cell="1"]').fill('39.50');
    await click('#invoice-add');
    await el('[data-field="2"]').fill('车厢');
    await el('[data-row="0"][data-cell="2"]').fill('04');
    await click('#modal-form [type=submit]');
    await has('.ds-item','合成车票');
    await page.locator('.ds-item').filter({hasText:'合成车票'}).locator('[data-action=run-dataset]').click();
    await has('#run-estimate','1 次试验');
    const bank=el('#invoice-bank'),instruction=el('#ocr-instructions'),ticketID=await bank.inputValue();
    const otherID=await bank.locator('option').filter({hasText:'合成差旅票据'}).getAttribute('value');
    assert.ok((await instruction.inputValue()).includes('车厢'));
    await instruction.fill('临时草稿，仅用于车票');
    await bank.selectOption(otherID);
    assert.ok((await instruction.inputValue()).includes('总额'));
    await bank.selectOption(ticketID);
    assert.equal(await instruction.inputValue(),'临时草稿，仅用于车票');
    await click('[data-rule=reset]');
    assert.ok((await instruction.inputValue()).includes('车厢'));
    await shot('invoice-sets');
    await click('#close-dialog');
    console.log('PASS Excel, manual grid, switching sets and isolated prompt drafts');
    await scenarios();
    await page.goto(base+'/#experiments');
    await click('#rail [data-action=new]');
    await click('[data-run-mode=pro]');
    await click('[data-bank-source=official]');
    await visible('#bank-hints');
    await el('#bank-hints').selectOption('plain');
    await el('#scope-preset').selectOption('leaderboard');
    await has('#scope-note','54 题');
    await el('#modal-form [name=architectures][value=single]').check();
    await has('#scope-note','43 题');
    await el('#scope-preset').selectOption('catalog');
    await has('#scope-note','53 题');
    await el('#modal-form [name=architectures][value=single]').uncheck();
    await el('#bank-hints').selectOption('official');
    await el('#scope-preset').selectOption('catalog');
    await has('#scope-note','104 题');
    await el('#scope-preset').selectOption('files');
    await has('#scope-note','17 题');
    await el('#scope-preset').selectOption('starter');
    await has('#scope-note','6 题');
    await shot('scopes');
    if(process.env.DAB_TEST_FILES){
      await click('#scope-use');
      await page.waitForFunction(()=>document.querySelector('#scope-use')?.textContent==='选用');
      await click('#scope-use');
      await has('#run-estimate','6 次试验');
      await el('#scope-preset').selectOption('files');
      assert.ok(await el('#modal-form [type=submit]').isDisabled());
      await el('#scope-preset').selectOption('');
      await el('#bank-hints').selectOption('plain');
      await has('#bank-progress','已选 0 题');
      await el('#scope-preset').selectOption('starter');
      await has('#scope-use','接入题集');
      await click('#scope-use');
      await page.waitForFunction(()=>document.querySelector('#scope-use')?.textContent==='选用');
      await click('#scope-use');
      await has('#run-estimate','6 次试验');
      await click('#bank-clear');
      await el('#bank-hints').selectOption('official');
      await has('#run-estimate','6 次试验');
      await el('#modal-form [name=architectures][value=react]').uncheck();
      await el('#modal-form [name=architectures][value=single]').check();
      await el('#modal-form [name=concurrency]').fill('2');
      const official=await submit();
      await has('.detail-meta','双库试跑');
      await click('a[href="#report/'+official.id+'"]');
      await has('.report-scope','完整判分');
      await shot('six-report');
      await page.goto(base+'/#experiments');
      await click('#rail [data-action=new]');
    }
    await click('[data-action=experiment-mode][data-id=performance]');
    for(const level of [8,16,32,64,128])await el('[name=level][value="'+level+'"]').uncheck();
    await el('[name=load]').selectOption('equal');
    await el('[name=total]').fill('20');
    await el('[name=context]').selectOption('both');
    await el('[name=long_tokens]').fill('512');
    await click('#benchmark-form [type=submit]');
    await complete();
    await has('.latency-summary','建议 4 路');
    await el('#latency-first').fill('0.001');
    await has('.latency-summary','暂无可推荐档位');
    await el('#latency-first').fill('3');
    await shot('latency');
    await narrow('latency');
    const exportCsv=page.waitForEvent('download');
    await click('.figure-export a[href$="/csv"]');
    assert.ok(fs.readFileSync(await (await exportCsv).path(),'utf8').includes('耗时 P99'));
    assert.deepEqual(errors,[]);
    assert.deepEqual(external,[]);
    console.log('PASS four scope presets, performance sweep, tails, threshold controls and CSV');
    await workflows.background(controls);
    await workflows.versions(controls);
    assert.deepEqual(errors,[]);
    assert.deepEqual(external,[]);
    finished=true;
  }catch(error){
    if(page){
      await shot('failed');
      console.error(page.url(),(await page.locator('body').innerText()).slice(-1100));
    }
    throw error;
  }finally{
    await browser?.close();
    child.stdin.end('stop\n');
    const result=await output.next();
    if(result.value)console.log('Local fixture',result.value);
    if(finished){
      assert.ok(result.value,'Fixture did not finish offline checks');
      assert.equal(JSON.parse(result.value).verified,process.env.DAB_TEST_FILES?6:0);
    }
  }
}
run().catch(error=>{console.error(error);process.exitCode=1;});
