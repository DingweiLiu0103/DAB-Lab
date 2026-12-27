'use strict';

// Called only by docker_smoke with a random, newly initialized project.
// Use offline tar archives in memory and never read a regular workspace.
const assert=require('node:assert/strict');
const {execFileSync}=require('node:child_process');
const {createHash,randomUUID}=require('node:crypto');
const digest=value=>createHash('sha256').update(value).digest('hex');
const volumes=['workspace','model-keys','training'];
const docker=(args,options={})=>execFileSync('docker',args,{
  windowsHide:true,timeout:600000,maxBuffer:128*1024*1024,encoding:'utf8',...options
});

function transfer(project,name,image,backup){
  assert.match(project,/^dab-lab-qa-[0-9a-f]{12}$/);
  assert.ok(volumes.includes(name));
  const volume=project+'_'+name;
  const labels=JSON.parse(docker(['volume','inspect','--format','{{json .Labels}}',volume]));
  assert.equal(labels['com.docker.compose.project'],project);
  assert.equal(labels['com.docker.compose.volume'],name);
  const mount='type=volume,source='+volume+',target=/data,volume-nocopy';
  const args=['run','--rm','--network','none','--user','10001:10001','--cap-drop','ALL','--read-only'];
  if(!backup){
    const tar=docker([...args,'--mount',mount+',readonly','--entrypoint','tar',image,'-C','/data','-cpf','-','.'],
      {encoding:null});
    assert.ok(tar.length>1024);
    return tar;
  }
  docker([...args,'--mount',mount+',readonly','--entrypoint','python',image,'-c',
    'from pathlib import Path; assert not any(Path("/data").iterdir()), "restore target must be empty"']);
  docker([...args,'-i','--mount',mount,'--entrypoint','tar',image,'-C','/data','--no-same-owner','-xpf','-'],
    {input:backup});
}

module.exports=async function rehearse({project,port,browser,password,experiment,draft,startModel}){
  const base='http://127.0.0.1:'+port;
  const compose=(name,training=true)=>(...args)=>docker([
    'compose','-p',name,'-f','compose.yaml',...(training?['-f','compose.training.yaml']:[]),...args
  ],{env:{...process.env,DAB_PORT:String(port),DAB_TRAINING_ORIGIN:'',DAB_PLATFORM_ORIGIN:''},
    stdio:['ignore','pipe','inherit']}).trim();
  const client=async credentials=>{
    const context=await browser.newContext();
    // Chromium treats loopback as secure. Use its genuine cookie jar, including Secure cookies.
    const page=await context.newPage();
    await page.goto(base);
    await page.fill('#username',credentials.username);
    await page.fill('#password',credentials.password);
    await page.click('#login-submit');
    await page.waitForSelector('#login-submit',{state:'hidden'});
    const request=(path,data)=>page.evaluate(async({path,data})=>{
      const result=await fetch('/api/'+path,data?{
        method:'POST',headers:{'Content-Type':'application/json','X-DAB-Client':'web'},body:JSON.stringify(data)
      }:{});
      return {status:result.status,body:await result.json()};
    },{path,data});
    const api=async(path,data)=>{
      const response=await request(path,data);
      assert.ok(response.status>=200&&response.status<300,path+' failed with HTTP '+response.status);
      return response.body;
    };
    const checksum=path=>page.evaluate(async path=>{
      const response=await fetch('/api/'+path);
      if(!response.ok)throw Error('Download failed '+response.status);
      const hash=await crypto.subtle.digest('SHA-256',await response.arrayBuffer());
      return [...new Uint8Array(hash)].map(b=>b.toString(16).padStart(2,'0')).join('');
    },path);
    return {api,request,checksum,close:()=>context.close()};
  };
  const checked=async(client,path,input)=>{
    const token=await client.api('training/'+path,input);
    for(let i=0;i<190;i++){
      const result=await client.api('training/checks/'+token.id);
      if(result.status==='done')return {...result,check_id:token.id};
      assert.notEqual(result.status,'failed',result.error);
      await new Promise(resolve=>setTimeout(resolve,500));
    }
    throw Error('Training worker did not finish '+path);
  };
  const completed=async(client,id)=>{
    for(let n=0;n<180;n++){
      const fitted=(await client.api('training/'+id)).jobs.find(j=>j.id===id);
      if(!['queued','running'].includes(fitted.status)){
        assert.equal(fitted.status,'done',fitted.message);
        return fitted;
      }
      await new Promise(resolve=>setTimeout(resolve,500));
    }
    throw Error('Worker did not finish the training fixture');
  };
  const admin={username:'container-test',password};
  const member={username:'member-restore',password:randomUUID()};
  const source=compose(project);
  const up=['up','-d','--wait','--wait-timeout','120'];
  source(...up,'--build');
  const original=await client(admin);
  const content=source('exec','-T','web','python','-c',`
import base64, io
from PIL import Image,ImageDraw
image=Image.new('RGB',(360,120),'white')
ImageDraw.Draw(image).text((15,25),'No. 000126   Total 29.85',fill='black')
buf=io.BytesIO()
image.save(buf,'PNG')
print(base64.b64encode(buf.getvalue()).decode())`);
  const invoice=await original.api('invoices/import',{
    name:'恢复演练合成票据',files:[{name:'example.png',content}],
    fields:[{name:'号码',kind:'text'},{name:'金额',kind:'money'}],
    answers:{'example.png':{'号码':'000126','金额':'29.85'}}
  });
  const imagePath='invoices/'+invoice.questions[0].image_ids[0];
  const originalImage=await original.checksum(imagePath);
  const scenario=await original.api('scenarios/'+draft);
  await original.api('users/create',member);
  const researcher=await client(member);
  const csv='value,target\n'+Array.from({length:40},(_,i)=>i+','+(i%2)).join('\n');
  const dataset=await researcher.api('training/datasets',{name:'训练样本',kind:'csv',data:Buffer.from(csv).toString('base64')});
  const job=await researcher.api('training',{name:'还原后核对',algorithm:'logistic',source:'dataset',dataset_id:dataset.id,
    device:'cpu',lr:0.01,epochs:2,split:{folds:3}});
  const detail='training/'+job.id, modelPath=detail+'/model';
  const fitted=await completed(researcher,job.id);
  assert.equal(fitted.validation.cross_validation.folds.length,3);
  const originalModel=await researcher.checksum(modelPath);
  const input={source:'dataset',dataset_id:dataset.id};
  const recipe={task:'classification',target:'target',features:['value'],scaling:'robust',
    derived:[{name:'square',op:'square',left:'value'}]};
  const prepared=await checked(researcher,'workbench',{...input,plan:recipe,sha256:digest(csv)});
  const saved=await researcher.api('training/prepared',{
    check_id:prepared.check_id,name:'预处理版本',version:prepared.lineage.version
  });
  const csvPath='training/datasets/'+saved.id+'/csv';
  const originalCSV=await researcher.checksum(csvPath);
  const search={source:'dataset',dataset_id:saved.id,automl:{task:'classification',algorithms:['ridge_classifier','decision_tree'],budget:2}};
  const searchJob=await researcher.api('training',{name:'还原搜索',...search});
  const chosen=await completed(researcher,searchJob.id);
  assert.equal(chosen.validation.automl.trials.length,2);
  const autoPath='training/'+searchJob.id+'/model';
  const originalChosen=await researcher.checksum(autoPath);
  await researcher.close();
  await original.close();
  source('stop');
  const image=source('images','-q','web');
  assert.ok(image);
  const archives=Object.fromEntries(volumes.map(name=>[name,transfer(project,name,image)]));
  for(const full of [true,false]){
    const destination='dab-lab-qa-'+randomUUID().replaceAll('-','').slice(0,12);
    assert.notEqual(project,destination);
    assert.equal(docker(['volume','ls','-q','--filter','name='+destination]).trim(),'');
    const target=compose(destination,full);
    try{
      target('create','--build');
      for(const vol of full?volumes:['workspace'])transfer(destination,vol,image,archives[vol]);
      target(...up,'--no-build');
      const reader=await client(admin);
      if(!full){
        const error=await reader.request('models/test',{id:'default'});
        assert.equal(error.status,400);
        assert.match(error.body.error,/密钥卷/);
        assert.equal((await reader.api('experiments/'+experiment)).status,'completed');
        await reader.close();
        console.log('PASS missing key volume explains how to recover without losing access to results');
        continue;
      }
      startModel(target);
      assert.equal((await reader.api('models/test',{id:'default'})).ok,true);
      const doc=await reader.api('scenarios/'+draft);
      assert.equal(doc.version,scenario.version);
      assert.equal(doc.table.rows,2);
      const restored=await reader.api('experiments/'+experiment);
      assert.equal(restored.status,'completed');
      assert.deepEqual(restored.results.map(r=>r.passed).sort(),[false,true]);
      const restoredInvoice=await reader.api('datasets/'+invoice.id);
      assert.equal(restoredInvoice.tasks[0].expected['号码'],'000126');
      assert.equal(await reader.checksum(imagePath),originalImage);
      target('exec','-T','web','python','-c',`
from pathlib import Path
from dab.datasets.custom_invoices import fingerprints
from dab import storage as s
import sys
fingerprints(s.get('datasets',sys.argv[1]))
for name in ('dab','dab-keys','dab-training'):
    st=Path('/var/lib',name).stat()
    assert (st.st_uid,st.st_gid)==(10001,10001)
assert Path('/var/lib/dab-keys/models.key').stat().st_mode & 0o077 == 0`,invoice.id);
      const user=await client(member);
      const state=await user.api(detail);
      assert.ok(state.worker?.previews,'Restored trainer must be ready to accept data checks');
      assert.equal(state.jobs.length,2);
      assert.equal(state.datasets.length,2);
      assert.ok(state.jobs.every(j=>j.owner===member.username));
      assert.ok(state.datasets.every(d=>d.owner===member.username));
      assert.equal(state.datasets.find(d=>d.id===dataset.id).sha256,digest(csv));
      assert.deepEqual(state.datasets.find(d=>d.id===saved.id).workbench,prepared.lineage);
      assert.equal(await user.checksum(csvPath),originalCSV);
      const restoredJob=state.jobs.find(j=>j.id===job.id);
      assert.deepEqual(restoredJob.metrics,fitted.metrics);
      assert.deepEqual(restoredJob.validation,fitted.validation);
      assert.equal(await user.checksum(modelPath),originalModel);
      const best=await completed(user,searchJob.id);
      assert.deepEqual(best.config,chosen.config);
      assert.deepEqual(best.validation.automl,chosen.validation.automl);
      assert.equal(await user.checksum(autoPath),originalChosen);
      assert.equal((await user.request('state')).status,403);
      const regular=await checked(user,'checks',{...input,algorithm:'ridge'});
      assert.equal(regular.profile.data_sha256,digest(csv));
      const after=await checked(user,'checks',search);
      assert.equal(after.profile.data_sha256,prepared.lineage.sha256);
      assert.deepEqual(after.planned.map(r=>r.settings),chosen.validation.automl.trials.map(r=>r.settings));
      await user.close();
      await reader.close();
      console.log('PASS restored three volumes, sign-in, model key, draft, OCR, experiment, owner, datasets, workbench lineage, AutoML ranking, CV metrics and identical weights');
    }finally{
      target('down','--volumes','--rmi','local');
    }
  }
};
