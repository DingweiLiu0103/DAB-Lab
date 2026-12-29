'use strict';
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
 await page.waitForSelector('.overview');await page.goto(base+'/#training?algorithm=graph_conv');
 await page.waitForSelector('#train-algorithm option[value=graph_conv]',{state:'attached'});
 assert.equal(await page.inputValue('#train-algorithm'),'graph_conv');
 await page.selectOption('#train-source','upload');
 assert.match(await page.innerText('#train-hint'),/e7_8/);
 const names=Array.from({length:8},(_,i)=>'v'+(i+1));
 const edges=names.flatMap((_,i)=>names.slice(i+1).map((_,j)=>'e'+(i+1)+'_'+(i+j+2)));
 const csv=[[...names,...edges,'class'],...Array.from({length:40},(_,i)=>[
   ...names.map((_,j)=>i+j),...edges.map((_,j)=>Number((j+i)%4===0)),i%2])].map(r=>r.join(',')).join('\n');
 await page.setInputFiles('#train-file',{name:'graphs.csv',mimeType:'text/csv',buffer:Buffer.from(csv)});
 await page.fill('#train-epochs','2');
 await page.fill('#train-name','合成图任务');
 await page.click('#train-submit');
 await page.waitForSelector('.job-progress');
 await page.waitForSelector('.studio-actions a[download]',{timeout:90000});
 const id=new URL(page.url()).hash.split('/').at(-1);
 const data=await page.evaluate(async key=>(await fetch('/api/training/'+key)).json(),id);
 const job=data.jobs.find(j=>j.id===id);
 assert.equal(job.status,'done',job.message);
 assert.equal(job.config.algorithm,'graph_conv');
 assert.equal(job.validation.train+job.validation.validation,40);
 assert.equal(job.validation.provenance.metric,'accuracy');
 console.log('PASS graph CSV input, mobile selection, CPU training and readback');
 for(const [algorithm,metric] of [['box_net','box_f1'],['mask_net','dice'],['dual_net','joint_accuracy']]){
   await page.goto(base+'/#training?algorithm='+algorithm);
   await page.waitForFunction(key=>document.querySelector('#train-algorithm')?.value===key,algorithm);
   assert.doesNotMatch(await page.innerText('#train-method'),/undefined/);
   await page.fill('#train-name',algorithm);
   await page.fill('#train-epochs','2');
   await page.click('#train-submit');
   await page.waitForSelector('.job-progress');
   await page.waitForSelector('.studio-actions a[download]',{timeout:90000});
   const token=new URL(page.url()).hash.split('/').at(-1);
   const row=await page.evaluate(async key=>(await (await fetch('/api/training/'+key)).json()).jobs.find(j=>j.id===key),token);
   assert.equal(row.status,'done',row.message);
   assert.equal(row.config.algorithm,algorithm);
   assert.ok(Number.isFinite(row.metrics.at(-1)[metric]));
   assert.doesNotMatch(await page.innerText('main'),/undefined|NaN/);
   console.log('PASS CPU worker and metric',algorithm,metric);
 }
}finally{
proc.stdin.end();await browser?.close();
}
})().catch(e=>{console.error(e);process.exitCode=1});
