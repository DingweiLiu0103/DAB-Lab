'use strict';

// The same disposable 120-order fixture as the selection regression. No external services.
const {spawn}=require('node:child_process');
const {createInterface}=require('node:readline');
const {randomUUID}=require('node:crypto');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');

const fixture=`
import os,sys,tempfile,threading
for key in tuple(os.environ):
    if key.startswith(('DATAFORGE_','DAB_')):
        del os.environ[key]
with tempfile.TemporaryDirectory() as root:
    os.environ['DATAFORGE_DATA_DIR']=root
    from tests.test_selection import Selections,BUYERS
    from dataforge import storage
    from dataforge.web.auth import Accounts
    from dataforge.web.server import Server,Handler
    case=Selections()
    try:
        case.setUp()
        Accounts(storage.DATA,8771).reset('admin',sys.stdin.readline().strip())
        bad=case.file('broken',['buyer','region'],BUYERS[1:]+[BUYERS[1],['','private-region']])
        tiers=case.file('tiers',['buyer','tier'],[[k,'private-tier'] for k,_ in BUYERS])
        archived=dict(case.file('archive',['buyer','region'],BUYERS[:5]),name='buyers')
        case.plan(case.primary,bad,tiers,archived,case.dimension)
        with Server(('127.0.0.1',0),Handler) as app:
            threading.Thread(target=app.serve_forever,daemon=True).start()
            print(app.server_port,flush=True)
            sys.stdin.readline()
            app.shutdown()
    finally:
        case.doCleanups()
`;

(async()=>{
  const child=spawn(process.env.PYTHON||'python',['-X','utf8','-c',fixture],{stdio:['pipe','pipe','inherit'],windowsHide:true});
  const exited=new Promise(resolve=>child.on('exit',resolve));
  const lines=createInterface({input:child.stdout})[Symbol.asyncIterator]();
  let browser;
  try{
    const password=randomUUID();
    child.stdin.write(password+'\n');
    const port=Number((await lines.next()).value);
    assert.ok(port>0);
    const base='http://127.0.0.1:'+port;
    browser=await chromium.launch({channel:process.env.DATAFORGE_CHROME_CHANNEL||'chrome'});
    const page=await browser.newPage({viewport:{width:390,height:840},colorScheme:'dark'});
    page.setDefaultTimeout(20000);
    const errors=[],writes=[],plans=[];
    page.on('pageerror',e=>errors.push(e.message));
    await page.goto(base);
    await page.fill('#username','admin');
    await page.fill('#password',password);
    await page.click('#login-submit');
    await page.waitForSelector('.overview');
    await page.goto(base+'/#settings');
    await page.click('[data-open=items]');
    await page.click('#projects [data-project=sources]');
    await page.click('#source-plan summary');
    page.on('request',req=>{
      if(req.method()==='POST')writes.push(new URL(req.url()).pathname);
      if(req.url().endsWith('/sources/preview'))plans.push(req.postDataJSON());
    });
    const form=page.locator('#source-plan');
    const parts=form.locator('[data-inputs] section');
    async function choose(index,name,column){
      const part=parts.nth(index);
      await part.locator('[name=table]').selectOption({label:name+' · records'});
      await part.locator('[name=keep]').nth(column).check();
    }
    for(const id of ['archive','buyers']){
      assert.match(await page.locator('[data-source="'+id+'"] summary').innerText(),new RegExp('buyers \\['+id+'\\]'));
      assert.equal(await parts.first().locator('[name=table] option').filter({hasText:'buyers ['+id+'] · records'}).count(),1);
    }
    await choose(0,'sales',1);
    await form.locator('[data-add]').click();
    await choose(1,'broken',1);
    await form.locator('[data-add]').click();
    await choose(2,'tiers',1);
    const preview=()=>form.locator('[type=submit]').click();
    const result=form.locator('#source-result');
    await preview();
    await result.locator('[data-fix-join]').waitFor();
    assert.equal(await result.locator('[data-join-check]').count(),2);
    const bad=await result.locator('[data-join-check="1"]').innerText();
    assert.match(bad,/broken/);
    assert.match(bad,/空键行 1.*重复行 1.*未匹配主表行 4/);
    assert.match(await result.locator('[data-join-check="2"]').innerText(),/全部匹配/);
    assert.equal(await result.locator('[data-proof],[data-download-selection],[data-transfer],table').count(),0);
    assert.doesNotMatch(await result.innerText(),/private-region|private-tier|C0[01]/);
    const fits=()=>page.locator('#dialog').evaluate(el=>el.scrollWidth<=el.clientWidth+1);
    assert.ok(await fits());
    await result.locator('[data-fix-join]').click();
    assert.ok(await parts.nth(1).locator('[name=right]').evaluate(el=>el===document.activeElement));
    await choose(1,'buyers [buyers]',1);
    const unavailable=await parts.nth(2).locator('[name=table]').evaluate(select=>
      Array.from(select.options).filter(o=>o.disabled).map(o=>o.textContent));
    assert.deepEqual(unavailable,['sales · records','buyers [buyers] · records']);
    assert.equal(await result.innerText(),'');
    await preview();
    await result.locator('[data-proof]').waitFor();
    assert.match(await result.innerText(),/结果行数 · 120/);
    assert.match(await result.locator('[data-join-check="1"]').innerText(),/buyers \[buyers\]/);
    assert.deepEqual(plans[1].inputs.map(x=>x.source),['sales','buyers','tiers']);
    assert.doesNotMatch(await result.innerText(),/private-tier|C0[01]/);
    assert.equal(await result.locator('[data-fix-join]').count(),0);
    const download=result.locator('[data-download-selection]');
    assert.equal(await download.innerText(),'下载 SeaTunnel 选源配置');
    assert.ok(await fits());
    await page.setViewportSize({width:1280,height:840});
    assert.ok(await fits());
    await page.click('#dialog .language-switch');
    assert.equal(await download.innerText(),'Download SeaTunnel configuration');
    assert.match(await result.innerText(),/Lookup checks/);
    await page.setViewportSize({width:390,height:840});
    assert.ok(await fits());
    assert.deepEqual(writes,Array(2).fill('/api/projects/sources/preview'));
    assert.deepEqual(errors,[]);
    console.log('PASS unambiguous same-name sources, lookup diagnostics, masked failures, 120 recovered orders and no dispatch');
  }finally{
    child.stdin.end();
    await browser?.close();
    assert.equal(await exited,0);
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
