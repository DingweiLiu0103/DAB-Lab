'use strict';

// Only operates on a freshly generated Compose project and its own disposable volumes.
const {randomUUID}=require('node:crypto');
const {execFileSync}=require('node:child_process');
const {createServer}=require('node:net');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const project='dataforge-qa-'+randomUUID().replaceAll('-','').slice(0,12);

function checkDefaults(){
  const env={...process.env};
  delete env.COMPOSE_PROJECT_NAME;
  const spec=JSON.parse(execFileSync('docker',['compose','-f','compose.yaml','config','--format','json'],{
    encoding:'utf8',windowsHide:true,env,timeout:30000
  }));
  assert.equal(spec.name,'data-forge');
  assert.ok(spec.services.web&&!spec.services.web.container_name);
  assert.equal(spec.volumes.workspace.name,'data-forge_workspace');
  assert.equal(spec.volumes['model-keys'].name,'data-forge_model-keys');
  assert.equal(spec.networks.default.name,'data-forge_default');
  // Resolve old project names without starting or touching an existing deployment.
  delete env.DATAFORGE_PORT;
  env.DAB_PORT='18791';
  const legacy=()=>JSON.parse(execFileSync('docker',[
    'compose','-p','dab-lab','-f','compose.yaml','-f','compose.training.yaml','config','--format','json'
  ],{encoding:'utf8',windowsHide:true,env,timeout:30000}));
  const upgrade=legacy();
  for(const volume of ['workspace','model-keys','training']){
    assert.equal(upgrade.volumes[volume].name,'dab-lab_'+volume);
  }
  assert.equal(upgrade.services.web.environment.DATAFORGE_PORT,'18791');
  env.DATAFORGE_PORT='18792';
  assert.equal(legacy().services.web.ports[0].published,'18792');
}

async function freePort(){
  const listener=createServer();
  await new Promise((resolve,reject)=>listener.once('error',reject).listen(0,'127.0.0.1',resolve));
  const port=listener.address().port;
  await new Promise(resolve=>listener.close(resolve));
  return port;
}
function startModel(compose){
  const run=(...args)=>compose('exec','-T','web',...args);
  // A disposable OpenAI-compatible endpoint inside this one container exercises the full
  // HTTP path without publishing a new port or contacting a provider.
  compose('exec','-T','-d','web','python','-c',[
    'from http.server import HTTPServer,BaseHTTPRequestHandler',
    'from pathlib import Path',
    'import json',
    'class Model(BaseHTTPRequestHandler):',
    ' def do_POST(self):',
    '  assert self.headers.get("Authorization")=="Bearer fixture-only-container"',
    '  data=json.loads(self.rfile.read(int(self.headers["Content-Length"])))',
    '  assert "private-row" not in str(data)',
    '  if "DATAFORGE_ASSISTANT" in data["messages"][0]["content"]:',
    '   assert "DeepSeek Harness" in data["messages"][0]["content"]',
    '   assert "lab_catalog" in [t["function"]["name"] for t in data["tools"]]',
    '   if data["messages"][-1]["role"]=="tool":',
    '    assert "offline-test" in data["messages"][-1]["content"]',
    '    message={"content":"Container model available"}',
    '   else:',
    '    message={"tool_calls":[{"id":"c1","type":"function","function":{"name":"lab_catalog","arguments":"{}"}}]}',
    '   self.send_response(200)',
    '   self.end_headers()',
    '   self.wfile.write(json.dumps({"choices":[{"message":message}]}).encode())',
    '   return',
    '  if "DAB_SCENARIO_AUTHOR" in data["messages"][0]["content"]:',
    '   payload={"tasks":[{"question":"How many rows?","sql":"SELECT count(*) FROM records"}]}',
    '  else:',
    '   assert "SELECT count(*)" not in str(data)',
    '   payload={"database":"main","query":"SELECT COUNT(*) FROM records" if data["model"]=="offline-test" else "SELECT 1"}',
    '  self.send_response(200)',
    '  self.end_headers()',
    '  self.wfile.write(json.dumps({"choices":[{"message":{"content":json.dumps(payload)}}]}).encode())',
    'server=HTTPServer(("127.0.0.1",9001),Model)',
    'Path("/tmp/test-model-ready").touch()',
    'server.serve_forever()'
  ].join('\n'));
  run('python','-c','import time,pathlib\nfor _ in range(100):\n if pathlib.Path("/tmp/test-model-ready").is_file(): break\n time.sleep(.05)\nelse: raise TimeoutError()');
}

async function test(){
  checkDefaults();
  const port=String(await freePort()), base='http://127.0.0.1:'+port;
  const compose=(...args)=>execFileSync('docker',['compose','-f','compose.yaml','-p',project,...args],{
    encoding:'utf8',windowsHide:true,env:{...process.env,DATAFORGE_PORT:port},timeout:600000,
    stdio:['ignore','pipe','inherit']
  }).trim();
  const run=(...args)=>compose('exec','-T','web',...args);
  const up=(flag)=>compose('up','--detach','--wait','--wait-timeout','70',flag,'web');
  let browser;
  try{
    up('--build');
    assert.equal(compose('ps','--format','{{.Name}}','web'),project+'-web-1');
    assert.equal(run('id','-u'),'10001');
    assert.ok(compose('port','web',port).includes('127.0.0.1:'+port));
    run('python','-c','from dataforge.datasets import official_dab as d;d.verify_sources()');
    run('python','-m','pip','check');
    const code=run('cat','/var/lib/dab/setup-code.txt');
    browser=await chromium.launch({channel:process.env.DATAFORGE_CHROME_CHANNEL||'chrome'});
    const page=await browser.newPage();
    page.setDefaultTimeout(15000);
    const issues=[];
    page.on('pageerror',e=>issues.push(e.message));
    await page.route('**/*',route=>{
      const url=route.request().url();
      if(url.startsWith(base+'/')||url.startsWith('data:'))return route.continue();
      issues.push(url);return route.abort();
    });
    const password=randomUUID();
    const login=async setup=>{
      await page.goto(base+'/#experiments');
      await page.locator('#login-submit').waitFor();
      if(setup){
        assert.ok((await page.locator('#initial small').innerText()).includes(
          'docker compose -p 项目名 exec -T web cat /var/lib/dab/setup-code.txt'
        ));
        await page.locator('#code').fill(code);
        await page.locator('#confirm').fill(password);
      }
      await page.locator('#username').fill('container-test');
      await page.locator('#password').fill(password);
      await page.locator('#login-submit').click();
      await page.locator('.starter').waitFor();
    };
    await page.goto(base+'/demo#guide');
    await page.locator('.guide-step').filter({hasText:'1 / 4'}).waitFor();
    await page.locator('[data-tour=skip]').click();
    await login(true);
    await page.locator('#dialog[open] #guide-welcome').waitFor();
    await page.locator('[data-action=guide-skip]').click();
    assert.ok(await page.locator('#guide-welcome').isHidden());
    await page.locator('.starter [data-action=sample-draft]').click();
    await page.locator('#sc-size').filter({hasText:'6 题'}).waitFor();
    assert.ok(await page.locator('#sc-generate').isDisabled());
    await page.locator('#close-dialog').click();
    const model=await page.evaluate(()=>api('/api/models',{
      id:'default',provider:'custom',name:'Container sample',model:'offline-test',
      base_url:'http://127.0.0.1:9001/v1',api_key:'fixture-only-container'
    }));
    assert.equal(model.has_key,true);
    assert.equal(model.secret,undefined);
    const draft=await page.evaluate(()=>api('/api/scenarios/create',{
      title:'Docker CSV',kind:'table',brief:'出一道计数题',quantity:1,
      file:{name:'local.csv',content:btoa('code,amount\nprivate-row,10\nB,20')}
    }));
    assert.equal(draft.table.rows,2);
    await page.goto('about:blank');
    const previous=compose('ps','-q','web');
    up('--force-recreate');
    assert.notEqual(compose('ps','-q','web'),previous);
    await login(false);
    assert.ok(await page.locator('#guide-welcome').isHidden());
    assert.ok(await page.locator('#guide-entry').isVisible());
    console.log('PASS Docker public walkthrough, account creation and remembered welcome dismissal');
    const state=await page.evaluate(()=>api('/api/state'));
    assert.equal(state.models[0].name,'Container sample');
    assert.ok(!JSON.stringify(state).includes('fixture-only-container'));
    run('python','-c',[
      "from dataforge import storage as s",
      "from pathlib import Path",
      "key = Path('/var/lib/dab-keys/models.key')",
      "assert key.stat().st_mode & 0o077 == 0",
      "assert not (s.DATA/'setup-code.txt').exists()",
      "assert s.model_key(s.get('models','default')) == 'fixture-only-container'",
      "assert not any(b'fixture-only-container' in f.read_bytes() for f in s.DATA.glob('state.sqlite*'))",
      "assert not any(Path(f).exists() for f in ['.env','.runtime','exports','tests','DAB-Lab-export'])"
    ].join('\n'));
    startModel(compose);
    await page.locator('.starter a[href="#assistant"]').click();
    await page.waitForFunction(()=>assistantView&&assistantState.data?.runtime.ready);
    await page.locator('#assistant-message').fill('查看可用模型');
    await page.locator('#assistant-send').click();
    await page.locator('.dsh-markdown').filter({hasText:'Container model available'}).waitFor();
    await page.waitForFunction(()=>!assistantState.data.busy);
    const agent=await page.evaluate(async()=>(await api('/api/agents')).turns[0]);
    const notices=await page.request.get(base+'/dsh-LICENSES.txt');
    assert.ok(notices.ok());
    assert.match(await notices.text(),/Copyright \(c\) 2026 DeepSeek/);
    assert.equal(agent.status,'done',agent.error);
    assert.equal(agent.text,'Container model available');
    assert.equal(agent.trace[0].name,'lab_catalog');
    assert.equal(agent.usage.calls,2);
    console.log('PASS Docker project and web container naming, embedded DSH loop, Web renderer, notices, model and catalog tool');
    const experiment=await page.evaluate(async draft=>{
      const doc=await api('/api/scenarios/generate',{id:draft.id,version:draft.version,model_id:'default'});
      const saved=await api('/api/scenarios/publish',{id:doc.id,version:doc.version,reviewed:true});
      const other=await api('/api/models',{provider:'custom',model:'offline-b',
        base_url:'http://127.0.0.1:9001/v1',api_key:'fixture-only-container'});
      const batch=await api('/api/batches',{dataset_ids:[saved.dataset.id],model_ids:['default',other.id],architectures:['single']});
      return batch.experiments[0].id;
    },{id:draft.id,version:draft.version});
    let snapshot;
    for(let attempt=0;attempt<100;attempt++){
      snapshot=await page.evaluate(id=>api('/api/experiments/'+id),experiment);
      if(!['queued','running'].includes(snapshot.status))break;
      await new Promise(resolve=>setTimeout(resolve,200));
    }
    assert.equal(snapshot.status,'completed',snapshot.error||snapshot.status);
    assert.equal(snapshot.results.length,2);
    assert.deepEqual(snapshot.results.map(row=>row.status),['completed','completed']);
    assert.deepEqual(snapshot.results.map(row=>row.passed).sort(),[false,true]);
    assert.deepEqual(issues,[]);
    console.log('PASS Docker CSV persistence, blind author call, local SQL grading and paired experiment');
    console.log('PASS Docker health, published loopback port, public data, sign-in, encrypted storage and recreation');
    if(process.env.DATAFORGE_TEST_RESTORE==='1'){
      await page.close();
      await require('./restore.cjs')({project,port,browser,password,experiment,draft:draft.id,startModel});
    }
  }finally{
    try{await browser?.close();}finally{
      if(process.env.DATAFORGE_TEST_RESTORE==='1'){
        compose('-f','compose.training.yaml','down','--volumes','--rmi','local');
      }else compose('down','--volumes','--rmi','local');
    }
  }
}
test().catch(error=>{console.error(error);process.exitCode=1;});
