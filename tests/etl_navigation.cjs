'use strict';
const assert=require('node:assert/strict');

// Intercept all batch requests. Only explicit confirmations simulate a lost POST.
module.exports=async function batchNavigation(page,base){
  const flows=['daily_orders','orders_with_amount_for_regional_sales_reconciliation_export'].map((name,n)=>({
    id:'flow-'+n,code:String(40+n),name,version:2,min_rows:1,max_rows:120,
    columns:n?['buyer','region','days','units','price','refund_7d','amount']:['buyer','units']
  }));
  const runs=flows.map((f,i)=>({
    id:String(i+1).repeat(32),workflow:f.id,name:f.name,date:'2026-02-03',version:2,
    instance:100+i,state:'ready',rows:120,columns:f.columns,actor:'test',task:'amount',
    task_version:1,created_at:'2026-02-03T12:00:00Z',attempt:1,sha256:'a'.repeat(64)
  }));
  const requests=[],url=base+'/api/etl**';
  const older=Array.from({length:39},(_,i)=>({
    ...runs[1],id:(i+3).toString(16).padStart(32,'0'),instance:102+i,
    date:new Date(Date.UTC(2026,1,2-i)).toISOString().slice(0,10)
  }));
  let rows=[...runs,...older],fail=false;
  const release=Promise.withResolvers();
  const writes=[];
  let delayed=null;
  await page.route(url,async route=>{
    const req=route.request(),params=new URL(req.url()).searchParams;
    if(req.method()==='POST'){
      writes.push(req.postDataJSON());
      return route.abort('internetdisconnected');
    }
    requests.push({method:req.method(),...Object.fromEntries(params)});
    if(delayed)await delayed.promise;
    const id=params.get('workflow');
    const offset=Number(params.get('offset')),day=params.get('day'),group=params.get('group');
    if(fail){fail=false;return route.abort('internetdisconnected');}
    if(id===flows[0].id){
      await release.promise;
    }
    const matches=rows.filter(r=>(!id||r.workflow===id)&&(!day||r.date===day)&&
      (!group||group==='ready'&&r.state==='ready'));
    return route.fulfill({json:{enabled:true,training:true,workflows:flows,more:matches.length>offset+20,offset,
      runs:matches.slice(offset,offset+20)}});
  });
  const el=id=>page.locator('#etl-'+id);
  const desktop=page.viewportSize();
  const language=page.locator('#rail .language-switch');
  try{
    await require('./rail.cjs').clickIn(page)('[data-nav=etl]');
    await el('detail').waitFor();
    await page.setViewportSize({width:360,height:810});
    const first=el('list').locator('[data-run]').first();
    await first.click();
    assert.equal(await el('list').isVisible(),false);
    await el('to-list').click();
    assert.ok(await first.evaluate(n=>document.activeElement===n));
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
    await page.setViewportSize(desktop);
    await el('detail').waitFor();
    // A workspace refresh failure cannot destroy the embedded editor.
    const frame=await page.evaluateHandle(()=>{
      const root=document.querySelector('#etl');
      root.dataset.dirty='true';
      const child=document.createElement('iframe');
      root.append(child);
      return child;
    });
    await page.route(base+'/api/workspace',r=>r.abort('internetdisconnected'));
    try{
      await page.evaluate(()=>refresh());
      await page.locator('#sync-state.error').waitFor({state:'attached'});
      assert.ok(await frame.evaluate(node=>node.isConnected&&node.parentNode.dataset.dirty==='true'));
    }finally{
      await page.unroute(base+'/api/workspace');
      await frame.evaluate(node=>{if(node.parentNode)delete node.parentNode.dataset.dirty;node.remove();});
      await page.evaluate(()=>refresh());
    }
    await el('new').click();
    await el('flow').selectOption(flows[1].id);
    await el('date').fill('2026-02-04');
    await el('start').click();
    await page.locator('#close-dialog').click();
    await el('back').click();
    assert.equal(await el('detail').locator('h2').textContent(),flows[0].name);
    await el('next').click();
    await page.getByText('第 2 页',{exact:true}).waitFor();
    fail=true;
    await el('filter').selectOption(flows[1].id);
    await el('error').waitFor();
    await el('reload').click();
    await el('detail').waitFor();
    assert.equal(requests.at(-1).offset,'0');
    const pending=page.waitForRequest(r=>new URL(r.url()).searchParams.get('workflow')===flows[0].id);
    await el('filter').selectOption(flows[0].id);
    await pending;
    await el('filter').selectOption(flows[1].id);
    await el('detail').getByText(flows[1].name,{exact:true}).waitFor();
    const late=page.waitForResponse(r=>new URL(r.url()).searchParams.get('workflow')===flows[0].id);
    release.resolve();
    await (await late).finished();
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    assert.equal(await el('detail').locator('h2').textContent(),flows[1].name);
    const scoped={method:'GET',workflow:flows[1].id,version:'2',offset:'0'};
    assert.deepEqual(requests.at(-1),scoped);
    // A failed search and its retry must carry exactly the same three filters.
    await el('query-day').fill('2026-02-03');
    await el('list').locator('[data-run]:only-child').waitFor();
    fail=true;
    await el('query-group').selectOption('ready');
    await el('error').waitFor();
    await el('reload').click();
    await el('preview').waitFor();
    const query={...scoped,day:'2026-02-03',group:'ready'};
    assert.deepEqual(requests.slice(-2),[query,query]);
    await el('new').click();
    await el('date').fill('2026-02-04');
    await el('back').click();
    assert.equal(await el('query-day').inputValue(),query.day);
    const more=el('detail').locator('.etl-more-columns');
    assert.equal(await el('detail').locator('.etl-columns code:visible').count(),6);
    await more.locator('summary').click();
    await more.getByText('amount',{exact:true}).waitFor();
    const priorFields=await more.elementHandle();
    await el('reload').click();
    await priorFields.waitForElementState('hidden');
    await more.getByText('amount',{exact:true}).waitFor();
    assert.equal(await el('detail').locator('.etl-receipt').evaluate(n=>n.open),false);
    // A refreshed search must not reinsert a selected record outside the result.
    const history=rows;
    rows=[];
    await el('reload').click();
    await el('empty').getByText('没有符合筛选条件的批次').waitFor();
    assert.equal(await el('detail').textContent(),'');
    rows=history;
    // Open the last item of page two in English dark mode and return without a network read.
    await el('query-day').fill('');
    await el('next').click();
    await page.getByText('第 2 页',{exact:true}).waitFor();
    assert.deepEqual(requests.at(-1),{...scoped,group:'ready',offset:'20'});
    await language.click();
    assert.equal(await el('clear').innerText(),'Clear filters');
    assert.equal(await el('query-group').locator('option[value=attention]').textContent(),'Needs attention');
    await page.emulateMedia({colorScheme:'dark'});
    await page.setViewportSize({width:390,height:844});
    const last=el('list').locator('[data-run="'+older.at(-1).id+'"]');
    const scroll=await el('list').evaluate(n=>{n.scrollTop=n.scrollHeight;return n.scrollTop;});
    assert.ok(scroll>0);
    const reads=requests.length;
    await last.click();
    await el('detail').waitFor();
    assert.equal(await el('list').isVisible(),false);
    assert.equal((await el('to-list').innerText()).trim(),'Back to batches');
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
    await el('to-list').click();
    assert.ok(await last.evaluate(n=>document.activeElement===n));
    assert.equal(await el('list').evaluate(n=>n.scrollTop),scroll);
    assert.equal(await el('filter').inputValue(),flows[1].id);
    assert.equal(await el('query-group').inputValue(),'ready');
    assert.equal(requests.length,reads);
    await page.setViewportSize(desktop);
    await page.emulateMedia({colorScheme:'light'});
    await language.click();
    await page.getByText('第 2 页',{exact:true}).waitFor();
    await el('query-day').fill('2026-02-03');
    await el('list').locator('[data-run]:only-child').waitFor();
    await el('query-group').selectOption('attention');
    await el('empty').getByText('没有符合筛选条件的批次').waitFor();
    assert.deepEqual(requests.at(-1),{...query,group:'attention'});
    assert.equal(await el('detail').textContent(),'');
    await el('clear').click();
    await el('preview').waitFor();
    assert.deepEqual(requests.at(-1),{method:'GET',offset:'0'});
    assert.equal(await el('filter').inputValue(),'');
    assert.equal(await el('query-day').inputValue(),'');
    assert.equal(await el('query-group').inputValue(),'');
    rows=[runs[0]];
    await el('filter').selectOption(flows[1].id);
    await el('empty').waitFor();
    assert.equal(await el('detail').textContent(),'');
    await el('all').click();
    await el('detail').waitFor();
    assert.equal(await el('detail').locator('h2').textContent(),flows[0].name);
    rows=[{...runs[0],instance:null,state:'unknown',suspended:true,message:'请核对实例'}];
    await el('reload').click();
    await el('instance').fill('125');
    const prior=await el('instance').elementHandle();
    await el('reload').click();
    await prior.waitForElementState('hidden');
    await el('instance').waitFor();
    assert.equal(await el('instance').inputValue(),'125');
    rows=[{...runs[0],state:'failed',historical:true,message:'历史运行失败'}];
    await el('reload').click();
    await el('detail').getByText(/历史绑定/).waitFor();
    assert.equal(await el('retry').count(),0);
    rows=[runs[0]];
    await el('filter').selectOption(flows[0].id);
    await el('preview').waitFor();
    flows[0].columns=['buyer','total'];
    rows=[];
    await el('reload').click();
    await el('empty').waitFor();
    assert.match(await el('error').textContent(),/绑定已变化/);
    assert.deepEqual(writes,[]);
    rows=[...runs,...older];
    await el('all').click();
    await el('preview').waitFor();
    // A partial date cannot silently change the scope used for an action.
    await el('query-day').evaluate(n=>n.setCustomValidity('Incomplete date'));
    const count=requests.length;
    await el('filter').selectOption(flows[1].id);
    await el('query-group').selectOption('ready');
    assert.equal(await el('filter').inputValue(),'');
    assert.equal(await el('query-group').inputValue(),'');
    await el('reload').click();
    await el('next').click();
    await el('query-day').evaluate(n=>n.setCustomValidity(''));
    assert.equal(requests.length,count);

    // An outstanding list request must not switch the draft to the first binding.
    for(const selected of [flows[1],flows[0]]){
      delayed=Promise.withResolvers();
      const refresh=page.waitForRequest(r=>r.url().startsWith(base+'/api/etl?'));
      await el('reload').click();
      await refresh;
      await el('new').click();
      await el('flow').selectOption(selected.id);
      await el('date').fill('2026-03-04');
      flows[0].version++;
      delayed.resolve();
      delayed=null;
      await el('flow').locator('option').filter({hasText:'v'+flows[0].version}).waitFor({state:'attached'});
      const changed=selected===flows[0];
      assert.equal(await el('flow').inputValue(),changed?'':selected.id);
      assert.equal(await el('start').isDisabled(),changed);
      assert.equal(await el('date').inputValue(),'2026-03-04');
      await el('back').click();
    }
    await el('query-group').selectOption('ready');
    await el('clear').waitFor();
    await el('new').click();
    await el('flow').selectOption(flows[1].id);
    await el('date').fill('2026-03-04');
    assert.deepEqual(writes,[]);
    // Intercept the only explicit writes. Recovery must query the attempted day.
    rows=[{...runs[1],date:'2026-03-04',state:'failed',message:'失败'}];
    const lookup={method:'GET',workflow:flows[1].id,version:'2',day:'2026-03-04',offset:'0'};
    for(const action of ['start','retry']){
      const priorCount=requests.length;
      await el(action).click();
      await page.locator('#modal-form [type=submit]').click();
      await page.locator('#dialog').waitFor({state:'hidden'});
      await el('error').waitFor();
      assert.deepEqual(requests.slice(priorCount),[lookup]);
      assert.equal(await el('query-group').inputValue(),'');
      assert.equal(await el('query-day').inputValue(),lookup.day);
      assert.equal(await el('filter').inputValue(),lookup.workflow);
    }
    assert.deepEqual(writes.map(w=>w.action),['start','retry']);
  }finally{
    delayed?.resolve();
    release.resolve();
    await page.setViewportSize(desktop);
    await page.emulateMedia({colorScheme:'light'});
    if(await page.locator('html').getAttribute('lang')==='en')await language.click();
    await page.locator('[data-nav=home]').click();
    await page.unroute(url);
  }
  console.log('PASS batch search, draft continuity, narrow-screen return and read-only recovery after lost confirmations');
};
