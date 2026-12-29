'use strict';
const {spawn}=require('node:child_process');
const {createInterface}=require('node:readline');
const {randomUUID}=require('node:crypto');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const fixture=`
import os,sys,threading,tempfile,subprocess,time
for key in tuple(os.environ):
    if key.startswith(('DATAFORGE_', 'DAB_')): del os.environ[key]
with tempfile.TemporaryDirectory() as folder:
    os.environ.update(DATAFORGE_DATA_DIR=folder,CUDA_VISIBLE_DEVICES='',TEMP=folder,TMP=folder,TMPDIR=folder)
    from tests.test_releases import Rollout
    from dataforge import storage
    from dataforge.web.auth import credentials
    from dataforge.web.server import Server,Handler
    test=Rollout()
    try:
        test.setUp()
        test.prepare(external_worker=True)
        # Seed two synthetic completed windows independently of the live CPU calls below.
        from dataforge.assets import monitor
        with test.queue.open(True) as db:
            for zone in ('synthetic-east','synthetic-west'):
                for _ in range(monitor.WINDOW):
                    monitor.observe(db,test.mine,test.old,[[zone, 4]], True, 15, .001)
        os.environ['DATAFORGE_TRAINING_DIR']=str(test.queue.path.parent)
        with storage.connect() as db:
            _,salt,verifier=credentials('alice',sys.stdin.readline().strip())
            db.execute("UPDATE training_members SET salt=?,verifier=? WHERE username='alice'",(salt,verifier))
        with Server(('127.0.0.1',0),Handler) as server:
            with subprocess.Popen([sys.executable,'-B','-m','dataforge.training.worker'],
                                  stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL) as worker:
                try:
                    for _ in range(240):
                        with test.queue.open() as db:
                            if test.queue.online(db):
                                break
                        if worker.poll() is not None:
                            raise RuntimeError('CPU worker exited')
                        time.sleep(.25)
                    else:
                        raise TimeoutError('CPU worker not ready')
                    threading.Thread(target=server.serve_forever,daemon=True).start()
                    print(server.server_port,test.old,test.new,flush=True)
                    sys.stdin.readline()
                    server.shutdown()
                finally:
                    worker.terminate()
                    worker.wait()
    finally:
        test.doCleanups()
`;
(async()=>{
  const proc=spawn(process.env.PYTHON,['-B','-c',fixture],{stdio:['pipe','pipe','inherit'],windowsHide:true});
  const exit=new Promise(resolve=>proc.on('exit',resolve));
  let browser;
  try{
    const password=randomUUID();
    proc.stdin.write(password+'\n');
    const [port,base,candidate]=(await createInterface({input:proc.stdout})[Symbol.asyncIterator]().next()).value.split(' ');
    browser=await chromium.launch({channel:'chrome'});
    const page=await browser.newPage({viewport:{width:390,height:780},colorScheme:'dark'});
    page.setDefaultTimeout(45000);
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    page.on('dialog',d=>d.accept());
    const url='http://127.0.0.1:'+port;
    await page.goto(url);
    await page.fill('#username','alice');
    await page.fill('#password',password);
    await page.click('#login-submit');
    await page.waitForSelector('.overview');
    await page.goto(url+'/#settings');
    await page.click('[data-open=items]');
    await page.click('[data-project=models]');
    const model=page.locator('[data-model-version="'+candidate+'"]');
    await model.locator('summary').click();
    await model.locator('[data-project=serve-model]').click();
    const action=async op=>{
      const response=page.waitForResponse(r=>r.url().endsWith('/serving')&&r.request().postDataJSON().action===op,{timeout:195000});
      await page.click('[data-serving='+op+']');
      const data=await (await response).json();
      assert.ok(!data.error,data.error);
      return data;
    };
    await action('schema');
    await page.waitForSelector('#prediction-columns:not(:empty)');
    await page.fill('#project-serving textarea',JSON.stringify(Array.from({length:10},(_,i)=>[i,i+1])));
    const shadow=await action('shadow');
    assert.equal(shadow.release.stage,'review');
    const stage=await action('approve');
    assert.equal(stage.release.stage,'canary');
    assert.equal(stage.active,base);
    await page.waitForSelector('[data-serving=promote]');
    assert.ok(await page.locator('#dialog').evaluate(e=>e.scrollWidth<=e.clientWidth));
    const stopped=await action('abort');
    assert.equal(stopped.active,base);
    await page.waitForSelector('[data-serving=shadow]');
    assert.equal(await page.locator('[data-serving=activate]').count(),0);
    await page.click('[data-project=models]');
    const live=page.locator('[data-model-version="'+base+'"]');
    await live.locator('summary').click();
    await live.locator('[data-project=serve-model]').click();
    await action('schema');
    await page.waitForSelector('#prediction-columns:not(:empty)');
    await page.fill('#project-serving textarea','[[123,4]]');
    await page.click('#serving-monitor summary');
    const metrics=await action('monitor');
    assert.equal(metrics.labels,0);
    assert.deepEqual(metrics.last.drift_columns,[1]);
    assert.ok(!JSON.stringify(metrics).includes('synthetic-'));
    await page.waitForFunction(()=>/漂移列号|Drifting columns/.test(document.querySelector('[data-metrics]').textContent));
    assert.match(await page.locator('[data-metrics]').innerText(),/尚无标签|No labels/);
    const tracked=await action('track');
    assert.equal(tracked.version,base);
    await page.waitForFunction(()=>document.querySelector('[data-receipt]').value.length===32);
    await page.fill('[data-label]','13');
    assert.equal((await action('feedback')).labels,1);
    await page.waitForFunction(()=>document.querySelector('[data-receipt]').value==='');
    assert.match(await page.locator('[data-metrics]').textContent(),/MAE/);
    assert.ok(await page.locator('#dialog').evaluate(e=>e.scrollWidth<=e.clientWidth));
    console.log('PASS online monitoring, one-use receipt and delayed regression label');
    await action('track');
    await page.waitForFunction(()=>document.querySelector('[data-receipt]').value.length===32);
    await page.fill('[data-label]','99999');
    const sample=await action('collect');
    assert.equal(sample.revision,1);
    await page.fill('[data-revision-label]','88888');
    assert.equal((await action('correct')).revision,2);
    await page.waitForFunction(()=>document.querySelector('[data-sample]').textContent.includes('88888'));
    await page.fill('[data-candidate]',candidate);
    const plan=await action('retest');
    assert.equal(plan.count,1);
    await page.waitForFunction(()=>document.querySelector('[data-review-result]').textContent.includes('mae'));
    assert.ok(await page.locator('#dialog').evaluate(e=>e.scrollWidth<=e.clientWidth));
    await page.fill('[data-candidate]',candidate);
    assert.equal((await action('retest')).id,plan.id);
    await page.fill('[data-revision-label]','77777');
    assert.equal((await action('correct')).revision,3);
    await page.waitForFunction(()=>document.querySelector('[data-review-result]').textContent.includes('原结果失效'));
    console.log('PASS consent, anomaly sample, label revision, retest replay and invalidation');
    assert.deepEqual(errors,[]);
    console.log('PASS mobile workspace, shadow checks, personal approval, canary, abort and baseline');
  }finally{
    proc.stdin.end();await browser?.close();
    assert.equal(await exit,0);
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
