'use strict';
// Optional local CPU integration. Uses only a disposable database and generated fixtures.
const {spawn}=require('node:child_process'), {createInterface}=require('node:readline'),{randomUUID}=require('node:crypto'),assert=require('node:assert/strict'),{chromium}=require('playwright');
const fixture=`
import os,sys,threading,tempfile,subprocess
for key in tuple(os.environ):
    if key.startswith(('DATAFORGE_', 'DAB_')): del os.environ[key]
with tempfile.TemporaryDirectory() as folder:
    os.environ.update(DATAFORGE_DATA_DIR=folder,DATAFORGE_TRAINING_DIR=folder,TMPDIR=folder,TEMP=folder,TMP=folder,CUDA_VISIBLE_DEVICES='')
    from dataforge import storage
    from dataforge.training.queue import Queue
    from dataforge.platform import migrate
    from dataforge.web.auth import Accounts
    from dataforge.web.server import Server,Handler
    storage.seed()
    accounts=Accounts(storage.DATA,8771)
    accounts.reset('admin-test',sys.stdin.readline().strip())
    q=Queue(folder)
    migrate.change('upgrade',accounts.path,q.path)
    with Server(('127.0.0.1',0),Handler) as server,subprocess.Popen([sys.executable,'-B','-m','dataforge.training.worker'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL) as worker:
        threading.Thread(target=server.serve_forever,daemon=True).start()
        import time
        for _ in range(100):
            with q.open() as db:
                if q.online(db):
                    break
            assert worker.poll() is None
            time.sleep(.25)
        job=q.submit(dict(name='Ridge service',algorithm='ridge',source='sample',device='cpu',split=dict(method='random',percent=20,seed=42)),'')['id']
        for _ in range(300):
            with q.open() as db:
                status=db.execute("SELECT status FROM jobs WHERE id=?", (job,)).fetchone()[0]
            if status=='done':
                break
            assert status in ('queued','running'),status
            time.sleep(.25)
        assert status=='done'
        print(server.server_port,flush=True)
        sys.stdin.readline()
        server.shutdown()
        worker.terminate()
        worker.wait()
`;
(async()=>{
const proc=spawn(process.env.PYTHON,['-B','-c',fixture],{stdio:['pipe','pipe','inherit'],windowsHide:true});
let browser;
try{
 const secret=randomUUID(); proc.stdin.write(secret+'\n');
 const port=(await createInterface({input:proc.stdout})[Symbol.asyncIterator]().next()).value;
 const base='http://127.0.0.1:'+port;
 browser=await chromium.launch({channel:'chrome'});
 const page=await browser.newPage({viewport:{width:390,height:780},colorScheme:'dark'});
 page.on('pageerror',err=>console.error(err.message));page.setDefaultTimeout(40000);
 await page.goto(base);await page.fill('#username','admin-test');await page.fill('#password',secret);await page.click('#login-submit');
 await page.waitForSelector('.overview');
 await page.locator('#guide-skip').click({timeout:300}).catch(()=>{});
 await page.goto(base+'/#settings');
 await page.click('[data-open=items]');
 const received=page.waitForResponse(r=>r.url().endsWith('/models'));
 await page.click('[data-project=models]');
 const res=await received;
 assert.equal(res.status(),200);
 const groups=(await res.json()).groups;
 assert.equal(groups.length,1,'no model group');
 await page.click('details[data-model-version] summary');
 await page.click('[data-project=keep-model]');
 await page.waitForSelector('[data-project=serve-model]',{state:'attached'});
 await page.click('details[data-model-version] summary');
 await page.click('[data-project=serve-model]');
 const click=op=>page.click('[data-serving='+op+']');
 page.on('dialog',d=>d.accept());
 await click('activate');
 await page.waitForSelector('[data-serving=predict]');
 await click('schema');
 await page.waitForSelector('#prediction-columns:not(:empty)');
 const cols=JSON.parse(await page.innerText('#prediction-columns'));
 await page.fill('#project-serving textarea',JSON.stringify([cols.map(()=>0),[]]));
 const run=async op=>{
   const pending=page.waitForResponse(r=>r.url().endsWith('/api/projects/serving')&&r.request().postDataJSON().action===op);
   await click(op);
   const data=await (await pending).json();
   assert.ok(data.rows,data.error);
   await page.waitForFunction(()=>document.querySelector('#prediction-result').innerText.includes('width'));
   return data.rows;
 };
 const batch=await run('batch');
 assert.equal(batch[1].error,'width');
 assert.deepEqual(await run('predict'),batch);
 const exportFile=page.waitForEvent('download');
 await click('onnx');
 const file=await exportFile;
 assert.match(file.suggestedFilename(),/^[a-f0-9]{64}\.onnx$/);
 await click('stop');
 await page.waitForSelector('[data-serving=activate]');
 assert.equal(await page.locator('[data-serving=predict]').count(),0);
 const project=op=>page.click('[data-project='+op+']');
 const graph=op=>page.click('[data-graph='+op+']');
 for(const [name,csv] of [
   ['Cutoff','entity,cutoff\nA,2026-05-01T00:00:00Z\n'],
   ['History','entity,event,seen,'+cols.slice().reverse().join(',')+'\nA,2026-03-01T00:00:00Z,2026-04-01T00:00:00Z,'+cols.map(()=>0).join(',')+'\nA,2026-04-01T00:00:00Z,2026-07-01T00:00:00Z,'+cols.map(()=>100).join(',')+'\n']
 ]){
   await project('upload');
   await page.setInputFiles('#project-upload [type=file]',{name:name+'.csv',mimeType:'text/csv',buffer:Buffer.from(csv)});
   await page.click('#project-upload [type=submit]');
   await page.click('[data-store-sheet]');
   await page.waitForSelector('#projects .project-saved');
 }
 await project('graphs');
 await graph('add-input');
 await page.selectOption('#project-graphs [name=version]',{index:1});
 await graph('add-asof');
 const fields=page.locator('#project-graphs [data-feature]');
 assert.equal(await fields.count(),cols.length);
 for(const field of await fields.all())await field.check();
 await graph('add-output');
 await graph('review');
 await page.waitForSelector('[data-graph=publish]');
 assert.match(await page.innerText('[data-graph-result]'),/asof-v1/);
 await graph('publish');
 await page.waitForSelector('details[data-kind=derived][open]');
 await project('models');
 await page.click('details[data-model-version] summary');
 await project('serve-model');
 await click('schema');
 await page.waitForSelector('#prediction-columns:not(:empty)');
 await click('features');
 await page.waitForSelector('[data-serving=feature_batch]');
 const scored=page.waitForResponse(r=>r.url().endsWith('/api/projects/serving')&&r.request().postDataJSON().action==='feature_batch');
 await click('feature_batch');
 const snapshot=await (await scored).json();
 assert.deepEqual(snapshot.rows,[batch[0]],snapshot.error);
 console.log('PASS point-in-time publication with delayed correction, feature snapshot and model column order');
 console.log('PASS local CPU worker, retained version, batch, individual errors, endpoint, ONNX download and stop');
}finally{
proc.stdin.end();await browser?.close();
}
})().catch(e=>{console.error(e);process.exitCode=1});
