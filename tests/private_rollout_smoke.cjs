'use strict';
// A disposable browser workspace and two local OpenAI-compatible HTTP fixtures.
const {spawn}=require('node:child_process');
const {createInterface}=require('node:readline');
const {randomUUID}=require('node:crypto');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const fixture=`
import sys,os,tempfile
for k in tuple(os.environ):
    if k.startswith(('DATAFORGE_', 'DAB_')): del os.environ[k]
with tempfile.TemporaryDirectory() as folder:
    os.environ['DATAFORGE_DATA_DIR']=folder
    from tests.test_private_rollout import Rollout
    from dataforge import storage
    from dataforge.evaluation.grading import stats
    test=Rollout()
    try:
        test.setUp()
        test.accounts.reset('admin-test',sys.stdin.readline().strip())
        exp=test.runs
        for r in exp['results']:
            r.update(dataset_name='orders',model_name=r['model_id'])
        exp.update(name='Orders',stats=stats(exp['results']),created_at=storage.now())
        storage.put('experiments',exp)
        print(test.port,flush=True)
        for line in sys.stdin:
            print(*(len(s.calls) for s in test.hosts.values()),flush=True)
    finally:
        test.doCleanups()
`;
(async()=>{
  const child=spawn(process.env.PYTHON||'python',['-X','utf8','-c',fixture],{stdio:['pipe','pipe','inherit'],windowsHide:true});
  const exited=new Promise(resolve=>child.on('exit',resolve));
  const lines=createInterface({input:child.stdout})[Symbol.asyncIterator]();
  let browser;
  try{
    const password=randomUUID();
    child.stdin.write(password+'\n');
    const base='http://127.0.0.1:'+(await lines.next()).value;
    const calls=async expected=>{
      child.stdin.write('count\n');
      assert.equal((await lines.next()).value,expected);
    };
    browser=await chromium.launch({channel:process.env.DATAFORGE_CHROME_CHANNEL||'chrome'});
    const page=await browser.newPage({viewport:{width:390,height:820},colorScheme:'dark'});
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    let accept=false;
    page.on('dialog',d=>accept?d.accept():d.dismiss());
    page.setDefaultTimeout(9000);
    await page.goto(base);
    await page.fill('#username','admin-test');
    await page.fill('#password',password);
    await page.click('#login-submit');
    await page.waitForSelector('.overview');
    await page.goto(base+'/#report/compare/'+'a'.repeat(16));
    await page.click('.report-menu summary');
    await page.click('[data-action=check-report]');
    await page.check('#check-endpoints');
    await page.click('#report-check [type=submit]');
    await page.click('#start-rollout');
    const next=action=>page.click('[data-rollout='+action+']');
    const stage=s=>page.waitForSelector('#private-rollout [data-stage='+s+']');
    await next('shadow');
    await calls('0 0');
    accept=true;
    await next('shadow');
    await stage('review');
    await calls('1 1');
    await next('approve');
    await stage('canary');
    assert.equal(await page.locator('[data-rollout=promote]').count(),0);
    await page.click('#close-dialog');
    await page.goto(base+'/#models');
    await page.click('[data-action=private-rollout]');
    await stage('canary');
    const send=async id=>{
      await page.fill('#private-rollout textarea','local sample');
      const response=page.waitForResponse(r=>r.url().endsWith('/models/rollout')&&r.request().postDataJSON().action==='send');
      await next('send');
      const result=await (await response).json();
      assert.equal(result.served,id);
      await page.waitForSelector('[data-revision="'+result.revision+'"]');
    };
    for(let i=1;i<=20;i++)await send(i===20?'b':'a');
    await calls('20 2');
    await next('promote');
    await stage('promoted');
    await send('b');
    await next('rollback');
    await stage('rolled_back');
    await send('a');
    await calls('21 3');
    const overflow=await page.locator('#dialog').evaluate(e=>e.scrollWidth<=e.clientWidth?[]:
      [e.scrollWidth,e.clientWidth,...[...e.querySelectorAll('*')].filter(el=>el.scrollWidth>el.clientWidth+1||el.getBoundingClientRect().right>e.getBoundingClientRect().right+1).map(el=>[el.tagName,el.className,el.scrollWidth,el.clientWidth])]);
    assert.deepEqual(overflow,[]);
    assert.deepEqual(errors,[]);
    console.log('PASS private shadow, dismissed consent, canary, promotion, rollback, dark mobile and exact request counts');
  }finally{
    child.stdin.end();
    await browser?.close();
    assert.equal(await exited,0);
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
