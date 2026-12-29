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
    from tests.test_gpu_pool import A,B,DATA,JOB
    from dataforge.training.gpu_pool import Pool
    q.heartbeat('local',dict(gpu='test',torch='test'))
    completed=q.submit(dict(JOB,device='cuda'))['id']
    assert q.claim('local',device='cuda')==completed
    q.finish(completed,'Synthetic GPU job',b'synthetic',dict(gpu_uuid=B))
    pool=Pool(q,'local',[A,B],2048)
    cards=pool.refresh(DATA.splitlines()[0])
    q.heartbeat('local',dict(gpu='test',torch='test',cards=cards,cpus=2,cpu_percent=25,
                             memory=4*1024**3,memory_used=512*1024**2))
    with Server(('127.0.0.1',0),Handler) as server:
        threading.Thread(target=server.serve_forever,daemon=True).start()
        print(server.server_port,completed,B,flush=True)
        sys.stdin.readline()
        server.shutdown()
`;
(async()=>{
const proc=spawn(process.env.PYTHON,['-B','-c',fixture],{stdio:['pipe','pipe','inherit'],windowsHide:true});
let browser;
try{
 const secret=randomUUID(); proc.stdin.write(secret+'\n');
 const [port,job,assigned]=(await createInterface({input:proc.stdout})[Symbol.asyncIterator]().next()).value.split(' ');
 const base='http://127.0.0.1:'+port;
 browser=await chromium.launch({channel:'chrome'});
 const page=await browser.newPage({viewport:{width:390,height:780},colorScheme:'dark'});
 const errors=[];
 page.on('pageerror',err=>errors.push(err.message));page.setDefaultTimeout(12000);
 await page.goto(base);await page.fill('#username','admin-test');await page.fill('#password',secret);await page.click('#login-submit');
 await page.waitForSelector('.overview');
 const meters=page.getByRole('meter');
 assert.equal(await meters.count(),2);
 assert.deepEqual(await meters.evaluateAll(nodes=>nodes.map(n=>n.getAttribute('aria-valuenow'))),['25','12.5']);
 assert.match(await page.innerText('.overview aside'),/内置环境/);
 assert.doesNotMatch(await page.innerText('.overview aside'),/<span/);
 await page.locator('#rail .language-switch').evaluate(button=>button.click());
 await page.getByRole('meter',{name:'Container memory'}).waitFor();
 assert.match(await page.innerText('.overview aside'),/Built-in/);
 await page.locator('#rail .language-switch').evaluate(button=>button.click());
 await page.goto(base+'/#settings');
 await page.getByRole('meter',{name:'CPU 利用率'}).waitFor();
 assert.equal(await meters.count(),2);
 const fallback=await page.evaluate(()=>{
   const original=state.training.worker;
   try{
     state.training.worker={torch:'test',cpus:2,memory:4096,
       environment:{name:'<b>custom</b>',kind:'venv',python:'3.12',id:'1234567890123456'}};
     const panel=document.createElement('section');
     panel.innerHTML=hardwareSummary();
     return [panel.querySelectorAll('[role=meter]').length,panel.querySelector('.hardware-stat b').textContent,
       ...Array.from(panel.querySelectorAll('.resource-dial strong'),node=>node.textContent)];
   }finally{state.training.worker=original;}
 });
 assert.deepEqual(fallback,[0,'<b>custom</b> · venv · Python 3.12 · 123456789012','—','—']);
 await page.goto(base+'/#compute');
 await page.waitForSelector('[data-gpu-slot="1"]');
 assert.match(await page.innerText('[data-gpu-slot="0"]'),/20%/);
 assert.match(await page.innerText('[data-gpu-slot="1"]'),/暂停分配/);
 assert.equal(await page.locator('[data-gpu-slot="1"]').getByRole('meter').count(),0);
 assert.equal(await page.getByRole('meter',{name:'显存'}).getAttribute('aria-valuenow'),'50');
 assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 await page.setViewportSize({width:1280,height:800});
 assert.equal(await page.locator('[data-gpu-slot]').count(),2);
 await page.goto(base+'/#scheduler');
 await page.getByRole('meter',{name:'训练记录'}).waitFor();
 assert.equal(await meters.count(),3);
 await page.goto(base+'/#jobs/'+job);
 await page.locator('.job-facts dd').filter({hasText:assigned}).waitFor();
 assert.ok((await page.locator('.job-facts dd').allTextContents()).includes(assigned));
 assert.doesNotMatch(await page.innerText('.job-facts'),/<span/);
 await page.setViewportSize({width:390,height:780});
 assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 assert.deepEqual(errors,[]);
 console.log('PASS bilingual compute gauges, quotas, dual GPU status, missing readings, environment labels and mobile layout');
}finally{
proc.stdin.end();await browser?.close();
}
})().catch(e=>{console.error(e);process.exitCode=1});
