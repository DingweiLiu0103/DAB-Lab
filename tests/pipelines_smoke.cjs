'use strict';
const {spawn}=require('node:child_process');
const {createInterface}=require('node:readline');
const {randomUUID}=require('node:crypto');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');

const fixture=`
import os,sys,tempfile,threading
mode=os.environ.get('DATAFORGE_TEST_PIPELINE_CPU')
cpu=mode in ('1','reject','expire')
for key in tuple(os.environ):
    if key.startswith(('DATAFORGE_', 'DAB_')): del os.environ[key]
with tempfile.TemporaryDirectory() as folder:
    os.environ.update(DATAFORGE_DATA_DIR=folder)
    from tests.test_pipelines import Pipeline
    from dataforge import storage
    from dataforge.web.server import Server,Handler
    test=Pipeline()
    try:
        test.setUp()
        overlap=test.external_buyers('C07') if not cpu else '-'
        if cpu:
            test.to_evaluation()
        elif mode=='train-expire':
            test.ready_to_train()
        if mode=='reject':
            storage.model_key=lambda model: None
        if mode=='1':
            test.step(egress=True,billing=True)
            (exp,)=storage.all_of('experiments')
            storage.patch('experiments',exp['id'],dict(status='interrupted'))
            assert test.step('refresh')['state']=='interrupted'
        os.environ['DATAFORGE_TRAINING_DIR']=str(test.q.path.parent)
        with Server(('127.0.0.1',0),Handler) as app:
            app.accounts.reset('admin',sys.stdin.readline().strip())
            if mode=='train-expire':
                resolve=app.training._resolve
                def expire_training_session(*args,**kwargs):
                    result=resolve(*args,**kwargs)
                    app.training._resolve=resolve
                    with app.accounts.lock:
                        app.accounts.sessions.clear()
                    return result
                app.training._resolve=expire_training_session
            if mode=='expire':
                save=storage.save_trials_batch
                def expire(*args,**kwargs):
                    with app.accounts.lock:
                        app.accounts.sessions.clear()
                    return save(*args,**kwargs)
                storage.save_trials_batch=expire
            threading.Thread(target=app.serve_forever,daemon=True).start()
            print(app.server_port,test.test,overlap,flush=True)
            sys.stdin.readline()
            app.shutdown()
            if mode=='1':
                (original,)=storage.all_of('experiments')
                assert original['id']==exp['id'] and original['status']=='interrupted'
            else:
                assert not storage.all_of('experiments')
                if mode=='expire':
                    test.assert_rejected(test.current)
                if mode=='train-expire':
                    with test.q.open() as db:
                        assert db.execute('SELECT count(*) FROM jobs').fetchone()[0]==1
                        assert db.execute('SELECT count(*) FROM submissions').fetchone()[0]==1
                        assert db.execute('SELECT count(*) FROM datasets').fetchone()[0]==2
                        assert not db.execute('SELECT 1 FROM previews').fetchone()
    finally:
        test.doCleanups()
`;
(async()=>{
  const proc=spawn(process.env.PYTHON,['-B','-c',fixture],{stdio:['pipe','pipe','inherit'],windowsHide:true});
  const ended=new Promise(resolve=>proc.on('exit',resolve));
  let browser;
  try{
    const secret=randomUUID();proc.stdin.write(secret+'\n');
    const [port,test,overlap]=(await createInterface({input:proc.stdout})[Symbol.asyncIterator]().next()).value.split(' ');
    browser=await chromium.launch({channel:'chrome'});
    const page=await browser.newPage({viewport:{width:390,height:780},colorScheme:'dark'});
    page.setDefaultTimeout(15000);
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    page.on('dialog',d=>d.accept());
    const login=async()=>{
      await page.goto('http://127.0.0.1:'+port+'/?visit='+randomUUID());
      await page.fill('#username','admin');await page.fill('#password',secret);await page.click('#login-submit');
      await page.waitForSelector('.overview');
      await page.goto('http://127.0.0.1:'+port+'/#settings');
      await page.click('[data-open=items]');
      await page.click('[data-project=pipelines]');
    };
    await login();
    const run=page.locator('[data-pipeline-run="0"]');
    const step=async(action,button)=>{
      const pending=page.waitForResponse(r=>r.url().endsWith('/pipelines')&&r.request().postDataJSON().action===action);
      await button.click();
      const result=await (await pending).json();
      assert.ok(result.step,result.error);
      await run.waitFor();
      return result;
    };
    if(process.env.DATAFORGE_TEST_PIPELINE_CPU==='train-expire'){
      await run.waitFor();
      const actions=[];
      page.on('request',r=>{if(r.url().endsWith('/pipelines'))actions.push(r.postDataJSON().action);});
      const advance=run.locator('[data-pipeline=advance]');
      const denied=page.waitForResponse(r=>r.url().endsWith('/pipelines')&&r.request().postDataJSON().action==='advance');
      await advance.click();
      assert.equal((await denied).status(),403);
      await page.locator('#project-pipelines [role=status]').filter({hasText:'会话已变更'}).waitFor();
      assert.ok(await advance.isDisabled());
      await login();
      const retry=run.locator('[data-pipeline=retry]');
      await retry.waitFor();
      assert.deepEqual(actions,['advance','list']);
      const pending=await step('retry',retry);
      assert.equal(pending.step,'train');
      assert.equal(pending.state,'pending');
      assert.ok(pending.results.train_set&&pending.results.test_set);
      const attempts=pending.attempts.filter(a=>a.step==='train');
      assert.equal(attempts.length,2);
      assert.ok(!attempts[0].id&&attempts[1].id);
      await run.locator('[data-pipeline=refresh]').waitFor();
      assert.deepEqual(actions,['advance','list','retry','list']);
      assert.ok(await page.locator('#dialog').evaluate(e=>e.scrollWidth<=e.clientWidth));
      assert.deepEqual(errors,[]);
      console.log('PASS training session expiry, sign-in, one explicit retry and one queued CPU job');
      return;
    }
    const expire=process.env.DATAFORGE_TEST_PIPELINE_CPU==='expire';
    if(expire||process.env.DATAFORGE_TEST_PIPELINE_CPU==='reject'){
      await run.waitFor();
      const actions=[];
      page.on('request',r=>{if(r.url().endsWith('/pipelines'))actions.push(r.postDataJSON().action);});
      const advance=run.locator('[data-pipeline=advance]');
      const checks=run.locator('input[type=checkbox]');
      await checks.first().check();
      await advance.click();
      assert.deepEqual(actions,[]);
      await checks.last().check();
      const denied=page.waitForResponse(r=>r.url().endsWith('/pipelines')&&r.request().postDataJSON().action==='advance');
      await advance.click();
      assert.equal((await denied).status(),expire?403:400);
      const status=page.locator('#project-pipelines [role=status]');
      await status.filter({hasText:expire?'会话已变更':'API Key'}).waitFor();
      assert.equal(await run.locator('input:checked').count(),0);
      assert.ok(await advance.isDisabled());
      if(expire){
        assert.deepEqual(actions,['advance']);
        assert.deepEqual(errors,[]);
        console.log('PASS expired session at batch commit clears both approvals and rolls back the evaluation');
        return;
      }
      await status.locator('[data-pipeline=reload]').click();
      await run.locator('summary').first().filter({hasText:'待确认'}).waitFor();
      await run.locator('details summary').click();
      assert.match(await run.innerText(),/本地校验未通过，未提交/);
      assert.equal(await run.locator('input:checked').count(),0);
      assert.ok(await advance.isEnabled());
      await advance.click();
      assert.deepEqual(actions,['advance','list']);
      assert.ok(await page.locator('#dialog').evaluate(e=>e.scrollWidth<=e.clientWidth));
      assert.deepEqual(errors,[]);
      console.log('PASS local rejection clears consent and reload only reads the pipeline');
      return;
    }
    if(process.env.DATAFORGE_TEST_PIPELINE_CPU==='1'){
      await run.waitFor();
      assert.match(await run.locator('summary').first().innerText(),/评测中断|Evaluation interrupted/);
      assert.equal(await run.locator('button').count(),1);
      assert.equal(await run.locator('input').count(),0);
      const reload=page.waitForResponse(r=>r.url().endsWith('/pipelines')&&r.request().postDataJSON().action==='list');
      const result=await step('refresh',run.locator('[data-pipeline=refresh]'));
      assert.equal(result.state,'interrupted');
      assert.equal(result.attempts.filter(a=>a.step==='evaluate').length,1);
      await reload;
      await run.locator('[data-pipeline=refresh]').waitFor();
      assert.ok(await page.locator('#dialog').evaluate(e=>e.scrollWidth<=e.clientWidth));
      console.log('PASS interrupted evaluation exposes receipt check only, without resubmission');
      assert.deepEqual(errors,[]);
      return;
    }
    const form=page.locator('#project-pipelines form');
    const select=(key,value)=>form.locator('[name='+key+']').selectOption(value);
    await select('dataset',{index:1});
    await select('test',test);
    const labels=()=>form.locator('[name=algorithm] option').allTextContents();
    assert.deepEqual(await labels(),['—','岭分类','随机森林分类','岭回归']);
    await select('algorithm','ridge_classifier');
    await page.click('#dialog .language-switch');
    assert.deepEqual(await labels(),['—','Ridge classifier','Random forest classifier','Ridge regression']);
    assert.equal(await form.locator('[name=algorithm]').inputValue(),'ridge_classifier');
    await page.click('#dialog .language-switch');
    await select('model','default');
    await form.locator('[name=calls]').fill('1');
    await select('target','refund_7d');
    await select('group','buyer');
    for(const col of ['days','units'])await form.locator('[name=features][value='+col+']').check();
    await select('test',overlap);
    const denied=page.waitForResponse(r=>r.url().endsWith('/pipelines')&&r.request().postDataJSON().action==='create');
    await form.locator('[type=submit]').click();
    const rejection=await denied;
    assert.equal(rejection.status(),400);
    assert.match((await rejection.json()).error,/实体重叠/);
    const status=page.locator('#project-pipelines [role=status]');
    await status.filter({hasText:'实体重叠'}).waitFor();
    assert.doesNotMatch(await status.innerText(),/C07|<span|data-project-/);
    assert.match(await status.innerText(),/刷新后核对提交记录。/);
    assert.ok(await page.locator('#dialog').evaluate(e=>e.scrollWidth<=e.clientWidth));
    assert.equal(await run.count(),0);
    await select('test',test);
    assert.equal((await step('create',form.locator('[type=submit]'))).step,'check');
    const next=()=>step('advance',run.locator('[data-pipeline=advance]'));
    assert.equal((await next()).step,'train_set');
    assert.equal((await next()).step,'test_set');
    await run.locator('summary').first().filter({hasText:'创建独立测试集'}).waitFor();
    const actions=[];
    let saved;
    await page.route('**/api/projects/pipelines',async route=>{
      const action=route.request().postDataJSON().action;
      actions.push(action);
      if(action!=='advance')return route.continue();
      const result=await route.fetch({maxRetries:0});
      saved=await result.json();
      await route.abort('failed');
    });
    const advance=run.locator('[data-pipeline=advance]');
    await advance.click();
    await status.filter({hasText:'刷新后核对提交记录'}).waitFor();
    assert.equal(saved.step,'train');
    assert.ok(saved.results.test_set);
    assert.ok(await advance.isDisabled());
    assert.ok(await run.locator('[data-pipeline=cancel]').isDisabled());
    await status.locator('[data-pipeline=reload]').click();
    await run.locator('summary').first().filter({hasText:'CPU 训练'}).waitFor();
    assert.deepEqual(actions,['advance','list']);
    assert.ok((await run.innerText()).includes(saved.results.test_set));
    assert.ok(await page.locator('#dialog').evaluate(e=>e.scrollWidth<=e.clientWidth));
    const stopped=await step('cancel',run.locator('[data-pipeline=cancel]'));
    assert.equal(stopped.results.test_set,saved.results.test_set);
    assert.equal(stopped.attempts.filter(a=>a.step==='test_set').length,1);
    assert.equal(stopped.state,'cancelled');
    assert.ok(stopped.results.train_set);
    assert.equal(await run.locator('button').count(),0);
    assert.deepEqual(errors,[]);
  }finally{
    proc.stdin.end();
    await browser?.close();
    assert.equal(await ended,0);
  }
  console.log('PASS mobile order pipeline, entity checks, fixed budget, lost test set response, read-only recovery and cancellation');
})().catch(e=>{console.error(e);process.exitCode=1;});
