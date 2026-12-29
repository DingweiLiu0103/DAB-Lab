'use strict';

// A newly named Docker project only. No external workflow, production data or model connection.
const assert=require('node:assert/strict');
const {randomUUID}=require('node:crypto');
const {createServer}=require('node:net');
const {execFileSync}=require('node:child_process');
const {join}=require('node:path');
const {chromium}=require('playwright');

// Upgrade checks always cover both the standalone batch UI and the native console.
if(process.argv.includes('--upgrade')){
  for(const enabled of ['0','1']){
    execFileSync(process.execPath,[__filename],{
      env:{...process.env,DATAFORGE_TEST_DOLPHIN:enabled,DATAFORGE_TEST_SCHEDULE:enabled},
      stdio:'inherit',windowsHide:true
    });
  }
  return;
}

async function freePort(){
  const server=createServer();
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const {port}=server.address();
  await new Promise(resolve=>server.close(resolve));
  return String(port);
}

async function studio(page,config,shot){
  const tab=key=>page.locator('[data-studio="'+key+'"]').click();
  const frame=page.frameLocator('#etl iframe');
  const choose=text=>frame.getByText(text,{exact:true}).first().click();
  const confirm=()=>frame.getByText('确定',{exact:true}).last().click();
  const project='/dolphinscheduler/projects/'+config.project+'/';
  const response=(endpoint,method='POST')=>page.waitForResponse(r=>r.request().method()===method&&new URL(r.url()).pathname===project+endpoint);
  const inspect=async (req,action)=>{
    const [res]=await Promise.all([req,action()]);
    assert.equal(res.status(),200);
    const data=await res.json();
    assert.equal(data.code,0);
    return data.data;
  };
  const name='DATAFORGE_studio_'+randomUUID().slice(0,8);
  const orders=frame.locator('tr').filter({hasText:'daily_orders'}).first().locator('.dab-batch');
  await orders.waitFor();
  const projectInfo=page.locator('details.etl-project');
  assert.equal(await projectInfo.count(),1);
  assert.equal(await projectInfo.evaluate(x=>x.open),false);
  const quick=page.locator('#etl-quick-new');
  const picker=page.locator('.etl-binding select');
  await picker.selectOption('orders');
  assert.ok(await quick.evaluate(b=>b.classList.contains('primary')));
  await quick.click();
  assert.equal(await page.inputValue('#etl-flow'),'orders');
  assert.equal(await page.locator('#dialog').isVisible(),false);
  await page.locator('#etl-back').click();
  await page.locator('#etl-workflows').click();
  await orders.waitFor();
  assert.equal(await page.locator('#etl-create').isVisible(),false);
  const primary=page.locator('.etl-switch nav button');
  assert.deepEqual(await primary.allTextContents(),['工作流定义','工作流实例','任务实例','定时管理','工作流关系','数据批次']);
  const iframe=await page.locator('#etl iframe').elementHandle();
  await projectInfo.locator('summary').click();
  assert.ok(await projectInfo.evaluate(x=>x.open));
  await projectInfo.locator('summary').click();
  assert.ok(await iframe.evaluate(node=>node===document.querySelector('#etl iframe')));
  await page.emulateMedia({colorScheme:'dark'});
  for(const [width,height] of [[360,810],[390,810],[1366,768],[1440,900]]){
    await page.setViewportSize({width,height});
    if(width>=1366){
      const top=async node=>(await node.boundingBox()).y;
      assert.ok(Math.abs(await top(picker)-await top(quick))<5);
      assert.ok(await top(page.locator('#etl iframe'))<height/2);
    }
    if(width>=1366)assert.ok(await primary.first().evaluate(b=>b.parentElement.scrollWidth<=b.parentElement.clientWidth+1));
    assert.ok(await page.locator('.etl-console').evaluate(panel=>{
      const frame=panel.querySelector('iframe').getBoundingClientRect();
      return frame.bottom<=panel.getBoundingClientRect().bottom+1;
    }),'the entire canvas must be reachable inside the workspace');
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
    await tab('batch');
    await page.locator('#etl-batches').waitFor();
    await page.locator('#etl-workflows').click();
    assert.ok(await iframe.evaluate(node=>node===document.querySelector('#etl iframe')));
  }
  await page.emulateMedia({colorScheme:'light'});
  await page.setViewportSize({width:1440,height:960});
  const expand=page.locator('#etl-expand');
  await expand.click();
  assert.equal(await expand.getAttribute('aria-pressed'),'true');
  await expand.press('Escape');
  assert.equal(await expand.getAttribute('aria-pressed'),'false');
  await page.locator('#etl-workflows').focus();
  await page.keyboard.press('Tab');
  assert.equal(await page.evaluate(()=>document.activeElement.dataset.studio),'workflow-definition');
  await primary.nth(4).focus();
  await page.keyboard.press('Tab');
  assert.equal(await page.evaluate(()=>document.activeElement.dataset.studio),'batch');
  // A message sent by the parent page must not open a binding.
  await page.evaluate(()=>window.postMessage({type:'dolphin-batch',id:'orders'},location.origin));
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>resolve())));
  assert.equal(await page.locator('#etl-batches').isVisible(),false);
  await shot('studio');
  await choose('daily_orders');
  await frame.locator('.x6-node').first().waitFor();
  await tab('workflow-definition');
  await choose('创建工作流');
  const graph=frame.locator('.x6-graph').first();
  await graph.waitFor();
  const canvas=await frame.locator('.dag-container').first().boundingBox();
  assert.ok(canvas.y<=135 && canvas.width>=1100 && canvas.height>=810,JSON.stringify(canvas));
  const filter=frame.locator('.dab-palette input'),fold=frame.locator('.dab-palette button');
  await filter.fill('seatunnel');
  await frame.locator('.task-item-SEATUNNEL').waitFor();
  assert.equal(await frame.locator('.task-item-SQOOP').isVisible(),false);
  await filter.fill('');
  await frame.locator('.task-item-SEATUNNEL').waitFor({state:'hidden'});
  await fold.click();
  assert.ok((await frame.locator('.dag-container').first().boundingBox()).width>canvas.width);
  await fold.click();
  const zoom=frame.locator('.dab-zoom');
  await zoom.locator('button').last().click();
  await zoom.getByText('120%',{exact:true}).waitFor();
  await zoom.locator('button').first().click();
  await zoom.getByText('100%',{exact:true}).waitFor();
  assert.notEqual(await page.locator('#etl').getAttribute('data-dirty'),'true');
  await choose('数据集成');
  const addNode=async(label,x)=>{
    await frame.locator('.task-item-SEATUNNEL').dragTo(graph,{targetPosition:{x,y:175}});
    const input=frame.getByPlaceholder('请输入名称(必填)');
    await input.fill(label);
    await frame.locator('textarea.inputarea').waitFor({state:'attached'});
    await confirm();
    await input.waitFor({state:'hidden'});
  };
  await addNode('SeaTunnel_A',172);
  await addNode('SeaTunnel_B',470);
  const nodes=graph.locator('.x6-node');
  const a=await nodes.first().locator('[port]').first().boundingBox(),b=await nodes.nth(1).boundingBox();
  await page.mouse.move(a.x+a.width/2,a.y+a.height/2);
  await page.mouse.down();
  await page.mouse.move(b.x+b.width/2,b.y+b.height/2,{steps:15});
  await page.mouse.up();
  await graph.locator('.x6-edge').first().waitFor({state:'attached'});
  await tab('batch');
  await page.locator('#etl-workflows').click();
  assert.equal(await nodes.count(),2);
  const leave=async accept=>{
    const dialog=page.waitForEvent('dialog').then(async d=>{
      if(accept)await d.accept();
      else await d.dismiss();
      return d.type();
    });
    const [type]=await Promise.all([dialog,tab('workflow/instances')]);
    assert.equal(type,'confirm');
  };
  await leave(false);
  await graph.locator('.x6-edge').first().waitFor({state:'attached'});
  assert.equal(await nodes.count(),2);
  await shot('dag');
  await choose('保存');
  await frame.locator('input[placeholder="请输入"]').last().fill(name);
  const flow=await inspect(response('workflow-definition'),confirm);
  await frame.getByText('基本信息',{exact:true}).waitFor({state:'hidden'});
  await tab('workflow/instances');
  await frame.locator('.n-data-table').first().waitFor();
  await tab('workflow-definition');
  const row=frame.locator('tr').filter({hasText:name}).first();
  const action=index=>row.locator('[data-col-key="operation"] .n-button').nth(index).click();
  await action(2);
  await inspect(response('workflow-definition/'+flow.code+'/release'),()=>choose('确认'));
  await row.getByText('上线',{exact:true}).waitFor();
  await action(3);
  await inspect(response('schedules'),confirm);
  await row.locator('[data-col-key="scheduleReleaseState"]').getByText('下线').waitFor();
  await action(1);
  const [instance]=await inspect(response('executors/start-workflow-instance'),confirm);
  await tab('workflow/timings');
  await frame.getByText(name,{exact:true}).first().waitFor();
  for(const key of ['workflow/relation','task/instances','workflow/instances']){
    const ready=response(key==='workflow/relation'?'lineages/list':key.replace('/','-'),'GET');
    await inspect(ready,()=>tab(key));
  }
  const view=page.frames().find(f=>new URL(f.url()).port===String(config.port));
  const deadline=Date.now()+150000;
  for(;;){
    const data=await view.evaluate(async url=>(await (await fetch(url)).json()).data,
      project+'workflow-instances/'+instance);
    assert.equal(data.workflowDefinitionCode,flow.code);
    if(data.state==='SUCCESS')break;
    assert.ok(!['FAILURE','STOP'].includes(data.state)&&Date.now()<deadline,'SeaTunnel state '+data.state);
    await page.waitForTimeout(2000);
  }
  const nodesDone=await view.evaluate(async url=>(await (await fetch(url)).json()).data.taskList
    .map(t=>[t.name,t.state,t.taskType]).sort(),project+'workflow-instances/'+instance+'/tasks');
  assert.deepEqual(nodesDone,[['SeaTunnel_A','SUCCESS','SEATUNNEL'],['SeaTunnel_B','SUCCESS','SEATUNNEL']]);
  await tab('workflow-definition');
  await choose('创建工作流');
  await choose('数据集成');
  await addNode('SeaTunnel_discard',172);
  await leave(true);
  await frame.locator('.n-data-table').first().waitFor();
  await tab('workflow-definition');
  await orders.click();
  console.log('PASS native DAG, save, publish, offline schedule, two SeaTunnel tasks, instances and batch handoff');
}


async function bindOrders(page,native=false){
  const click=sel=>page.locator(sel).first().click();
  await click('#etl-bind');
  const code=await page.locator('#etl-source option').filter({hasText:'orders_with_amount'}).getAttribute('value');
  await page.locator('#etl-source').selectOption(code);
  await page.locator('#etl-output').waitFor();
  assert.match(await page.locator('#etl-output').innerText(),/Calculate amount/);
  await page.fill('#etl-fields','buyer, region, days, units, price, refund_7d, amount');
  await page.fill('#etl-key','days');
  await page.fill('#etl-min','120');
  await page.fill('#etl-max','120');
  assert.equal(await page.isChecked('#etl-native'),false);
  if(native)await page.check('#etl-native');
  if(process.env.DATAFORGE_TEST_SHOTS)await page.screenshot({path:join(process.env.DATAFORGE_TEST_SHOTS,'etl-binding.png')});
  await click('#modal-form [type=submit]');
  await page.locator('#dialog').waitFor({state:'hidden'});
  await page.locator('#etl-flow').waitFor();
  assert.match(await page.locator('#etl-rules').innerText(),/7 列.*Calculate amount/);
  return code;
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
  const click=require('./rail.cjs').clickIn(page);
  const shot=async name=>{
    if(process.env.DATAFORGE_TEST_SHOTS)await page.screenshot({path:join(process.env.DATAFORGE_TEST_SHOTS,'etl-'+name+'.png'),fullPage:true,animations:'disabled'});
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
  assert.equal(!!cfg.studio,process.env.DATAFORGE_TEST_DOLPHIN==='1');
  assert.equal(cfg.workflows[0].id,'orders');
  assert.equal(cfg.runs.length,0);
  if(cfg.studio){
    const blocked='**/dolphinscheduler/ui/assets/**';
    await page.route(blocked,r=>r.abort());
    try{
      await click('[data-nav=etl]');
      await find('#etl-reload-frame').waitFor({timeout:20000});
      await click('[data-studio=batch]');
      await find('#etl-batches').waitFor();
    }finally{
      await page.unroute(blocked);
    }
    await click('#etl-workflows');
    await click('#etl-reload-frame');
    await studio(page,cfg.studio,shot);
  }else{
    await click('[data-nav=etl]');
    await find('#etl-batches').waitFor();
    assert.equal(await find('#etl .etl-switch,#etl iframe').count(),0);
  }
  await find('#etl-empty').waitFor();
  assert.equal(await find('#etl-flow').isVisible(),false);
  assert.deepEqual(calls.filter(x=>['start','retry','cancel','bind','unbind'].includes(x)),[]);
  await shot('empty');
  if(cfg.editable){
    await bindOrders(page);
    assert.equal((await status()).runs.length,0);
    const amountFlow=await page.inputValue('#etl-flow');
    assert.notEqual(amountFlow,'orders');
    await click('#etl-back');
    await click('#etl-manage summary');
    assert.equal(await page.inputValue('#etl-managed'),amountFlow);
    await click('#etl-unbind');
    await confirm();
    assert.equal((await status()).workflows.length,1);
  }
  await click('#etl-new');
  assert.equal(await page.inputValue('#etl-flow'),'orders');
  await click('#etl-check');
  await find('#etl-connection[data-ok=true]').waitFor();
  await find('#etl-date').fill('2026-02-03');
  await click('#etl-start');
  assert.match(await find('#dialog-body').textContent(),/2026-02-03/);
  await click('#close-dialog');
  assert.deepEqual(calls.filter(x=>['start','retry','cancel','training','scenario'].includes(x)),[]);
  await click('#etl-start');
  await confirm();
  await find('.etl-item').first().waitFor();
  await page.reload();
  if(cfg.studio)await click('[data-studio=batch]');
  // Checking a connection while a batch is in progress must not interrupt its polling.
  await click('#etl-new');
  await click('#etl-check');
  await find('#etl-connection[data-ok=true]').waitFor();
  await click('#etl-back');
  await page.waitForRequest(r=>r.method()==='POST' && r.url()===base+'/api/etl' && r.postDataJSON().action==='read');
  await find('#etl-detail[data-state=ready]').waitFor({timeout:100000});
  assert.equal(calls.filter(x=>x==='start').length,1);
  const first=(await status()).runs[0];
  assert.equal(first.rows,120);
  assert.equal(first.columns.length,6);
  assert.equal(first.sha256,'c0e332aa3ece309b2a0148c574f84257444a1477d5d45d681d4902087049af62');
  assert.ok(first.instance>0 && first.task>0 && first.task_instance>0 && first.project>0);
  const checkSearch=async(action,day,group)=>{
    const [response]=await Promise.all([page.waitForResponse(r=>{
      const url=new URL(r.url());
      return url.pathname==='/api/etl'&&r.request().method()==='GET'&&
        url.searchParams.get('day')===day&&url.searchParams.get('group')===group;
    }),action()]);
    assert.ok(response.ok());
  };
  await checkSearch(()=>find('#etl-query-day').fill(first.date),first.date,null);
  await checkSearch(()=>find('#etl-query-group').selectOption('attention'),first.date,'attention');
  await find('#etl-empty').getByText('没有符合筛选条件的批次').waitFor();
  await click('#rail .language-switch');
  await find('#etl-empty').getByText('No matching batches').waitFor();
  assert.equal(await find('#etl-query-group option:checked').textContent(),'Needs attention');
  assert.equal(await find('#etl-query-day').inputValue(),first.date);
  await click('#rail .language-switch');
  await checkSearch(()=>click('#etl-clear'),null,null);
  await find('#etl-detail[data-state=ready]').waitFor();
  assert.equal(calls.filter(x=>x==='start').length,1);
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
  if(cfg.studio)await click('[data-studio=batch]');
  await click('#etl-draft');
  await find('#sc-editor').waitFor();
  await click('#close-dialog');
  await page.setViewportSize({width:360,height:810});
  await page.emulateMedia({colorScheme:'dark'});
  if(await find('#etl-list').isVisible())await click('#etl-list [aria-pressed=true]');
  await find('#etl-to-list').waitFor();
  await fits();
  // Start full-page captures at the document origin so fixed navigation stays in place.
  await page.evaluate(()=>window.scrollTo({top:0,behavior:'instant'}));
  await shot('narrow');
  await click('#etl-preview');
  await fits();
  await click('#close-dialog');
  await click('#etl-new');
  await find('#etl-date').fill('2026-02-03');
  await click('#etl-start');
  await confirm();
  assert.equal((await status()).runs.length,1);
  assert.equal(await find('#etl-list [aria-pressed=true]').getAttribute('data-run'),first.id);
  await click('#etl-new');
  await find('#etl-date').fill('2026-02-04');
  await click('#etl-start');
  await confirm();
  try{await find('#etl-cancel').waitFor({timeout:30000});}
  catch(e){console.error('cancel state', (await status()).runs.map(r=>[r.state,r.remote_state,r.check_error]),await find('#etl-detail').getAttribute('data-state'));throw e;}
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
  return password;
}

async function delivery(page,compose,password){
  const status=()=>page.evaluate(async()=>(await (await fetch('/api/etl')).json()).runs);
  const click=sel=>page.locator(sel).first().click();
  const wait=async test=>{
    for(let i=0;i<75;i++){
      const runs=await status();
      if(test(runs))return runs;
      await page.waitForTimeout(1500);
    }
    throw Error('Failed to receive: '+JSON.stringify((await status()).map(r=>[r.state,r.trigger,r.message])));
  };
  await page.setViewportSize({width:1440,height:940});
  const frame=page.frameLocator('#etl iframe');
  const row=frame.locator('tr').filter({hasText:'orders_with_amount'}).first();
  const selected=page.locator('#etl-list [aria-pressed=true]');
  const before=await status();
  assert.equal(before.length,2);
  const iframe=await page.locator('#etl iframe').elementHandle();
  await bindOrders(page,true);
  const amountFlow=await page.inputValue('#etl-flow');
  assert.ok(await iframe.evaluate(node=>node===document.querySelector('#etl iframe')));
  await click('#etl-workflows');
  await page.locator('.etl-binding select').selectOption(amountFlow);
  assert.ok(await page.locator('#etl-quick-records').evaluate(b=>b.classList.contains('primary')));
  await row.locator('.dab-batch').click();
  await page.locator('#etl-empty').waitFor();
  assert.equal(await page.locator('#etl-list [data-run]').count(),0);
  assert.equal(await page.locator('#etl-detail').textContent(),'');
  await click('#etl-all');
  await page.locator('#etl-list [data-run]').nth(1).waitFor();
  assert.equal(await selected.getAttribute('data-run'),before[0].id);
  await click('#etl-workflows');
  await row.locator('.dab-batch').click();
  await page.locator('#etl-empty').waitFor();
  assert.equal((await status()).length,before.length);
  await click('#etl-new');
  assert.equal(await page.inputValue('#etl-flow'),amountFlow);
  await page.fill('#etl-date','2026-02-12');
  await click('#etl-start');
  await click('#modal-form [type=submit]');
  await page.locator('#dialog').waitFor({state:'hidden'});
  const base=new URL(page.url()).origin;
  await page.goto('about:blank');
  compose('restart','web');
  compose('up','-d','--wait','--wait-timeout','120');
  // The Web server deliberately keeps login sessions in memory.
  await page.goto(base);
  await page.fill('#username','etl-test');
  await page.fill('#password',password);
  await click('#login-submit');
  await require('./rail.cjs').clickIn(page)('[data-nav=etl]');
  await click('[data-studio=batch]');
  const [multi]=await wait(runs=>runs[0]?.state==='ready');
  assert.equal(multi.rows,120);
  assert.equal(multi.columns.length,7);
  assert.equal(multi.receipts.length,2);
  assert.equal(multi.sha256.slice(0,12),'9503c26f03d1');
  await page.locator('#etl-detail[data-state=ready]').waitFor();
  assert.match(await page.locator('#etl-detail h2').innerText(),/orders_with_amount/);
  assert.equal(await selected.getAttribute('data-run'),multi.id);
  assert.equal(await page.locator('#etl-detail > .etl-columns code').count(),6);
  await click('#etl-detail .etl-more-columns summary');
  assert.equal(await page.locator('.etl-more-columns code').innerText(),'amount');
  await click('#etl-detail .etl-receipt summary');
  const path='/dolphinscheduler/projects/'+multi.project+'/workflow-instances/'+multi.instance;
  const [instance,tasks]=await Promise.all([
    ...[path,path+'/tasks'].map(endpoint=>page.waitForResponse(r=>
      r.request().method()==='GET'&&new URL(r.url()).pathname===endpoint)),
    click('#etl-view-instance')
  ]);
  for(const result of [instance,tasks]){
    assert.equal(result.status(),200);
    assert.equal((await result.json()).code,0);
  }
  await page.locator('.etl-trace').filter({hasText:'已核对工作流与版本'}).waitFor();
  await click('#etl-return-batch');
  assert.equal(await selected.getAttribute('data-run'),multi.id);
  assert.ok(await page.locator('#etl-detail .etl-receipt[open]').isVisible());
  assert.ok(await page.locator('.etl-more-columns[open]').isVisible());
  assert.equal(await page.evaluate(()=>document.activeElement.id),'etl-view-instance');
  await click('#etl-workflows');
  await click('[data-studio=workflow-definition]');
  const buttons=row.locator('[data-col-key="operation"] .n-button');
  await row.locator('.dab-native').waitFor();
  await buttons.nth(3).waitFor();
  assert.equal(await buttons.nth(2).isVisible(),false);
  await buttons.nth(1).click();
  await frame.getByText('确定',{exact:true}).last().click();
  await click('[data-studio=batch]');
  const [native]=await wait(runs=>runs[0]?.native&&runs[0].state==='ready');
  assert.equal(native.trigger,'manual');
  assert.equal(native.sha256,multi.sha256);
  assert.equal(await selected.getAttribute('data-run'),multi.id);
  await click('#etl-latest');
  await page.locator('#etl-list [aria-pressed=true][data-run="'+native.id+'"]').waitFor();
  await page.locator('#etl-detail[data-state=ready]').waitFor();
  assert.equal((await status()).length,4);
  console.log('PASS multi-node file transfer, background receipt after Web restart, native UI trigger and 7-column snapshot');
}

function verifyReceipts(compose){
  compose('exec','-T','web','python','-c',`
import hashlib
from contextlib import closing
from pathlib import Path
from dataforge import etl
from dataforge.scenarios import workshop, tables
from dataforge.training import queue
training=queue.configured()
assert not Path('/opt/dataforge/provision/etl-demo').exists()
bridge=etl.configured(training)
runs=bridge.status()['runs']
stop, ready=runs[-2:]
for r in runs[:-2]:
    assert bridge.client.inspect(r)==(r['instance'],'SUCCESS')
    stored=etl.ledger.load(r['id'])
    assert bridge.client.successful_task_id(stored)==r['task_instance']
    assert len(r['receipts'])==2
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

// Run only after the browser closes in this disposable Compose project.
function scheduledDelivery(compose){
  compose('exec','-T','web','python','-c',`
import json
import time
from datetime import datetime,timedelta,timezone
from urllib.parse import urlencode
from urllib.request import Request,urlopen
from dataforge import etl

b=etl.configured(None)
c=b.client

def post(route,**data):
    req=Request(f'{c.url.geturl()}/projects/{c.project}/'+route,data=urlencode(data).encode(),headers={'token':c.token})
    with urlopen(req,timeout=8) as response:
        result=json.load(response)
    assert result.get('code')==0, 'schedule failed'
    return result['data']

flow=next(f for f in b.flows if f.get('native'))
def at(offset):
    return (datetime.now(timezone(timedelta(hours=8)))+timedelta(seconds=offset)).strftime('%Y-%m-%d %H:%M:%S')
assert c.url.geturl()=='http://dolphin:12345/dolphinscheduler' and flow['name']=='orders_with_amount'
payload=dict(timezoneId='Asia/Shanghai',startTime=at(1),endTime=at(75),crontab='0/30 * * * * ? *')
sid=post('schedules',workflowDefinitionCode=flow['code'],schedule=json.dumps(payload),warningType='NONE',failureStrategy='END',tenantCode='default',workerGroup='default')['id']

try:
    post(f'schedules/{sid}/online')
    for _ in range(45):
        time.sleep(2)
        runs=b.status()['runs']
        scheduled=[r for r in runs if r.get('trigger')=='schedule']
        if len(scheduled)>=2:
            break
finally:
    post(f'schedules/{sid}/offline')
assert len({r['instance'] for r in scheduled})>=2
for r in scheduled:
    same=[other for other in runs if other['workflow']==r['workflow'] and other['date']==r['date']]
    assert sum(item['state']!='conflict' for item in same)==1
    if r['state']=='conflict':
        assert 'sha256' not in r and r['conflict'] in {item['id'] for item in same}
`);
  console.log('PASS two scheduled deliveries, per-day deduplication and schedule shutdown');
}

async function main(){
  const port=await freePort();
  const project='dab-etl-test-'+randomUUID().slice(0,10);
  const cmd=['compose','-p',project,'-f','compose.yaml','-f','compose.training.yaml','-f','compose.etl-demo.yaml'];
  const uiPort=await freePort();
  if(process.env.DATAFORGE_TEST_DOLPHIN==='1')cmd.push('-f','compose.dolphin.yaml');
  const compose=(...args)=>execFileSync('docker',[...cmd,...args],{encoding:'utf8',windowsHide:true,
    env:{...process.env,DATAFORGE_PORT:port,DATAFORGE_DOLPHIN_UI_PORT:uiPort,DATAFORGE_TRAINING_ORIGIN:'',DATAFORGE_PLATFORM_ORIGIN:''},stdio:['ignore','pipe','inherit']});
  let browser;
  try{
    compose('up','-d','--build','--wait','--wait-timeout','180');
    browser=await chromium.launch({channel:process.env.DATAFORGE_CHROME_CHANNEL});
    const page=await browser.newPage({viewport:{width:1440,height:960}});
    const password=await exercise(page,'http://127.0.0.1:'+port,compose('exec','-T','web','cat','/var/lib/dab/setup-code.txt'));
    if(process.env.DATAFORGE_TEST_DOLPHIN==='1')await delivery(page,compose,password);
    await page.close();
    compose('stop','web','dolphin');
    compose('up','-d','--wait','--wait-timeout','180');
    verifyReceipts(compose);
    if(process.env.DATAFORGE_TEST_DOLPHIN==='1'&&process.env.DATAFORGE_TEST_SCHEDULE==='1')scheduledDelivery(compose);
    console.log('PASS service restart, matched SUCCESS/STOP, training digest and local SQL on 30 buyers with E total 1,000');
  }finally{
    await browser?.close();
    compose('down','--volumes','--rmi','local','--timeout','30');
  }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
