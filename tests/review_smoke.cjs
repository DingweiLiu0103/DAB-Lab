'use strict';
// A migrated disposable workspace with frozen synthetic results and a local judge.
const {spawn}=require('node:child_process');
const {createInterface}=require('node:readline');
const {randomUUID}=require('node:crypto');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const fixture=`
import os,sys,tempfile,threading
for key in tuple(os.environ):
    if key.startswith(('DATAFORGE_', 'DAB_')):del os.environ[key]
with tempfile.TemporaryDirectory() as folder:
    os.environ.update(DATAFORGE_DATA_DIR=folder,DATAFORGE_TRAINING_DIR=folder)
    from dataforge import storage as s
    from dataforge.training.queue import Queue
    from dataforge.platform import migrate
    from dataforge.web.auth import Accounts
    from dataforge.web.server import Server,Handler
    from dataforge.evaluation.grading import stats
    from tests.test_judge import pair,reply
    from dataforge.models import client
    s.seed()
    accounts=Accounts(s.DATA,8771)
    accounts.reset('admin-test',sys.stdin.readline().strip())
    queue=Queue(folder)
    migrate.change('upgrade',accounts.path,queue.path)
    exp=pair()
    exp.update(id='a'*16,name='Synthetic answers',created_at=s.now(),total=2,stats=stats(exp['results']),grading_kind='custom',protocol_hash='b'*64)
    exp['manifest']['datasets'][0]['name']='Example task'
    for m,r in zip(exp['models'],exp['results']):
        r.update(dataset_name='Example task',model_name=m['name'],seconds=.1)
    s.put('experiments',exp)
    from tests.fixtures import experiment
    for ident,repeats in [('d',5),('e',1)]:
        fixed=experiment(ident*16,repeats=repeats)
        if ident=='d':
            for model in fixed['models']:
                model.update(provider='custom',secret=s.protect('mock-only'),base_url='http://127.0.0.1:1/v1',
                    private_endpoint=dict(scope='loopback',tools=True,stream=False,vision=False,usage=False,context=4096))
                s.put('models',model)
        else:
            fixed['manifest']['datasets'][0].update(source='scenario-text',benchmark=dict(
                upstream='google/BIG-bench',task='general_knowledge',official=False,commit='b'*40,
                attribution='BIG-bench authors',repository_license='Apache-2.0',sha256='a'*64,
                protocol='dab-choice-letter-v1',execution='text-only'))
        for row in fixed['results']:
            row.update(dataset_name='db0',model_name=row['model_id'],cost=.12 if row['model_id']=='b' else .1)
        fixed.update(name='Fixed report',stats=stats(fixed['results']),created_at=s.now())
        s.put('experiments',fixed)
    s.patch('models','default',dict(secret=s.protect('synthetic'),base_url='http://127.0.0.1:1/v1',
        version='judge-v1',input_price=1,output_price=2,price_configured=True))
    calls=[]
    def local_judge(model,messages,*args,**kwargs):
        calls.append(True)
        if isinstance(messages[-1]['content'],list):
            assert len(messages[-1]['content'])==3
            return dict(content='{"答案":"1234.00"}'),dict(prompt_tokens=120,completion_tokens=10)
        if kwargs.get('tools'):
            from tests.test_tool_tasks import respond
            if len(messages)==2:
                return respond('lookup',order='O-17')
            assert 'S-4' in messages[-1]['content']
            return respond('stock',sku='S-4')
        if model.get('private_endpoint'):
            return dict(content='OK'),{}
        if 'Start the response with' in messages[-1]['content']:
            return dict(content='OK' if len(messages)==2 else 'Fruit:plum'),dict(prompt_tokens=10,completion_tokens=2)
        if messages[0]['content'].startswith('internal-version-'):
            return dict(content='8' if messages[0]['content'].endswith('two') else '7'),dict(prompt_tokens=8,completion_tokens=1)
        return reply(messages)
    client.api_call=local_judge
    from dataforge.evaluation import engine
    s.put('datasets',dict(id='test-text',name='Test text',source='scenario-text',databases={},
        tasks=[dict(id='Q',question='What is 2 + 6?',validator='exact',expected='8',tags=[])]))
    engine.start_worker()
    with Server(('127.0.0.1',0),Handler) as server:
        server.operations.path='fixture-only'
        def control(key,user,action,data):
            choices=[dict(id=name,label=name,host='127.0.0.1',user='runner',port=2222+i,scope='sandbox',group='orders',
                revision='v1',sftp_only=bool(i),root='/work/'+name,python='python3',fingerprint='test-'+name)
                for i,name in enumerate(('east','west'))]
            if action=='targets':
                return dict(targets=choices)
            if action=='connect':
                assert set(data)=={'target','revision'} and data['revision']=='v1'
                return dict(next(row for row in choices if row['id']==data['target']),session=data['target'])
            if action=='sample':
                assert data['session']=='east'
                return dict(time=1,system='East Linux',gpus=[])
            if action=='events':
                return dict(items=[dict(at=1,target=data['session'],action='connect',success=True)])
            if action=='list':
                return dict(entries=[dict(directory=False,name=data['session']+'.csv',size=10,modified=1)])
            return {}
        server.operations.request=control
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        print(server.server_port,flush=True)
        for line in sys.stdin:
            if line.strip()=='flow-table':
                import base64,secrets
                from dataforge.platform.access import ProjectContext
                from dataforge.platform import projects
                from dataforge.assets import files
                ctx=ProjectContext('admin-test',True,False)
                pid=projects.index(ctx)['projects'][0]['id']
                raw='id,amount\\n'+''.join(f'{i},7\\n' for i in range(1001))
                body=dict(project_id=pid,revision=1,name='Synthetic prices',format='csv',content=base64.b64encode(raw.encode()).decode())
                preview=files.preview(ctx,body)
                saved=files.save(ctx,dict(body,review=preview['review'],base_version=preview['base_version'],submission_id=secrets.token_hex(16)))
                print(saved['version_id'],flush=True)
            elif line.strip()=='rotate-endpoint':
                s.patch('models','b',dict(version='revision-changed'))
                print('rotated',flush=True)
            elif line.strip()=='pdf':
                from tests.test_invoice_import import sample
                print(sample()['files'][0]['content'],flush=True)
            else:
                print(len(calls),flush=True)
        server.shutdown()
        thread.join()
`;
async function run(){
  const child=spawn(process.env.PYTHON||'python',['-X','utf8','-c',fixture],{stdio:['pipe','pipe','inherit'],windowsHide:true});
  const lines=createInterface({input:child.stdout})[Symbol.asyncIterator]();
  const errors=[];
  let browser;
  try{
    const password=randomUUID();
    child.stdin.write(password+'\n');
    const port=Number((await lines.next()).value);
    assert.ok(port);
    const base='http://127.0.0.1:'+port;
    browser=await chromium.launch({channel:process.env.DATAFORGE_CHROME_CHANNEL||'chrome'});
    const page=await browser.newPage({viewport:{width:1290,height:850}});
    page.setDefaultTimeout(7000);
    page.on('pageerror',e=>{console.error(e.message);errors.push(e.message);});
    await page.goto(base);
    await page.fill('#username','admin-test');
    await page.fill('#password',password);
    await page.click('#login-submit');
    await page.waitForSelector('.overview');
    const gate=async id=>{
      await page.goto(base+'/#report/compare/'+id.repeat(16));
      await page.click('.report-menu summary');
      await page.click('[data-action=check-report]');
      await page.waitForSelector('#report-check');
    };
    const check=async verdict=>{
      await page.click('#report-check [type=submit]');
      await page.waitForSelector('#check-result [data-verdict='+verdict+']');
    };
    await gate('d');
    await page.check('#check-endpoints');
    await check('failed');
    assert.match(await page.locator('#check-result').innerText(),/平均成本上升 20\.00%/);
    await page.waitForSelector('[data-endpoints=blocked]');
    await page.fill('#report-check [name=cost]','25');
    assert.equal(await page.locator('[data-verdict]').count(),0);
    await page.selectOption('#report-check [name=question]','0');
    await check('passed');
    await page.waitForSelector('[data-endpoints=matched]');
    child.stdin.write('rotate-endpoint\n');
    assert.equal((await lines.next()).value,'rotated');
    await page.setViewportSize({width:360,height:780});
    await check('passed');
    await page.waitForSelector('[data-endpoints=blocked]');
    assert.match(await page.locator('#check-result').innerText(),/连接已变更|Connection changed/);
    assert.ok(await page.locator('#dialog').evaluate(el=>el.scrollWidth<=el.clientWidth));
    await page.setViewportSize({width:1290,height:850});
    const savedRules=page.waitForEvent('download');
    await page.click('#check-save');
    const file=await savedRules;
    const rule=JSON.parse(await require('node:fs/promises').readFile(await file.path(),'utf8'));
    assert.deepEqual(rule.critical_questions,{db0:['0']});
    assert.equal(rule.max_cost_increase_pct,25);
    assert.ok(!('endpoint_check' in rule));
    await page.click('#close-dialog');
    await page.click('#rail .language-switch');
    await page.setViewportSize({width:360,height:780});
    await page.emulateMedia({colorScheme:'dark'});
    await gate('d');
    await check('failed');
    assert.match(await page.locator('#check-result').innerText(),/Average cost increased by 20\.00%/);
    await page.fill('#report-check [name=cost]','');
    await check('passed');
    await page.click('#close-dialog');
    await gate('e');
    assert.equal(await page.locator('#check-endpoints').count(),0);
    await check('review');
    assert.doesNotMatch(await page.locator('#check-result').innerText(),/\p{Script=Han}/u);
    assert.ok(await page.locator('#dialog').evaluate(el=>el.scrollWidth<=el.clientWidth));
    await page.click('#close-dialog');
    await page.locator('.scope-list summary').first().click();
    const evidence=page.locator('[data-benchmark]').first();
    await evidence.waitFor();
    assert.ok((await evidence.innerText()).includes('a'.repeat(64)));
    assert.match(await evidence.innerText(),/dab-choice-letter-v1/);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.setViewportSize({width:1290,height:850});
    await page.click('#rail .language-switch');
    child.stdin.write('calls\n');
    assert.equal(Number((await lines.next()).value),0);
    console.log('PASS regression gate, three outcomes, critical question export and zero model calls');
    await page.goto(base+'/#experiments/'+'a'.repeat(16));
    const first='[data-action=trace][data-id=trial-alpha]';
    await page.click(first);
    await page.click('[data-action=judge]');
    await page.fill('#judge-a','50');
    await page.fill('#judge-b','80');
    const preview=()=>page.click('#judge-form [type=submit]');
    await preview();
    await page.waitForSelector('#judge-budget');
    assert.doesNotMatch(await page.locator('#judge-preview').textContent(),/hidden-reference|private-trace|private-alpha/);
    await page.fill('#judge-rule-0','是否准确');
    assert.equal(await page.locator('#judge-budget').count(),0);
    await preview();
    await page.waitForSelector('#judge-consent');
    child.stdin.write('calls\n');
    assert.equal((await lines.next()).value,'0');
    let attempts=0;
    await page.route('**/api/judge/confirm',async route=>{
      attempts++;
      const response=await route.fetch();
      assert.ok(response.ok(),String(response.status()));
      await route.abort('failed');
    });
    await page.check('#judge-consent');
    await page.click('#judge-submit [type=submit]');
    await page.waitForSelector('[data-judged=done] summary');
    await page.click('[data-judged=done] summary');
    const scored=await page.locator('[data-judged=done]').innerText();
    assert.match(scored,/55 \/ 100/);
    assert.match(scored,/85 \/ 100/);
    assert.doesNotMatch(scored,/never-show/);
    await page.setViewportSize({width:360,height:800});
    await page.emulateMedia({colorScheme:'dark'});
    assert.ok(await page.locator('#dialog').evaluate(el=>el.scrollWidth<=el.clientWidth));
    await page.click('#judge-refresh');
    await page.waitForSelector('#judge-refresh:enabled');
    child.stdin.write('calls\n');
    assert.equal((await lines.next()).value,'2');
    assert.equal(attempts,1);
    assert.deepEqual(errors,[]);
    console.log('PASS no judge call before consent, swapped scores, lost response, read-only recovery, dark mobile');
    await page.click('#close-dialog');
    await page.setViewportSize({width:1280,height:850});
    const post=async(path,body)=>{
      const result=await page.evaluate(async({path,body})=>{
        const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-DAB-Client':'web'},body:JSON.stringify(body)});
        return response.json();
      },{path,body});
      assert.ok(!result.error,result.error);
      return result;
    };
    const accounts=[['rater-a',randomUUID()],['rater-b',randomUUID()]];
    const {project_id}=await post('/api/projects/create',{name:'review-team'});
    for(const [i,[username,password]] of accounts.entries()){
      await post('/api/users/create',{username,password});
      await post('/api/projects/grant',{project_id,username,permissions:['evaluate'],revision:i+1});
    }
    await page.click(first);
    await page.click('[data-action=blind]');
    for(const [username] of accounts)await page.check('[name=reviewers][value="'+username+'"]');
    await page.click('#blind-config [type=submit]');
    await page.click('#blind-publish');
    await page.locator('#blind-preview').filter({hasText:'已发起'}).waitFor();
    await page.click('#close-dialog');
    const panel=async tab=>{
      tab.on('dialog',d=>d.accept());
      await tab.goto(base+'/#settings');
      await tab.click('[data-open=items]');
      await tab.selectOption('#project-select',{label:'review-team'});
      await tab.click('[data-project=blind]');
      await tab.click('[data-ballot] summary');
    };
    const reviewers=[];
    for(const [username,pw] of accounts){
      const tab=await browser.newPage({viewport:{width:360,height:810},colorScheme:'dark'});
      tab.on('pageerror',e=>errors.push(e.message));
      tab.setDefaultTimeout(7000);
      await tab.goto(base);
      await tab.fill('#username',username);
      await tab.fill('#password',pw);
      await tab.click('#login-submit');
      await tab.waitForSelector('.overview');
      const response=tab.waitForResponse(r=>r.url().endsWith('/api/projects/blind'));
      await panel(tab);
      assert.doesNotMatch(await (await response).text(),/alpha|beta|trial-|private|hidden-reference|rater-/);
      assert.ok(await tab.locator('#dialog').evaluate(el=>el.scrollWidth<=el.clientWidth));
      const choice=await tab.locator('[data-ballot] pre').first().textContent()==='8'?'a':'b';
      await tab.click('[data-project=vote-'+choice+']');
      await tab.waitForSelector('.project-saved');
      assert.equal(await tab.locator('[data-project=vote-a]').count(),0);
      assert.equal(await tab.locator('[data-revealed]').count(),0);
      reviewers.push(tab);
    }
    await panel(page);
    await page.click('[data-project=blind-reveal]');
    await page.waitForSelector('.project-saved');
    for(const tab of reviewers){
      await tab.click('[data-project=refresh]');
      await tab.waitForSelector('[data-revealed]',{state:'attached'});
      await tab.click('[data-ballot] summary');
      assert.match(await tab.locator('[data-ballot]').innerText(),/100(?:\.0+)?%/);
      assert.match(await tab.locator('[data-revealed]').innerText(),/beta/);
    }
    child.stdin.write('calls\n');
    assert.equal((await lines.next()).value,'2');
    assert.deepEqual(errors,[]);
    console.log('PASS two independent anonymous reviewers, locked ballots and delayed identity reveal');
    await page.click('#close-dialog');
    await page.goto(base+'/#experiments');
    await page.click('[data-action=prompt-versions]');
    await page.fill('#prompt-name','text snapshots');
    for(const v of ['one','two']){
      await page.fill('#prompt-system','internal-version-'+v);
      await page.fill('#prompt-note',v);
      await page.click('#prompt-save [type=submit]');
      await page.waitForFunction(version=>document.querySelector('#prompt-change')?.textContent.endsWith(version),v);
    }
    await page.selectOption('#prompt-model','default');
    await page.selectOption('#prompt-dataset','test-text');
    await page.click('#prompt-test [type=submit]');
    await page.waitForSelector('#prompt-consent');
    assert.equal(await page.locator('#prompt-plan pre').count(),2);
    assert.match(await page.locator('#prompt-plan').textContent(),/What is 2 \+ 6/);
    const denied=await reviewers[0].evaluate(async()=>(await fetch('/api/prompts/list',{method:'POST',
        headers:{'Content-Type':'application/json','X-DAB-Client':'web'},body:'{}'})).status);
    assert.equal(denied,403);
    await page.check('#prompt-consent');
    const accepted=page.waitForResponse(r=>r.url().endsWith('/api/prompts/confirm'));
    await page.click('#prompt-confirm [type=submit]');
    const response=await accepted;
    assert.ok(response.ok(),String(response.status()));
    const batch=await response.json();
    assert.equal(batch.experiments.length,2);
    assert.doesNotMatch(JSON.stringify(batch),/internal-version/);
    await page.waitForURL('**/#experiments/'+batch.experiments[0].id);
    await page.waitForFunction(async id=>(await (await fetch('/api/experiments/'+id)).json()).status==='completed',batch.experiments[1].id);
    await page.click('[data-action=prompt-comparison]');
    await page.waitForSelector('#prompt-deltas');
    assert.equal(await page.locator('#prompt-deltas dd').first().textContent(),'1');
    child.stdin.write('calls\n');
    assert.equal((await lines.next()).value,'4');
    assert.deepEqual(errors,[]);
    console.log('PASS private prompt versions, shared budget, two queue tasks and comparison');
    await page.click('#close-dialog');
    await page.goto(base+'/#models');
    await page.click('[data-action=add-model]');
    const modelForm=page.locator('.connection-form');
    for(const [name,value] of Object.entries({base_url:'http://127.0.0.1:1/v1',model:'local-97',api_key:'dummy-test-97'})){
      await modelForm.locator('[name='+name+']').fill(value);
    }
    await modelForm.locator('details').first().locator('summary').click();
    await modelForm.locator('[name=version]').fill('revision-7');
    await page.click('#private-profile summary');
    await page.selectOption('#private-scope','loopback');
    await page.fill('#private-context','4096');
    await page.check('#private-stream');
    await page.check('#private-usage');
    await modelForm.locator('[type=submit]').click();
    const row=page.locator('.connection-row').filter({hasText:'local-97'});
    await row.waitFor();
    assert.match(await row.innerText(),/4096/);
    page.removeAllListeners('dialog');
    const seen=[];
    page.on('dialog',d=>{seen.push(d.message());return seen.length===3?d.accept():d.dismiss();});
    await row.locator('[data-action=benchmark-model]').click();
    await page.click('#benchmark-form [type=submit]');
    await page.click('#close-dialog');
    await row.locator('[data-action=test-model]').click();
    child.stdin.write('calls\n');
    assert.equal((await lines.next()).value,'4');
    assert.equal(seen.length,2);
    assert.match(seen[0],/revision-7/);
    await row.locator('[data-action=test-model]').click();
    await row.locator('.test-state.success').waitFor();
    assert.match(await row.innerText(),/费用未知|Cost unknown/);
    assert.doesNotMatch(await row.innerText()+seen.join(''),/dummy-test-97/);
    child.stdin.write('calls\n');
    assert.equal((await lines.next()).value,'5');
    assert.deepEqual(errors,[]);
    console.log('PASS private connection, benchmark refusal, consent and unknown cost');
    await page.goto(base+'/#experiments');
    await page.click('[data-action=dialogues]');
    await page.selectOption('#dialogue-model','default');
    await page.fill('#dialogue-budget','0.1');
    for(const [i,values] of [['Remember plum','OK','','OK'],['What fruit?','Fruit:','plum','Fruit:plum']].entries()){
      const turn=page.locator('#dialogue-turns fieldset').nth(i);
      for(const [j,k] of ['question','prefix','memory','goal'].entries())await turn.locator('[name='+k+']').fill(values[j]);
    }
    await page.click('#dialogue-plan [type=submit]');
    await page.waitForSelector('#dialogue-consent');
    child.stdin.write('calls\n');
    assert.equal((await lines.next()).value,'5');
    await page.route('**/api/dialogues/next',async route=>{
      const r=await route.fetch();
      assert.ok(r.ok());
      await route.abort('failed');
    },{times:1});
    await page.check('#dialogue-consent');
    await page.click('#dialogue-next');
    await page.waitForSelector('[data-dialogue=ready]');
    await page.click('#close-dialog');
    await page.click('[data-action=dialogues]');
    await page.click('[data-dialogue-read]');
    await page.waitForSelector('[data-dialogue=ready]');
    child.stdin.write('calls\n');
    assert.equal((await lines.next()).value,'6');
    await page.check('#dialogue-consent');
    await page.click('#dialogue-next');
    await page.waitForSelector('[data-dialogue=done]');
    assert.match(await page.innerText('#dialogue-scores'),/100%.*100%.*100%/s);
    assert.equal(await page.locator('#dialogue-next').count(),0);
    child.stdin.write('calls\n');
    assert.equal((await lines.next()).value,'7');
    assert.deepEqual(errors,[]);
    console.log('PASS multi-turn dialogue, one lost response, history, explicit next turn and grades');
    await page.click('#close-dialog');
    await page.click('[data-action=dialogues]');
    await page.click('#tool-section summary');
    await page.fill('#tool-plan [name=budget]','0.1');
    await page.click('#tool-plan [type=submit]');
    await page.waitForSelector('[data-dialogue=preview]');
    assert.ok(await page.isDisabled('#dialogue-next'));
    for(const status of ['ready','done']){
      await page.check('#dialogue-consent');
      await page.click('#dialogue-next');
      await page.waitForSelector('[data-dialogue='+status+']');
    }
    assert.match(await page.innerText('#tool-scores'),/100%.*100%.*100%/s);
    await page.click('#tool-replay');
    await page.waitForSelector('#tool-result:not(:empty)');
    await page.click('#dialogue-back');
    await page.locator('[data-dialogue-read]').filter({hasText:'Agent'}).first().click();
    await page.waitForSelector('#tool-replay');
    assert.doesNotMatch(await page.innerText('#dialogue-root'),/private-id/);
    child.stdin.write('calls\n');
    assert.equal((await lines.next()).value,'9');
    await page.click('#close-dialog');
    console.log('PASS Agent mock tool permissions, step confirmation, score, history and offline replay');
    page.removeAllListeners('dialog');
    await page.goto(base+'/#datasets');
    await page.click('.import-menu summary');
    await page.click('[data-action=visual-qa]');
    child.stdin.write('pdf\n');
    await page.setInputFiles('#visual-file',{name:'test.pdf',mimeType:'application/pdf',buffer:Buffer.from((await lines.next()).value,'base64')});
    await page.waitForSelector('#visual-pages canvas');
    assert.equal(await page.locator('#visual-pages canvas').count(),2);
    await page.fill('#modal-form [name=title]','Synthetic document QA');
    await page.fill('#modal-form [name=question]','What is the total?');
    await page.selectOption('#modal-form [name=kind]','money');
    await page.fill('#modal-form [name=answer]','1234.00');
    await page.check('#modal-form [name=allow_images]');
    await page.check('#modal-form [name=reviewed]');
    await page.locator('#visual-pages [data-box=crop]').first().fill('0,0,120,80');
    assert.equal(await page.isChecked('#modal-form [name=reviewed]'),false);
    await page.locator('#visual-pages [data-box=evidence]').last().fill('10,10,100,80');
    await page.check('#modal-form [name=reviewed]');
    await page.click('#modal-form [type=submit]');
    const qaRow=page.locator('.ds-item').filter({hasText:'Synthetic document QA'});
    await qaRow.locator('[data-action=run-dataset]').click();
    assert.ok(await page.locator('#ocr-instructions').evaluate(el=>el.readOnly));
    const confirms=[];
    page.on('dialog',d=>{confirms.push(d.message());return confirms.length===1?d.dismiss():d.accept();});
    await page.click('#modal-form [type=submit]');
    await page.waitForSelector('#form-error:not(:empty)');
    assert.match(confirms[0],/2 页/);
    child.stdin.write('calls\n');
    assert.equal((await lines.next()).value,'9');
    await page.click('#modal-form [type=submit]');
    await page.waitForSelector('.ocr-metrics');
    assert.match(await page.innerText('.ocr-metrics'),/100/);
    child.stdin.write('calls\n');
    assert.equal((await lines.next()).value,'10');
    console.log('PASS two-page PDF QA, crop and evidence, renewed consent, one local vision call, typed scoring');
    await page.goto(base+'/#assistant');
    await page.click('[data-action=assistant-connect]');
    await page.selectOption('#agent-project',{index:1});
    assert.equal(await page.isVisible('#agent-general'),false);
    await page.click('#assistant-issue');
    await page.waitForSelector('#agent-secret');
    await page.click('#close-dialog');
    await page.click('[data-action=assistant-connect]');
    await page.selectOption('#assistant-project',{index:1});
    await page.click('#assistant-project-start');
    await page.waitForSelector('#assistant-sync:text("项目只读")');
    assert.ok(await page.isDisabled('#assistant-mention'));
    await page.click('[data-action=assistant-reset]');
    await page.waitForSelector('#assistant-mention:enabled');
    console.log('PASS isolated project grant, DSH project mode and reset');
    child.stdin.write('flow-table\n');
    const source=(await lines.next()).value;
    await page.click('[data-action=assistant-connect]');
    await page.selectOption('#agent-project',{index:1});
    await page.check('#agent-flow');
    await page.click('#assistant-issue');
    const secret=await page.inputValue('#agent-secret');
    await page.click('#close-dialog');
    const tool=async(name,input)=>{
      const response=await fetch(base+'/api/v1/tools/'+name,{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+secret},body:JSON.stringify(input)});
      assert.equal(response.status,200);
      return response.json();
    };
    await tool('flow_draft',{source,version:0,columns:['amount'],deduplicate:true,name:'Amounts'});
    for(const [operation,version,limit] of [['increase',1,1300],['run',2,0],['publish',2,0]]){
      const pending=await tool('request_flow',{operation,version,limit});
      assert.equal(pending.status,'pending');
      await page.reload();
      await page.click('#assistant-inbox');
      await page.click('[data-action=assistant-review]');
      await page.waitForSelector('#modal-form .assistant-facts');
      assert.match(await page.innerText('#modal-form'),/Synthetic prices/);
      assert.match(await page.innerText('#modal-form'),/0 美元/);
      await page.click('#modal-form [type=submit]');
      await page.waitForSelector('#modal-form',{state:'hidden'});
    }
    const flow=await tool('flow_status',{});
    assert.equal(flow.state,'published');
    assert.equal(flow.output_rows,1);
    child.stdin.write('calls\n');
    assert.equal((await lines.next()).value,'10');
    console.log('PASS independent row increase, run and publication via browser-only flow approvals');
    await page.goto(base+'/#operations');
    for(const name of ['east','west']){
      await page.waitForSelector('#ops-destination');
      await page.selectOption('#ops-destination',name);
      assert.match(await page.innerText('#ops-identity'),new RegExp('test-'+name));
      await page.fill('#ops-password',password);
      await page.click('#ops-login button');
      await page.waitForSelector('#ops-live');
      if(name==='east'){
        await page.waitForSelector('#ops-system:text("East Linux")');
        const readings=await page.evaluate(()=>{
          const original=state.training,metrics=opsMetrics();
          const uuid='GPU-12345678-aaaa-bbbb-cccc-123456789000';
          const card={name:'Test',index:'0',uuid,load:37,memory:[10,100]};
          const read=(time,cpu,network,gpus)=>{
            metrics({system:'East Linux',time,cpu,network,gpus});
            return document.querySelector('#ops-stats').textContent.replace(/\s+/g,' ').trim();
          };
          try{
            state.training={worker:{gpu_uuid:uuid}};
            read(1,[200,100],[5,10],[card]);
            const valid=read(5,[300,125],[45,90],[card]);
            const repeated=read(9,[400,10],[1,2],[card,{...card,index:'1'}]);
            const backwards=read(7,[300,5],[0,0],[card,{...card,uuid:uuid.slice(0,-1)+'1'}]);
            const recovered=read(11,[400,35],[40,80],[card]);
            metrics(null);
            return {valid,repeated,backwards,recovered,cleared:document.querySelector('#ops-stats').textContent};
          }finally{state.training=original;}
        });
        assert.match(readings.valid,/CPU75.0%.*接收10 B\/s.*发送20 B\/s.*训练容器同一设备/);
        for(const invalid of [readings.repeated,readings.backwards]){
          assert.doesNotMatch(invalid,/训练容器同一设备|与训练设备不同|B\/s|CPU\d/);
          assert.match(invalid,/无法核对训练设备/);
        }
        assert.match(readings.recovered,/CPU70.0%.*接收10 B\/s.*训练容器同一设备/);
        assert.equal(readings.cleared,'');
        console.log('PASS reset counters, duplicate GPU identities, clock rollback and recovery');
        await page.click('[data-ops-tab=files]');
      }else{
        assert.equal(await page.locator('[data-ops-tab=shell]:visible').count(),0);
        assert.doesNotMatch(await page.innerText('#ops-live'),/east|East Linux/);
      }
      await page.waitForSelector('[data-file]:text("'+name+'.csv")');
      await page.click('#ops-events summary');
      await page.click('#ops-events-refresh');
      await page.waitForSelector('#ops-event-list p');
      assert.match(await page.innerText('#ops-event-list'),new RegExp(name));
      await page.click('#ops-off');
      await page.waitForSelector('#ops-gate');
      assert.equal(await page.textContent('#ops-event-list'),'');
    }
    assert.deepEqual(errors,[]);
    console.log('PASS target groups, host identity, events, disconnect, SFTP-only switch and clean buffers');
  }finally{child.stdin.end();await browser?.close();}
}
run().catch(error=>{console.error(error);process.exitCode=1;});
