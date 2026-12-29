// Isolated OpenSSH fixture and temporary workspace. Never attach to a running user project.
'use strict';
const assert=require('node:assert/strict');
const {execFileSync}=require('node:child_process');
const {randomUUID}=require('node:crypto');
const {createServer}=require('node:net');
const path=require('node:path');
const {chromium}=require('playwright');

async function run(){
  const project='dab-ops-qa-'+randomUUID().slice(0,12);
  const server=createServer();
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const port=String(server.address().port),base='http://127.0.0.1:'+port;
  await new Promise(resolve=>server.close(resolve));
  const compose=(...args)=>execFileSync('docker',['compose','-p',project,'-f','compose.yaml','-f','compose.ops.yaml','-f','compose.ops-demo.yaml',...args],
    {encoding:'utf8',env:{...process.env,DATAFORGE_PORT:port},windowsHide:true,stdio:['pipe','pipe','inherit']});
  let browser,page;
  const errors=[];
  const shot=async name=>{
    if(process.env.DATAFORGE_TEST_SHOTS)await page.screenshot({path:path.join(process.env.DATAFORGE_TEST_SHOTS,'ops-'+name+'.png'),fullPage:true});
  };
  try{
    compose('up','-d','--build','--wait','--wait-timeout','100');
    browser=await chromium.launch({channel:process.env.DATAFORGE_CHROME_CHANNEL});
    page=await browser.newPage({viewport:{width:1440,height:940}});
    page.setDefaultTimeout(12000);
    page.on('pageerror',e=>errors.push(e.message));
    page.on('console',m=>{if(/Content Security Policy/i.test(m.text()))errors.push('CSP '+m.text().slice(0,140));});
    const headers={Origin:base,'X-DAB-Client':'web'},other=await browser.newPage();
    await Promise.all([page.goto(base),other.goto(base)]);
    const post=async(req,route,data)=>{
      const result=await req.evaluate(async({route,data})=>{
        const response=await fetch('/api/'+route,{method:'POST',headers:{'Content-Type':'application/json','X-DAB-Client':'web'},body:JSON.stringify(data)});
        return {status:response.status,body:await response.json()};
      },{route,data});
      return {status:()=>result.status,json:()=>result.body};
    };
    const op=(req,action,data={})=>post(req,'operations',{action,...data});
    const admin={username:'operator',password:randomUUID()},member={username:'member',password:randomUUID()};
    const me=page;
    assert.equal((await op(me,'connect')).status(),401);
    assert.equal((await post(me,'auth/setup',{...admin,code:compose('exec','-T','web','cat','/var/lib/dab/setup-code.txt').trim()})).status(),200);
    assert.equal((await post(me,'users/create',member)).status(),200);
    assert.equal((await post(other,'auth/login',member)).status(),200);
    assert.equal((await op(other,'connect',{password:member.password})).status(),403);
    assert.ok(!(await other.request.get(base+'/ops/terminal.html')).ok());
    assert.equal((await me.request.post(base+'/api/operations',{headers:{...headers,Origin:'https://other.invalid'},data:{action:'connect'}})).status(),403);
    assert.equal((await op(me,'connect',{password:randomUUID()})).status(),403);
    assert.equal((await op(me,'connect',{password:admin.password,host:'other'})).status(),400);
    await page.goto(base+'/?test=ops#operations');
    await page.click('#guide-skip');
    // Only the failed job is synthetic. All operations go to the private sshd.
    const id='a'.repeat(32);
    const algorithm=await page.evaluate(()=>Object.keys(trainingAlgorithms)[0]);
    const job={id,status:'failed',message:'测试故障 · 缺少 PyTorch',metrics:[],created:1000,
      config:{device:'cpu',name:'运维回归',source:'sample',algorithm}};
    const workspace=await page.evaluate(()=>fetch('/api/workspace').then(r=>r.json()));
    await page.route('**/api/workspace',r=>r.fulfill({json:{...workspace,training_enabled:true}}));
    await page.route('**/api/training/'+id,r=>r.fulfill({json:{username:admin.username,jobs:[job],datasets:[],enabled:true}}));
    await page.evaluate(id=>{location.hash='jobs/'+id;},id);
    await page.getByText('检查服务器环境',{exact:true}).click();
    await page.waitForSelector('#ops .note');
    assert.match(await page.textContent('#ops .note'),/缺少 PyTorch/);
    const connect=async()=>{
      await page.fill('#ops-password',admin.password);
      await page.click('#ops-login button');
      await page.waitForSelector('#ops-live');
      assert.equal(await page.inputValue('#ops-password'),'');
      assert.match(await page.textContent('#ops-host'),/lab@target/);
    };
    await connect();
    const only=process.env.OPS_SFTP_ONLY==='1';
    if(only){
      assert.equal(await page.locator('[data-ops-tab]:visible').count(),1);
      assert.ok(await page.isHidden('#ops-monitor'));
    }else{
      await page.click('#ops-check');
      await page.waitForSelector('#ops-results .ops-check');
      assert.equal(await page.locator('#ops-results .ops-check').count(),8);
      await page.waitForSelector('#ops-stats svg');
      await shot('health');
      const identity=await page.evaluate(()=>{
        const original=state.training;
        const card='GPU-12345678-aaaa-bbbb-cccc-123456789000';
        const metrics=opsMetrics();
        try{
          state.training={worker:{gpu_uuid:card}};
          metrics({time:1,system:'test',gpus:[
            {name:'A',index:'1',uuid:card,load:37,memory:[10,100]},
            {name:'A',index:'0',uuid:card.slice(0,-1)+'1',load:null,memory:null},
            {name:'B',index:'2',uuid:null,load:null,memory:null}
          ]});
          const panel=document.querySelector('#ops-stats');
          return {text:panel.textContent,readings:[...panel.querySelectorAll('[role=meter]')].map(m=>m.getAttribute('aria-valuenow')),
            histories:panel.querySelectorAll('polyline').length};
        }finally{state.training=original;metrics(null);}
      });
      assert.deepEqual(identity.readings,['37','10']);
      assert.equal(identity.histories,2);
      assert.match(identity.text,/训练容器同一设备/);
      assert.match(identity.text,/与训练设备不同/);
      assert.match(identity.text,/无法核对训练设备/);
      await page.click('[data-ops-tab=monitor]');
      await page.waitForSelector('#ops.ops-expanded #ops-stats svg');
      assert.ok(await page.isHidden('#ops-health'));
      await page.click('[data-ops-tab=files]');
    }
    await page.waitForSelector('#ops-list .ops-item');
    const upload={name:'说明.txt',mimeType:'text/plain',buffer:Buffer.from('中文')};
    await page.setInputFiles('#ops-pick',upload);
    const note=page.getByRole('button',{name:upload.name,exact:true});
    await note.click();
    const editor=page.locator('#ops-editor textarea');
    await editor.waitFor({state:'visible'});
    assert.equal(await editor.inputValue(),'中文');
    await editor.fill('已修改');
    page.once('dialog',dialog=>dialog.accept());
    await page.click('#ops-save');
    await note.click();
    await editor.waitFor({state:'visible'});
    assert.equal(await editor.inputValue(),'已修改');
    compose('exec','-T','-u','lab','target','sh','-c','echo newer > /home/lab/work/说明.txt');
    page.once('dialog',dialog=>dialog.accept());
    await page.click('#ops-save');
    await page.waitForFunction(()=>document.querySelector('#ops-error').textContent.includes('已改变'));
    await page.click('#ops-cancel');
    const dl=page.waitForEvent('download');
    await page.locator('.ops-item').filter({hasText:upload.name}).getByText('下载').click();
    assert.equal((await dl).suggestedFilename(),upload.name);
    await shot('files');
    if(only){
      compose('exec','-T','-u','lab','target','sh','-c','cd /home/lab/work && ln -s /tmp link && ln README.txt hard');
      const {session}=await (await op(me,'connect',{password:admin.password})).json();
      const own=(action,path,extra={})=>op(me,action,{session,path,...extra});
      for(const [action,path,extra] of [
        ['open',''],['sample',''],['list','../'],['read','hard'],['write','link/test',{content:'YQ=='}],
        ['delete','说明.txt'],['write','说明.txt',{content:'YQ=='}],
        ['write','large',{content:Buffer.alloc(2097153).toString('base64')}]
      ])assert.equal((await own(action,path,extra)).status(),400,action+path);
      assert.equal((await own('mkdir','dir')).status(),200);
      assert.equal((await own('rename','dir',{name:'renamed'})).status(),200);
      assert.equal((await own('delete','renamed',{confirm:'renamed'})).status(),200);
      compose('exec','-T','-u','lab','target','python','-c',
        'import zipfile; zipfile.ZipFile("/home/lab/work/a.zip","w").writestr("a/b","ok"); zipfile.ZipFile("/home/lab/work/b.zip","w").writestr("../bad","no")');
      assert.equal((await own('extract','a.zip')).status(),200);
      assert.equal((await own('read','a.zip.unpacked/a/b')).status(),200);
      assert.equal((await own('extract','b.zip')).status(),400);
      assert.deepEqual(errors,[]);
      console.log('PASS SFTP-only OpenSSH files, conflicts, paths, limits, ZIP, forbidden shell and probes');
      return;
    }
    await page.click('[data-ops-tab=shell]');
    await page.click('#ops-open');
    const frame=page.frameLocator('#ops-panes iframe').first();
    const terminal=frame.locator('.xterm-rows');
    const output=async text=>terminal.getByText(text,{exact:false}).first().waitFor({state:'attached'});
    await output('lab@');
    await frame.locator('textarea').focus();
    await page.keyboard.type("printf 'DAB-%s\\n' READY");
    await page.keyboard.press('Enter');
    await output('DAB-READY');
    await page.keyboard.insertText("echo '中文'输入");
    await page.keyboard.press('Enter');
    await output('中文输入');
    // Stub the browser clipboard so this test never reads or changes the OS clipboard.
    await frame.locator('body').evaluate(body=>{
      const w=body.ownerDocument.defaultView;
      Object.defineProperty(w.navigator,'clipboard',{value:{readText:async()=>"echo 'PASTE-'OK"}});
    });
    await page.keyboard.press('Control+Shift+v');
    await output('PASTE-');
    await page.keyboard.press('Enter');
    await output('PASTE-OK');
    await page.keyboard.type("echo 'WAIT-'START; sleep 30");
    await page.keyboard.press('Enter');
    await output('WAIT-START');
    await page.keyboard.press('Control+c');
    await output('^C');
    await page.keyboard.type("echo 'AFTER-'INT");
    await page.keyboard.press('Enter');
    await output('AFTER-INT');
    await page.click('#ops-open');
    await page.click('#ops-split');
    assert.equal(await page.locator('#ops-panes iframe:visible').count(),2);
    await page.click('#ops-full');
    await page.waitForFunction(()=>!!document.fullscreenElement);
    await page.click('#ops-full');
    await page.waitForFunction(()=>!document.fullscreenElement);
    await shot('split');
    await page.evaluate(()=>refresh());
    assert.equal(await page.locator('#ops-panes iframe:visible').count(),2);
    // Lose the response after the server has accepted the input. Never resend it.
    await page.evaluate(()=>{
      const send=window.fetch;
      window.fetch=async(...args)=>{
        const response=await send(...args);
        if(args[0]==='/api/operations'&&JSON.parse(args[1].body).input){
          window.fetch=send;
          throw Error('Simulated lost reply');
        }
        return response;
      };
    });
    await frame.locator('textarea').focus();
    await page.keyboard.insertText('echo once >> work/count');
    await output('未重发输入');
    await page.click('#ops-off');
    assert.equal(await page.locator('#ops-panes iframe').count(),0);
    await page.emulateMedia({colorScheme:'dark'});
    await page.setViewportSize({width:375,height:812});
    await connect();
    await page.waitForSelector('#ops-stats svg');
    await shot('narrow');
    assert.ok(await page.evaluate(()=>document.querySelector('.ops-tabs').getBoundingClientRect().top<document.querySelector('#ops-health').getBoundingClientRect().top));
    await page.click('[data-ops-tab=shell]');
    await page.click('#ops-open');
    await output('lab@');
    assert.ok(!(await terminal.textContent()).includes('work/count'));
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.click('#ops-off');
    const {session}=await (await op(me,'connect',{password:admin.password})).json();
    assert.ok(session);
    const own=(action,data)=>op(me,action,{session,...data});
    assert.equal((await op(other,'list',{session})).status(),403);
    assert.equal((await post(other,'auth/login',admin)).status(),200);
    assert.equal((await op(other,'list',{session})).status(),409);
    assert.equal((await own('list',{path:'../'})).status(),400);
    const {terminal:key}=await (await own('open',{cols:80,rows:24})).json();
    assert.ok(key);
    const input={terminal:key,n:0,input:Buffer.from('echo synthetic-test\n').toString('base64')};
    assert.equal((await own('exchange',input)).status(),200);
    assert.equal((await own('exchange',input)).status(),400);
    assert.equal((await post(me,'auth/logout',{})).status(),200);
    assert.equal((await own('exchange',{terminal:key,n:1})).status(),401);
    await post(me,'auth/login',admin);
    assert.equal((await op(me,'connect',{password:admin.password})).status(),200);
    const new_password=randomUUID();
    assert.equal((await post(other,'auth/password',{password:admin.password,new_password})).status(),200);
    assert.equal((await op(me,'list',{session})).status(),401);
    admin.password=new_password;
    compose('exec','-T','target','sh','-c','echo "target $(cat /keys/id.pub)" >/keys/known_hosts');
    const mismatch=await op(other,'connect',{password:admin.password});
    assert.equal(mismatch.status(),400);
    assert.match((await mismatch.json()).error,/指纹/);
    const logs=compose('logs','ops');
    assert.ok(logs.split('revoked').length>=3&&!logs.includes('synthetic-test')&&!logs.includes(admin.password)&&!logs.includes(session));
    assert.deepEqual(errors,[]);
    console.log('PASS admin isolation, host pinning, diagnosis, metrics, UTF-8 file conflict, SSH input, Ctrl+C, split/fullscreen, mobile, replay and logout');
  }catch(e){
    console.error(errors);
    if(page&&await page.locator('#ops-panes iframe').count())await shot('term-error');
    if(page)console.error('Ops:',await page.locator('#ops-error').allTextContents().catch(()=>[]));
    throw e;
  }finally{
    await browser?.close();
    compose('down','-v','--rmi','local');
  }
}
run().catch(e=>{console.error(e);process.exitCode=1;});
