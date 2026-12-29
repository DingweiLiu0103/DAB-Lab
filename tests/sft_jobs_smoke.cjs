'use strict';
// Optional offline Docker-backed browser test. Only the generated workspace and its model are mounted.
const {spawn}=require('node:child_process');
const {createInterface}=require('node:readline');
const {randomUUID}=require('node:crypto');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');

const fixture=`
import os,sys,tempfile,subprocess,json,time
from pathlib import Path
tag=os.environ['DATAFORGE_TEST_SFT_IMAGE']
for key in tuple(os.environ):
    if key.startswith(('DATAFORGE_', 'DAB_')): del os.environ[key]
with tempfile.TemporaryDirectory() as folder:
    root=Path(folder)/'art'
    root.mkdir()
    from tests.lora_project.isolated import generate,put
    from maintenance import sft_registry
    image=generate(root,tag)
    plan=dict(target_modules=['q_proj','v_proj'],r=4,lora_alpha=8,lora_dropout=0.0,learning_rate=0.01,
              batch_size=4,seed=73,max_length=64,max_steps=16,gpu_mib=0)
    args=dict(base=root/'base',data=root/'data',plan=put(root/'plan.json',plan))
    record=sft_registry.register(**args)
    grant=dict(purpose='sft',inputs=record['inputs'],expires='2099-01-01',reference='private-grant')
    (root/'records').mkdir()
    row=sft_registry.register(**args,registry=root/'records',grant=put(root/'grant.json',grant))
    from tests.test_auth import LoginTests
    from dataforge import storage
    test=LoginTests()
    try:
        test.setUp()
        test.accounts.reset('admin-test',sys.stdin.readline().strip())
        os.environ['DATAFORGE_DATA_DIR']=str(storage.DATA)
        def launch(op, reject=False):
            cancel=op=='stop-active'
            cmd=[sys.executable,'-m','maintenance.sft_jobs','train' if cancel else op,'--root',str(root),
                 '--image',image,'--run',row['run']]
            with subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE if reject else None) as proc:
                if cancel:
                    deadline=time.monotonic()+50
                    while time.monotonic()<deadline:
                        with storage.connect() as db:
                            token=db.execute("SELECT token FROM sft_runs WHERE status='running'").fetchone()
                        if token:
                            name='dab-sft-'+token[0]
                            def containers(all_states=False):
                                return subprocess.check_output(['docker','ps','-aq' if all_states else '-q',
                                                '--filter','name=^/'+name+'$']).strip()
                            if containers():
                                print('active',flush=True)
                                break
                        time.sleep(0.2)
                    else:
                        raise AssertionError('No running test container')
                raw,err=proc.communicate(timeout=120)
                if reject:
                    assert proc.returncode==2 and not raw and b'private-' not in err
                    return
                assert proc.returncode==0 and (not cancel or not containers(True))
                return json.loads(raw)['status']
        assert launch('stage')=='ready'
        print(test.port,flush=True)
        for line in sys.stdin:
            op=line.strip()
            if op=='serve':
                cmd=[sys.executable,'-m','maintenance.sft_jobs','serve','--root',str(root),
                     '--image',image,'--run',row['run']]
                with subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE) as service:
                    try:
                        assert json.loads(service.stdout.readline())==dict(status='ready',role='base')
                        print('ready',flush=True)
                        samples={}
                        for index,role in enumerate(('base','adapted','base')):
                            assert sys.stdin.readline().strip()==role
                            outputs=[]
                            for text in ('zone A','zone B','A','B','T0 zone A','T1 zone B'):
                                service.stdin.write(json.dumps(dict(message=text)).encode()+bytes([10]))
                                service.stdin.flush()
                                answer=json.loads(service.stdout.readline())
                                assert answer['role']==role and 1<=answer['tokens']<=32
                                outputs.append((answer['text'],answer['tokens']))
                            if index==2:
                                assert outputs==samples['base']
                            samples[role]=outputs
                            print(role,flush=True)
                        assert samples['base']!=samples['adapted']
                        assert json.loads(service.stdout.readline())['status']=='stopped'
                        assert service.wait(timeout=15)==0
                        print('stopped',flush=True)
                    finally:
                        if service.poll() is None:
                            service.stdin.close()
                            service.wait(timeout=30)
            elif op=='verify':
                def state():
                    with storage.connect() as db:
                        return tuple(db.execute("SELECT revision,status,details FROM sft_runs").fetchone())
                before=state()
                adapter=json.loads(before[2])['adapter']
                record=root/'records'/(adapter+'.json')
                weight=root/'artifacts'/adapter/'adapter'/'adapter_model.safetensors'
                for path in (record,weight):
                    original=path.read_bytes()
                    try:
                        if path==record:
                            path.unlink()
                        else:
                            path.write_bytes(original[:-1]+bytes([original[-1]^1]))
                        launch('verify',reject=True)
                        if path==record:
                            assert not record.exists()
                    finally:
                        path.write_bytes(original)
                assert launch('verify')=='verified' and state()==before
                print('verified',flush=True)
            else:
                assert op in ('train','compare','stop-active')
                print(launch(op),flush=True)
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
    const port=(await lines.next()).value;
    assert.ok(port);
    const base='http://127.0.0.1:'+port;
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
    await page.goto(base+'/#models');
    const open=()=>page.click('[data-action=sft-jobs]');
    const click=op=>page.click('[data-sft='+op+']');
    const state=value=>page.waitForSelector('#sft-jobs [data-state='+value+']');
    await open();
    await state('ready');
    const contents=()=>page.locator('#sft-jobs').innerText();
    assert.match(await contents(),/q_proj/);
    await click('train');
    await state('ready');
    accept=true;
    await click('train');
    await state('queued');
    await click('cancel');
    await state('cancelled');
    await click('train');
    await state('queued');
    child.stdin.write('stop-active\n');
    assert.equal((await lines.next()).value,'active');
    await click('refresh');
    await state('running');
    await click('cancel');
    assert.equal((await lines.next()).value,'cancelled');
    await click('refresh');
    await state('cancelled');
    for(const [op,expected] of [['train','trained'],['compare','completed']]){
      await click(op);
      await state('queued');
      await page.reload();
      await page.waitForSelector('[data-action=sft-jobs]');
      await open();
      await state('queued');
      assert.equal(await page.locator('[data-sft='+op+']').count(),0);
      child.stdin.write(op+'\n');
      assert.equal((await lines.next()).value,expected);
      await click('refresh');
      await state(expected);
      assert.doesNotMatch(await contents(),/private rule|private-grant|jsonl|safetensors/);
    }
    const mode=value=>page.waitForSelector('[data-service='+value+']');
    async function exchange(cmd,expected){
      child.stdin.write(cmd+'\n');
      assert.equal((await lines.next()).value,expected);
    }
    accept=false;
    await click('serve');
    assert.equal(await page.locator('[data-service]').count(),0);
    accept=true;
    await click('serve');
    await mode('approved');
    await exchange('serve','ready');
    await click('refresh');
    await mode('base');
    await exchange('base','base');
    await click('promote');
    await mode('adapted');
    await exchange('adapted','adapted');
    await click('rollback');
    await mode('base');
    await exchange('base','base');
    await click('stop');
    await page.waitForSelector('[data-sft=serve]');
    assert.equal((await lines.next()).value,'stopped');
    await click('archive');
    await page.waitForSelector('[data-sft=restore]');
    child.stdin.write('verify\n');
    assert.equal((await lines.next()).value,'verified');
    await click('restore');
    await page.waitForSelector('[data-sft=archive]');
    await click('report');
    await page.waitForSelector('#sft-jobs tbody tr');
    assert.equal(await page.locator('#sft-jobs tbody tr').count(),4);
    assert.match(await contents(),/0\s*\/\s*4/);
    for(const width of [390,1250]){
      await page.setViewportSize({width,height:820});
      assert.ok(await page.locator('#dialog').evaluate(e=>e.scrollWidth<=e.clientWidth+1));
    }
    const calls=[];
    page.on('request',req=>{if(/\/api\/(?:trial|experiments|reports$)/.test(req.url()))calls.push(req.url());});
    await click('analysis');
    await page.waitForSelector('.selection-report .q-jump');
    assert.match(page.url(),/#report\/sft\/[0-9a-f]{64}$/);
    const link=page.url();
    await page.click('.q-jump');
    await page.waitForSelector('.q-table');
    assert.equal(await page.locator('.q-table tbody tr').count(),4);
    assert.equal(await page.locator('[data-action=q-replay],[data-q-check]').count(),0);
    await page.click('[data-action=q-filter][data-id=wrong]');
    await page.click('[data-action=q-swap]');
    assert.match(await page.locator('.q-sides b').first().innerText(),/LoRA/);
    await page.fill('#q-query','2');
    await page.waitForFunction(()=>document.querySelectorAll('.q-table tbody tr').length===1);
    await page.locator('[data-action=q-detail]').first().click();
    assert.match(await page.locator('#dialog').innerText(),/ms/);
    await page.click('#close-dialog');
    await page.click('#report-tab-costs');
    assert.match(await page.locator('#report-content').innerText(),/显存/);
    await page.setViewportSize({width:390,height:820});
    for(const tab of ['overview','questions','costs']){
      await page.click('#report-tab-'+tab);
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),tab);
    }
    await page.click('.report-back');
    await page.waitForSelector('a[href^="#report/sft/"]');
    await page.click('a[href^="#report/sft/"]');
    await page.waitForSelector('#report-content');
    assert.equal(page.url(),link);
    await page.reload();
    await page.waitForSelector('#report-content');
    assert.doesNotMatch(await page.locator('.selection-report').innerText(),/private rule|private-grant|jsonl|safetensors/);
    await page.setViewportSize({width:1250,height:820});
    await page.click('#rail .language-switch');
    await page.waitForSelector('html[lang=en]');
    await page.setViewportSize({width:390,height:820});
    for(const tab of ['overview','questions','costs']){
      await page.click('#report-tab-'+tab);
      if(tab==='overview')await page.locator('.selection-report .report-fold summary').click();
      assert.doesNotMatch(await page.locator('.selection-report').innerText(),/\p{Script=Han}/u);
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),tab);
    }
    assert.deepEqual(calls,[]);
    assert.deepEqual(errors,[]);
    console.log('PASS SFT approval, queued and running cancellation, reload, isolated training, comparison, local inference, switch, rollback and stop, archive, missing and changed artifacts, read-only verification and restore, unified report, read-only filtering, mobile and desktop');
  }finally{
    child.stdin.end();
    await browser?.close();
    assert.equal(await exited,0);
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
