'use strict';

// Create an isolated, CPU-only Compose workspace for a real browser and PyTorch worker.
const {randomUUID}=require('node:crypto');
const {execFileSync}=require('node:child_process');
const {createServer}=require('node:net');
const http=require('node:http');
const https=require('node:https');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');


async function exercise(page,base,code,images){
  const errors=[];
  page.setDefaultTimeout(14000);
  page.on('pageerror',err=>errors.push(err.message));
  page.on('dialog',dialog=>dialog.accept());
  const shot=async name=>{
    if(process.env.DAB_TEST_SHOTS)await page.screenshot({path:require('node:path').join(process.env.DAB_TEST_SHOTS,'see-'+name+'.png'),fullPage:true});
  };
  const click=selector=>page.locator(selector).first().click();
  const navigate=async pageId=>{
    if(await page.locator('#rail-open').isVisible())await click('#rail-open');
    await click('[data-nav="'+pageId+'"]');
    await page.waitForSelector('[data-nav="'+pageId+'"].active',{state:'attached'});
  };
  const submit=async(name,epochs)=>{
    await page.fill('#train-name',name);
    await page.fill('#train-epochs',String(epochs));
    await click('#train-submit');
    await page.waitForSelector('.job-progress');
    assert.equal(await page.textContent('.heading h1'),name);
  };
  const finish=async(count,rounds)=>{
    await page.waitForSelector('.studio-actions a[download]',{timeout:90000});
    assert.match(await page.innerText('.studio'),new RegExp('验证 '+count+' ·'));
    assert.equal(await page.textContent('.job-progress b'),rounds+' / '+rounds+' 轮');
    assert.equal(await page.locator('.train-chart').count(),2);
  };
  const saveModal=async()=>{
    await click('#modal-form [type=submit]');
    await page.waitForSelector('#dialog',{state:'hidden'});
  };
  await page.goto(base);
  const password=randomUUID();
  await page.fill('#username','training-test');
  await page.fill('#code',code);
  await page.fill('#password',password);
  await page.fill('#confirm',password);
  await click('#login-submit');
  await page.waitForSelector('.overview .device-status.online');
  await shot('overview-empty');
  assert.equal((await page.request.get(base+'/api/state')).status(),200);
  const shell=await page.locator('#rail').elementHandle();
  await navigate('experiments');
  await page.waitForSelector('.starter');
  await navigate('training');
  await click('[data-action=guide-topic][data-id=training]');
  for(let i=0;i<4;i++)await click('[data-tour=next]');
  assert.equal((await page.request.get(base+'/api/training').then(r=>r.json())).jobs.length,0);
  assert.ok(await page.locator('#train-device option[value=cuda]').evaluate(node=>node.disabled));
  await submit('表格二分类',4);
  await finish(120,4);
  assert.ok(await shell.evaluate(rail=>rail===document.querySelector('#rail')));
  const event=page.waitForEvent('download');
  await click('.studio-actions a[download]');
  const file=await event;
  assert.match(file.suggestedFilename(),/^dab-[0-9a-f]+\.pt$/);
  assert.equal(await file.failure(),null);
  await click('a[href^="#validation/"]');
  await page.waitForSelector('.validation-table');
  await page.reload();
  await page.waitForSelector('.validation-table');
  await shot('validation');
  await navigate('reports');
  await page.waitForSelector('.activity-line[href^="#validation/"]');
  await navigate('training-data');
  await click('[data-action=studio-save-data]');
  await page.setInputFiles('#data-file',{name:'fixture.csv',mimeType:'text/csv',
    buffer:Buffer.from('x,y\n'+Array.from({length:40},(_,i)=>i+','+(i%2)).join('\n'))});
  await saveModal();
  await click('a[href^="#training?dataset="]');
  const selected=await page.inputValue('#train-source');
  assert.match(selected,/^[a-f0-9]{32}$/);
  await page.selectOption('#train-algorithm','mlp');
  assert.equal(await page.inputValue('#train-source'),selected);
  await submit('小样本分类',3);
  await finish(8,3);
  await navigate('scheduler');
  await click('[data-action=studio-pause]');
  await page.waitForSelector('[data-action=studio-resume]');
  await navigate('algorithms');
  await click('a[href="#training?algorithm=cnn"]');
  assert.equal(await page.inputValue('#train-algorithm'),'cnn');
  await submit('暂存测试',2);
  await page.waitForSelector('.job-progress .queued');
  await click('[data-action=studio-cancel]');
  await saveModal();
  await page.waitForSelector('.job-progress .cancelled');
  await click('[data-action=studio-delete]');
  await saveModal();
  await page.waitForSelector('.job-row');
  await navigate('scheduler');
  await click('[data-action=studio-resume]');
  await page.waitForSelector('[data-action=studio-pause]');
  await page.goto(base+'/training');
  await page.waitForSelector('#train-submit');
  assert.equal(page.url(),base+'/#training');
  await page.setViewportSize({width:375,height:812});
  await page.emulateMedia({colorScheme:'dark'});
  await page.selectOption('#train-algorithm','cnn');
  await page.selectOption('#train-source','upload');
  await page.setInputFiles('#train-file',{name:'images.zip',mimeType:'application/zip',buffer:images});
  await page.fill('#train-name','未提交的草稿');
  await page.evaluate(()=>refresh());
  assert.equal(await page.inputValue('#train-name'),'未提交的草稿');
  assert.equal(await page.locator('#train-file').evaluate(n=>n.files.length),1);
  await submit('图像分类',2);
  await finish(2,2);
  await shot('mobile-result');
  await page.setViewportSize({width:320,height:700});
  for(const key of ['registry','jobs','reports','scheduler','training-data','home']){
    await navigate(key);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),key+' overflow');
  }
  await shot('mobile-history');
  await page.setViewportSize({width:1360,height:920});
  await page.emulateMedia({colorScheme:'light'});
  await page.evaluate(()=>Promise.all(document.getAnimations().filter(a=>a instanceof CSSTransition).map(a=>a.finished.catch(()=>{}))));
  await shot('overview-used');
  await navigate('settings');
  await click('#main [data-action=settings]');
  await page.fill('#modal-form [name=brand_name]','训练与评测');
  await saveModal();
  await page.getByText('训练与评测',{exact:true}).and(page.locator('#main b')).waitFor();
  await navigate('users');
  await click('[data-action=studio-new-user]');
  const secret=randomUUID();
  await page.fill('#modal-form [name=username]','researcher');
  await page.fill('#modal-form [name=password]',secret);
  await page.fill('#modal-form [name=confirm]',secret);
  await saveModal();
  await page.waitForSelector('[data-action=studio-disable]');
  await click('.account-menu summary');
  await click('[data-action=logout]');
  await page.waitForSelector('#login-submit');
  await page.fill('#username','researcher');
  await page.fill('#password',secret);
  await click('#login-submit');
  await page.waitForSelector('.overview');
  assert.equal(await page.locator('[data-nav=experiments],[data-nav=users]').count(),0);
  assert.equal((await page.request.get(base+'/api/state')).status(),403);
  assert.equal((await page.request.get(base+'/api/training').then(r=>r.json())).jobs.length,0);
  assert.deepEqual(errors,[]);
  console.log('PASS unified HTTPS workspace, shared navigation, guides, CPU training, reports, download, scheduler, CSV, ZIP, mobile dark mode, account isolation');
}

async function freePort(){
  const listener=createServer();
  await new Promise(resolve=>listener.listen(0,'127.0.0.1',resolve));
  const port=String(listener.address().port);
  await new Promise(resolve=>listener.close(resolve));
  return port;
}

async function main(){
  const port=await freePort();
  const tlsPort=await freePort();
  const origin='https://127.0.0.1:'+tlsPort;
  const project='dab-train-'+randomUUID().slice(0,8);
  const compose=(...args)=>execFileSync('docker',['compose','-p',project,'-f','compose.yaml',
    '-f','compose.training.yaml',...args],{encoding:'utf8',windowsHide:true,
    env:{...process.env,DAB_PORT:port,DAB_TRAINING_ORIGIN:'',DAB_PLATFORM_ORIGIN:origin},stdio:['ignore','pipe','inherit']}).trim();
  let browser, proxy;
  try{
    compose('up','-d','--build','--wait','--wait-timeout','120');
    const run=script=>compose('exec','-T','web','python','-c',script);
    const fixture=JSON.parse(run(`
import base64, datetime, io, json, zipfile
from PIL import Image
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization as s
from cryptography.hazmat.primitives.asymmetric import rsa
key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, 'localhost')])
now = datetime.datetime.now(datetime.UTC)
cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).serial_number(1)
    .public_key(key.public_key()).not_valid_before(now).not_valid_after(now + datetime.timedelta(hours=1))
    .sign(key, hashes.SHA256()))
out = io.BytesIO()
with zipfile.ZipFile(out, 'w') as z:
    for i in range(10):
        image = io.BytesIO()
        Image.new('RGB', (24, 24), (i, 0, i%2*255)).save(image, 'PNG')
        z.writestr(f'{i%2}/{i}.png', image.getvalue())
print(json.dumps(dict(images=base64.b64encode(out.getvalue()).decode(),
    key=key.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()).decode(),
    cert=cert.public_bytes(s.Encoding.PEM).decode())))
`));
    proxy=https.createServer({cert:fixture.cert,key:fixture.key},(req,res)=>{
      const upstream=http.request({host:'127.0.0.1',port,path:req.url,method:req.method,headers:req.headers},response=>{
        res.writeHead(response.statusCode,response.headers);
        response.pipe(res);
      });
      upstream.on('error',()=>res.destroy());
      req.pipe(upstream);
    });
    await new Promise(resolve=>proxy.listen(Number(tlsPort),'127.0.0.1',resolve));
    browser=await chromium.launch();
    await exercise(await browser.newPage({ignoreHTTPSErrors:true}),origin,
      compose('exec','-T','web','cat','/var/lib/dab/setup-code.txt'),Buffer.from(fixture.images,'base64'));
  }finally{
    await browser?.close();
    proxy?.close();
    compose('down','-v','--rmi','local');
  }
}

main().catch(err=>{console.error(err);process.exitCode=1;});
