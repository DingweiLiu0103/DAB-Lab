'use strict';

// A newly named Docker project only. No external workflow, production data or model connection.
const assert=require('node:assert/strict');
const {randomUUID}=require('node:crypto');
const {createServer}=require('node:net');
const {execFileSync}=require('node:child_process');
const {join}=require('node:path');
const {chromium}=require('playwright');

async function freePort(){
  const server=createServer();
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const {port}=server.address();
  await new Promise(resolve=>server.close(resolve));
  return String(port);
}

async function exercise(page,base,code){
  const errors=[];
  const calls=[];
  page.on('pageerror',error=>errors.push(error.message));
  page.on('request',r=>{
    if(r.method()==='POST'&&r.url()===base+'/api/etl')calls.push(r.postDataJSON().action);
  });
  page.setDefaultTimeout(14000);
  const find=selector=>page.locator(selector);
  const click=selector=>find(selector).first().click();
  const shot=async name=>{
    if(process.env.DAB_TEST_SHOTS)await page.screenshot({path:join(process.env.DAB_TEST_SHOTS,'etl-'+name+'.png'),fullPage:true,animations:'disabled'});
  };
  const fits=async()=>assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
  const confirm=async()=>{await click('#modal-form [type=submit]');await find('#dialog').waitFor({state:'hidden'});};
  const status=async()=>{
    const [code,obj]=await page.evaluate(async()=>{
      const response=await fetch('/api/etl');
      return [response.status,await response.json()];
    });
    assert.equal(code,200);
    assert.doesNotMatch(JSON.stringify(obj),/jdbc:|token|rawScript|\/exchange|orders_reader|:12345/);
    return obj;
  };
  await page.goto(base);
  const password=randomUUID();
  await find('#code').waitFor();
  assert.match(await find('#initial small').innerText(),/docker compose -p 项目名 exec -T web/);
  await page.fill('#username','etl-test');
  await page.fill('#code',code.trim());
  await page.fill('#password',password);
  await page.fill('#confirm',password);
  await click('#login-submit');
  await find('#workspace-nav [data-nav=home]').waitFor({state:'attached'});
  if(await find('#guide-skip').isVisible())await click('#guide-skip');
  const cfg=await status();
  assert.ok(cfg.enabled && cfg.training);
  assert.equal(cfg.workflows[0].id,'orders');
  assert.equal(cfg.runs.length,0);
  await click('[data-nav=etl]');
  await find('#etl-flow').waitFor();
  await shot('empty');
  await click('#etl-check');
  await find('#etl-connection[data-ok=true]').waitFor();
  await find('#etl-date').fill('2026-02-03');
  await click('#etl-start');
  assert.match(await find('#dialog-body').textContent(),/2026-02-03/);
  await click('#close-dialog');
  assert.equal(calls.includes('start'),false);
  await click('#etl-start');
  await confirm();
  await find('.etl-item').first().waitFor();
  await page.reload();
  // Checking a connection while a batch is in progress must not interrupt its polling.
  await click('#etl-check');
  await find('#etl-connection[data-ok=true]').waitFor();
  await page.waitForRequest(r=>r.method()==='POST' && r.url()===base+'/api/etl' && r.postDataJSON().action==='refresh');
  await find('#etl-detail[data-state=ready]').waitFor({timeout:100000});
  assert.equal(calls.filter(x=>x==='start').length,1);
  const first=(await status()).runs[0];
  assert.equal(first.rows,120);
  assert.equal(first.columns.length,6);
  assert.equal(first.sha256,'c0e332aa3ece309b2a0148c574f84257444a1477d5d45d681d4902087049af62');
  assert.ok(first.instance>0 && first.task>0 && first.task_instance>0 && first.project>0);
  await fits();
  await shot('received');
  await click('#etl-preview');
  await find('#dialog tbody tr').first().waitFor();
  assert.equal(await find('#dialog tbody tr').count(),5);
  assert.match(await find('#dialog tbody tr').first().textContent(),/C00/);
  await click('#close-dialog');
  assert.equal(await page.evaluate(()=>document.activeElement.id),'etl-preview');
  await click('#etl-training');
  await confirm();
  await find('#etl-workbench').waitFor();
  await click('#etl-scenario');
  await confirm();
  await find('#etl-draft').waitFor();
  const data=await status();
  assert.equal(data.runs.length,1);
  const {dataset_id,scenario_id}=data.runs[0];
  assert.ok(dataset_id && scenario_id);
  await click('#etl-workbench');
  await page.waitForFunction(id=>document.querySelector('#wb-source')?.value===id,dataset_id);
  await click('#wb-inspect');
  await page.waitForFunction(()=>document.querySelector('#wb-analysis')?.textContent.includes('120'));
  await click('[data-nav=etl]');
  await click('#etl-draft');
  await find('#sc-editor').waitFor();
  await click('#close-dialog');
  await page.setViewportSize({width:360,height:810});
  await page.emulateMedia({colorScheme:'dark'});
  await fits();
  await shot('narrow');
  await click('#etl-preview');
  await fits();
  await click('#close-dialog');
  await find('#etl-date').fill('2026-02-03');
  await click('#etl-start');
  await confirm();
  assert.equal((await status()).runs.length,1);
  await find('#etl-date').fill('2026-02-04');
  await click('#etl-start');
  await confirm();
  await find('#etl-cancel').waitFor({timeout:30000});
  await click('#etl-cancel');
  await confirm();
  await find('#etl-detail:is([data-state=cancelled],[data-state=discarded],[data-state=failed])').waitFor({timeout:90000});
  const after=await status();
  assert.equal(after.runs.length,2);
  assert.equal(after.runs[0].state,'cancelled');
  assert.equal(after.runs[0].remote_state,'STOP');
  assert.equal(after.runs[1].remote_state,'SUCCESS');
  assert.equal(after.runs[0].sha256,undefined);
  assert.equal(after.runs[1].instance,first.instance);
  assert.deepEqual(errors,[]);
  console.log('PASS DolphinScheduler + SeaTunnel, 120 rows, 6 columns, reload, idempotency, preview, training, draft, dark mobile and stop');
}

function verifyReceipts(compose){
  compose('exec','-T','web','python','-c',`
import hashlib
from contextlib import closing
from pathlib import Path
from dab import etl
from dab.scenarios import workshop, tables
from dab.training import queue
training=queue.configured()
assert not Path('/opt/dab/provision/etl-demo').exists()
bridge=etl.configured(training)
stop, ready=bridge.status()['runs']
assert stop['state']=='cancelled' and ready['state']=='ready'
assert bridge.client.inspect(ready)==(ready['instance'],'SUCCESS')
assert bridge.client.inspect(stop)==(stop['instance'],'STOP')
assert bridge.client.successful_task_id(ready)==ready['task_instance']
draft=workshop.get(ready['scenario_id'])
assert not draft['tasks'] and not draft['share_examples']
with closing(tables.Reference(draft['table'])) as table:
    assert table.value("SELECT count(DISTINCT buyer) FROM records")==30
    assert table.value("SELECT sum(units*price) FROM records WHERE region='E'")==1000
with training.open() as db:
    rows=db.execute("SELECT id,owner,data FROM datasets").fetchall()
    assert len(rows)==1 and rows[0]['owner']=='' and rows[0]['id']==ready['dataset_id']
    assert hashlib.sha256(rows[0]['data']).hexdigest()==ready['sha256']
`);
}

async function main(){
  const port=await freePort();
  const project='dab-etl-test-'+randomUUID().slice(0,10);
  const cmd=['compose','-p',project,'-f','compose.yaml','-f','compose.training.yaml','-f','compose.etl-demo.yaml'];
  const compose=(...args)=>execFileSync('docker',[...cmd,...args],{encoding:'utf8',windowsHide:true,
    env:{...process.env,DAB_PORT:port,DAB_TRAINING_ORIGIN:'',DAB_PLATFORM_ORIGIN:''},stdio:['ignore','pipe','inherit']});
  let browser;
  try{
    compose('up','-d','--build','--wait','--wait-timeout','180');
    browser=await chromium.launch({channel:process.env.DAB_CHROME_CHANNEL});
    const page=await browser.newPage({viewport:{width:1440,height:960}});
    await exercise(page,'http://127.0.0.1:'+port,compose('exec','-T','web','cat','/var/lib/dab/setup-code.txt'));
    await page.close();
    compose('stop','web','dolphin');
    compose('up','-d','--wait','--wait-timeout','180');
    verifyReceipts(compose);
    console.log('PASS service restart, matched SUCCESS/STOP, training digest and local SQL on 30 buyers with E total 1,000');
  }finally{
    await browser?.close();
    compose('down','--volumes','--rmi','local','--timeout','30');
  }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
