'use strict';

// Two independent logins, migrated disposable databases, synthetic CSV, no model requests.
const {spawn}=require('node:child_process');
const {createInterface}=require('node:readline');
const {randomUUID}=require('node:crypto');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');

const fixture=`
import os, sys, tempfile, threading, json
from contextlib import ExitStack
for key in tuple(os.environ):
    if key.startswith(('DATAFORGE_', 'DAB_')) and key!='DATAFORGE_TEST_PG_BIN':
        del os.environ[key]
with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as landing, tempfile.TemporaryDirectory() as staging:
    os.environ.update(DATAFORGE_DATA_DIR=folder, DATAFORGE_TRAINING_DIR=folder)
    from dataforge import storage
    from dataforge.platform import migrate
    from dataforge.training.queue import Queue
    from dataforge.web.auth import Accounts
    from dataforge.web.server import Server, Handler
    storage.seed()
    storage.patch('models','default',dict(secret=storage.protect('synthetic'),base_url='http://127.0.0.1:1/v1'))
    storage.patch('models','default',dict(version='synthetic-v1',price_configured=True,input_price=1,output_price=2))
    from dataforge.models import client
    def advice(model,messages,**kwargs):
        assert 'Review this training failure' in messages[0]['content'] and not kwargs.get('tools')
        return dict(content='Review the worker.'),dict(prompt_tokens=10,completion_tokens=3)
    client.api_call=advice
    accounts = Accounts(storage.DATA, 8771)
    accounts.reset('admin-test', sys.stdin.readline().strip())
    queue = Queue(folder)
    migrate.change('upgrade', accounts.path, queue.path)
    with ExitStack() as stack, Server(('127.0.0.1', 0), Handler) as app:
        thread = threading.Thread(target=app.serve_forever, daemon=True)
        thread.start()
        print(app.server_port, flush=True)
        for line in sys.stdin:
            if line.strip()=='sqlite-upload':
                import sqlite3,base64
                with sqlite3.connect(':memory:') as db:
                    db.execute('create table orders(id text,amount real)')
                    db.execute("insert into orders values('000078',102.7)")
                    db.execute('create table other(id text)')
                    print(base64.b64encode(db.serialize()).decode(),flush=True)
                db.close()
                continue
            if line.strip()=='nodes':
                from dataforge.platform import nodes, projects
                from dataforge.platform.access import ProjectContext
                from dataforge.training import node_report
                admin=ProjectContext('admin-test',True,False)
                pid=projects.index(admin)['projects'][0]['id']
                os.environ['DATAFORGE_NODE_REPORT_DIR']=folder
                for i in range(2):
                    ticket=storage.DATA/('identity-'+str(i))
                    nodes.issue(admin,pid,'test node',ticket)
                    node_report.publish(storage.DATA,json.loads(ticket.read_text()),'box-'+str(i),
                        'test' if not i else 'other',dict(cpus=2,torch='simulated',memory=4096,memory_used=i*1024))
                print('reported',flush=True)
                continue
            if line.strip()=='cpu':
                from dataforge.platform import leases
                from dataforge.training import cpu_node
                admin=ProjectContext('admin-test',True,False)
                pid=projects.index(admin)['projects'][0]['id']
                with storage.connect() as db:
                    source=db.execute('SELECT version FROM project_files WHERE project=? ORDER BY rowid DESC',(pid,)).fetchone()[0]
                identity=storage.DATA/'cpu-id'
                node=nodes.issue(admin,pid,'cpu',identity)
                root=storage.DATA/'cpu-exchange'
                (root/node).mkdir(parents=True)
                agent=cpu_node.Agent(root/node,json.loads(identity.read_text()),128)
                key=leases.submit(admin,pid,source,'amount')
                for _ in range(2):
                    agent.step()
                    leases.tick(admin,pid,root)
                assert leases.status(admin,pid,key)['result']['mean']==79.5
                print('cpu-done',flush=True)
                continue
            if line.strip()=='flows':
                from tests.test_etl import Scheduler, ThreadingHTTPServer
                scheduler=ThreadingHTTPServer(('127.0.0.1',0),Scheduler)
                scheduler.calls=[]
                scheduler.identity=dict(userName='reader',tenantCode='orders')
                scheduler.error=scheduler.drop=scheduler.redirect=False
                scheduler.instance=dict(id=91,projectCode=123,workflowDefinitionCode=456,workflowDefinitionVersion=2,state='STOP',workerGroup='isolated',tenantCode='orders')
                scheduler.definition=dict(workflowDefinition=dict(code=456,projectCode=123,version=2,releaseState='ONLINE',
                    globalParams=json.dumps([dict(prop=k,direct='IN',type='VARCHAR') for k in ('dab_date','dab_run_id')])),
                    taskDefinitionList=[dict(code=678,version=1,projectCode=123,workerGroup='isolated',failRetryTimes=0,
                        taskType='SEATUNNEL',taskParams='synthetic')])
                threading.Thread(target=scheduler.serve_forever,daemon=True).start()
                config=storage.DATA/'scheduler.json'
                config.write_text(json.dumps(dict(url=f'http://127.0.0.1:{scheduler.server_port}/dolphinscheduler',
                    token='never-display-token',project=123,workflows=[dict(id='orders',name='Orders',code=456,version=2,columns=['amount'])])))
                mapping=storage.DATA/'mapping.json'
                mapping.write_text(json.dumps({pid:dict(config=str(config),landing=landing,worker='isolated',service='reader',tenant='orders')}))
                os.environ['DATAFORGE_ETL_PROJECTS_FILE']=str(mapping)
            if line.strip().startswith('template '):
                meta=json.loads(config.read_text())
                meta['workflows'][0].update(selection=line.strip().split()[1],version=3,columns=['total'])
                config.write_text(json.dumps(meta))
                current=json.loads(mapping.read_text())
                current[pid]['staging']=staging
                mapping.write_text(json.dumps(current))
                scheduler.definition['workflowDefinition']['version']=3
                raw='# DAB-SELECT '+line.strip().split()[1]+'\\nsource { LocalFile { path = "/inputs/$'+'{dab_run_id}/0.csv" } }\\nsink { LocalFile { path = "/exchange/$'+'{dab_run_id}" } }'
                scheduler.definition['taskDefinitionList'][0]['taskParams']=json.dumps(dict(rawScript=raw,startupScript='seatunnel.sh'))
            if line.strip()=='failed-worker':
                scheduler.instance.update(state='FAILURE',workflowDefinitionVersion=3)
            if line.strip()=='received':
                from pathlib import Path
                folder_out=Path(landing)/scheduler.params['dab_run_id']
                folder_out.mkdir()
                (folder_out/'result.csv').write_bytes(b'total\\n183.55\\n')
                scheduler.instance.update(state='SUCCESS',workflowDefinitionVersion=3)
                scheduler.tasks=[dict(id=9,taskCode=678,taskDefinitionVersion=1,workflowInstanceId=91,projectCode=123,
                    workerGroup='isolated',taskType='SEATUNNEL',state='SUCCESS')]
            if line.strip()=='sources':
                with storage.connect() as db:
                    pid,version=db.execute('SELECT project,version FROM project_files LIMIT 1').fetchone()
                path=storage.DATA/'sources.json'
                path.write_text(json.dumps(dict(endpoints={},sources=[dict(id='orders',name='Order sheet',
                    kind='file',project=pid,connector='project_csv',version=version,tables={'records':['amount']})])))
                os.environ['DATAFORGE_SOURCES_FILE']=str(path)
            if line.strip()=='computing':
                from dataforge.ingestion import isolation
                from dataforge.platform.access import ProjectContext
                pending=isolation.claim(ProjectContext('researcher',False,False),pid,'transform')
                local_job=pending.__enter__()
            if line.strip()=='cancelled':
                assert local_job.cancelled
                try:
                    pending.__exit__(None,None,None)
                except ValueError:
                    pass
            if line.strip()=='writeback':
                from dataforge.ingestion import writeback
                from pathlib import Path
                sink=Path(stack.enter_context(tempfile.TemporaryDirectory()))/'sink.sqlite'
                target=writeback.create(sink,['id','amount'],'id')
                approved=storage.DATA/'output.json'
                approved.write_text(json.dumps([dict(id=target,project=pid,name='Orders sink',path=str(sink),writers=['researcher'])]))
                os.environ['DATAFORGE_WRITEBACK_FILE']=str(approved)
            if line.strip()=='http-source':
                from tests.test_http_source import API,ThreadingHTTPServer
                import secrets
                srv=stack.enter_context(ThreadingHTTPServer(('127.0.0.1',0),API))
                srv.mode='ok'
                srv.authorized=[]
                srv.calls=[]
                srv.token=secrets.token_hex(24)
                threading.Thread(target=srv.serve_forever,daemon=True).start()
                stack.callback(srv.shutdown)
                target=dict(scheme='http',host='127.0.0.1',port=srv.server_port,path='/orders')
                cfg=json.loads(path.read_text())
                cfg['endpoints']['local']=target
                cfg['sources'].append(dict(id='api',name='HTTP orders',project=pid,kind='api',connector='http',endpoint='local',
                    credentials=['http_read'],tables={'records':['buyer','amount']},key='buyer',interval_ms=100))
                path.write_text(json.dumps(cfg))
                vault=storage.DATA/'pg-vault.json'
                tokens=json.loads(vault.read_text()) if vault.exists() else {}
                tokens['http_read']=dict(target=target,token=srv.token)
                from tests.test_object_source import service
                bucket=stack.enter_context(service())
                threading.Thread(target=bucket.serve_forever,daemon=True).start()
                stack.callback(bucket.shutdown)
                objects=dict(host='127.0.0.1',scheme='http',port=bucket.server_port,bucket='orders-test',prefix='daily/')
                cfg['endpoints']['objects']=objects
                cfg['sources'].append(dict(id='objects',name='Daily orders',project=pid,kind='object',connector='gcs',endpoint='objects',
                    credentials=['object_read'],tables={'records':['buyer','amount']}))
                path.write_text(json.dumps(cfg))
                tokens['object_read']=dict(target=objects,token=bucket.token)
                vault.write_text(json.dumps(tokens))
                os.environ['DATAFORGE_SOURCE_SECRETS']=str(vault)
            if line.strip()=='postgres':
                from tests import pg_fixture
                target,passwords,conn=stack.enter_context(pg_fixture.cluster())
                vault=storage.DATA/'pg-vault.json'
                vault.write_text(json.dumps({'reader':dict(user='first_reader',password=passwords['first_reader'],target=target)}))
                os.environ['DATAFORGE_SOURCE_SECRETS']=str(vault)
                cfg=json.loads(path.read_text())
                cfg['endpoints']['pg']=target
                conn.execute("ALTER TABLE public.orders ADD COLUMN changed timestamptz NOT NULL DEFAULT '2026-01-01 08:00+08', ADD COLUMN removed boolean NOT NULL DEFAULT FALSE")
                cfg['sources'].append(dict(id='warehouse',project=pid,name='Warehouse',kind='warehouse',
                    connector='postgres',endpoint='pg',credentials=['reader'],tables={'public.orders':['amount']}))
                cfg['sources'].append(dict(id='changes',project=pid,name='Changes',kind='database',
                    connector='postgres',endpoint='pg',credentials=['reader'],tables={'public.orders':['buyer','amount','changed','removed']}))
                path.write_text(json.dumps(cfg))
            if line.strip() in ('weights','log-more'):
                from dataforge.training import node_logs
                reporter=json.loads((storage.DATA/'identity-0').read_text())
                node_report.publish(storage.DATA,reporter,'box-0','test',dict(cpus=2,torch='simulated'))
                node_logs.append(storage.DATA,reporter,'box-0','test','a'*32,
                    'started' if line.strip()=='weights' else 'done',dict(password='private-credential',epoch=1))
            if line.strip()=='weights':
                with queue.open(True) as db:
                    key,digest=db.execute("SELECT id,sha256 FROM datasets WHERE owner=''").fetchone()
                    import hashlib
                    config=dict(device='cpu',name='Test weights',source='dataset',dataset_id=key,sha256=digest,algorithm='ridge_classifier')
                    db.execute("""INSERT INTO jobs(id,owner,status,created,config,artifact)
                        VALUES('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa','','done',1,?,?)""",(json.dumps(config),b'synthetic'))
                    explanation=dict(baseline=.9,samples=24,repeats=5,seed=42,metric='accuracy',
                        permutation=[dict(name='amount',formula=dict(op='multiply',left='price',right='units'),mean=.42,std=.01)],
                        shap=dict(class_index=1,base=.5,output=.9,terms=[dict(name='amount',value=.4)]))
                    from dataforge.training import provenance
                    proof=dict(recipe=provenance.digest(config),artifact=hashlib.sha256(b'synthetic').hexdigest(),image='fixture',runtime={},cpu_rows=4,
                        data=digest,split='c'*64,seed=42,code=provenance.source_hash(),schema='f'*64,width=1,processing='e'*64,metric='accuracy',score=.9,task='classification')
                    db.execute('UPDATE jobs SET validation=? WHERE id=?',(json.dumps(dict(classes=['no','yes'],explanation=explanation,provenance=proof)),'a'*32))
                    report=dict(name='Holdout',task='classification',samples=1,algorithm='ridge_classifier',metrics=dict(accuracy=1),
                        job_id='a'*32,dataset_id=key,data_sha256=digest,model_sha256=hashlib.sha256(b'synthetic').hexdigest())
                    db.execute("INSERT INTO assessments VALUES(?,'',2,?,?,?)",('b'*32,json.dumps(report),json.dumps(report),'{}'))
            if line.strip().startswith('interrupt '):
                failed=line.strip().split()[1]
                with queue.open(True) as db:
                    db.execute("UPDATE jobs SET status='running' WHERE id=? AND status='queued'",(failed,))
                queue.save_epoch(failed,2,b'synthetic-test-state')
                queue.finish(failed,'interrupted')
            queue.heartbeat('test', dict(project_jobs=True, epoch_control=True, algorithms=['ridge_classifier','random_forest'],
                                         resource_limits=dict(cpus=128,memory_mib=128537,vram_mib=0),
                                         environment=dict(name='orders-cpu',kind='venv',python='3.12',id='3'*64),
                                         torch='test', gpu=None))
            print('online', flush=True)
        app.shutdown()
        thread.join()
`;

async function main(){
  const child=spawn(process.env.PYTHON||'python',['-X','utf8','-c',fixture],{
    stdio:['pipe','pipe','inherit'],windowsHide:true
  });
  const lines=createInterface({input:child.stdout})[Symbol.asyncIterator]();
  let browser;
  try{
    const password=randomUUID(),memberPassword=randomUUID();
    child.stdin.write(password+'\n');
    const port=Number((await lines.next()).value);
    assert.ok(port>0,'Temporary server failed to start');
    const base='http://127.0.0.1:'+port;
    browser=await chromium.launch({channel:process.env.DATAFORGE_CHROME_CHANNEL});
    const errors=[];
    const login=async (username,secret,width)=>{
      const page=await browser.newPage({viewport:{width,height:810},colorScheme:width<500?'dark':'light'});
      page.setDefaultTimeout(12000);
      page.on('pageerror',e=>errors.push(e.message));
      page.on('dialog',d=>d.accept());
      await page.goto(base);
      await page.fill('#username',username);
      await page.fill('#password',secret);
      await page.click('#login-submit');
      await page.waitForSelector('.overview');
      await page.click('.overview [data-open=upload]');
      await page.waitForSelector('#project-upload');
      await page.click('#close-dialog');
      await page.goto(base+'/#settings');
      await page.waitForSelector('[data-open=items]');
      return page;
    };
    const admin=await login('admin-test',password,1320);
    child.stdin.write('nodes\n');
    assert.equal((await lines.next()).value,'reported');
    await admin.click('[data-open=items]');
    await admin.click('[data-project=nodes]');
    await admin.waitForSelector('#project-nodes [data-node]');
    assert.equal(await admin.locator('#project-nodes [data-node]').count(),2);
    const readings=await admin.locator('#project-nodes').getByRole('meter',{name:'容器内存'}).evaluateAll(
      nodes=>nodes.map(n=>Number(n.getAttribute('aria-valuenow'))).sort((a,b)=>a-b));
    assert.deepEqual(readings,[0,25]);
    const panel=await admin.innerText('#project-nodes');
    assert.match(panel,/box-0/);assert.match(panel,/box-1/);
    assert.doesNotMatch(panel,/identity-0|secret|other/);
    await admin.click('#close-dialog');
    console.log('PASS independent short-lived node identities, same name and separate instances');
    const post=async(path,data)=>{
      const status=await admin.evaluate(async({path,data})=>(await fetch(path,{method:'POST',
        headers:{'Content-Type':'application/json','X-DAB-Client':'web'},body:JSON.stringify(data)})).status,{path,data});
      assert.ok(status>=200&&status<300,path+' failed: '+status);
    };
    const team='小组 <only> & 1',sample='private-sample',memberName='researcher';
    await post('/api/users/create',{username:memberName,password:memberPassword});
    const csv='private-column,y\n'+Array.from({length:30},(_,i)=>[i,i%2].join(',')).join('\n');
    await post('/api/training/datasets',{name:sample,kind:'csv',data:Buffer.from(csv).toString('base64')});
    const click=(page,op)=>page.click(`[data-project="${op}"]`);
    const save=async(page,op)=>{
      await page.click(`[data-write="${op}"] [type=submit]`);
      await page.waitForSelector('#projects .project-saved');
    };
    await admin.click('[data-open=workspace]');
    await admin.locator('#projects .note.warn').filter({hasText:'训练服务离线'}).waitFor();
    await admin.click('#close-dialog');
    await admin.click('[data-open=items]');
    await click(admin,'create');
    await admin.fill('#projects [name=name]',team);
    await save(admin,'create');
    await click(admin,'members');
    await admin.selectOption('#projects [name=username]',memberName);
    for(const permission of ['data','train','audit','source_view','source_use','etl_run'])await admin.check(`[name=permissions][value=${permission}]`);
    await save(admin,'grant');
    await admin.selectOption('#project-select',{index:0});
    await click(admin,'detail');
    await admin.selectOption('[name=project_id]',{label:team});
    await save(admin,'share');
    await click(admin,'members');
    await admin.waitForSelector('[data-project=edit]');
    const member=await login(memberName,memberPassword,360);
    assert.equal(await member.locator('[data-open=workspace]').count(),0);
    await member.click('[data-open=items]');
    await member.selectOption('#project-select',{label:team});
    await click(member,'assets');
    await member.selectOption('#asset-kind','training_data');
    const version=member.locator('#projects details[data-kind=training_data]');
    await version.locator('summary').click();
    assert.ok((await version.innerText()).includes(sample));
    assert.doesNotMatch(await version.innerText(),/private-column|private-path/);
    assert.ok(await member.locator('#dialog').evaluate(el=>el.scrollWidth<=el.clientWidth));
    child.stdin.write('online\n');
    assert.equal((await lines.next()).value,'online');
    await click(member,'items');
    await click(member,'detail');
    await member.waitForSelector('#projects tbody');
    assert.equal(await member.locator('#projects [download],#projects [data-project=members]').count(),0);
    await member.click('#dialog .language-switch');
    await member.getByRole('button',{name:'Submit training'}).waitFor();
    assert.equal(await member.getAttribute('#team-memory_mib','max'),'128537');
    await member.fill('#team-memory_mib','16384');
    await member.fill('#team-cpus','8');
    assert.ok(await member.locator('#dialog').evaluate(el=>el.scrollWidth<=el.clientWidth));
    child.stdin.write('online\n');
    assert.equal((await lines.next()).value,'online');
    await save(member,'train');
    await member.locator('#projects .project-row').filter({hasText:'Training'}).locator('[data-project=detail]').click();
    await member.getByText('CPU × 8 · RAM 16.0 GiB',{exact:true}).waitFor();
    await click(member,'cancel');
    await member.waitForSelector('#projects .project-saved');
    await click(member,'upload');
    const orders={name:'orders.csv',mimeType:'text/csv',buffer:Buffer.from('id,amount\r\n000047,183.55\r\n')};
    const upload=async()=>{
      await member.setInputFiles('#project-upload [type=file]',orders);
      await member.click('#project-upload [type=submit]');
      await member.waitForSelector('[data-store-sheet]');
      assert.doesNotMatch(await member.innerText('#projects'),/000047|183.55/);
      assert.ok(await member.locator('#dialog').evaluate(el=>el.scrollWidth<=el.clientWidth));
    };
    child.stdin.write('sqlite-upload\n');
    const sqlite=Buffer.from((await lines.next()).value,'base64');
    await member.setInputFiles('#project-upload [type=file]',{name:'orders.sqlite',mimeType:'application/octet-stream',buffer:sqlite});
    await member.click('#project-upload [type=submit]');
    await member.selectOption('#project-upload [name=sqlite_table]','orders');
    await member.click('#project-upload [type=submit]');
    await member.waitForSelector('[data-store-sheet]');
    const sheet=await member.innerText('[data-sheet-preview]');
    assert.match(sheet,/SQLite · orders/);assert.doesNotMatch(sheet,/000078|102.7/);
    await member.selectOption('#project-upload [name=sqlite_table]','other');
    assert.equal(await member.locator('[data-store-sheet]').count(),0);
    console.log('PASS SQLite table selection, masked preview and invalidation');
    await upload();
    await member.click('#project-upload [data-project=assets]');
    await member.waitForSelector('#asset-kind');
    assert.equal(await member.locator('details[data-kind=table]').count(),0);
    await click(member,'upload');
    await upload();
    await member.click('[data-store-sheet]');
    await member.waitForSelector('#projects .project-saved');
    const saved=member.locator('details[data-kind=table]');
    await saved.locator('summary').click();
    assert.equal(await saved.locator('[download], [data-project=dataset], [data-project=questions]').count(),0);
    const fileVersion=(await saved.getAttribute('id')).split('-')[1];
    const teamId=await member.inputValue('#project-select');
    const filePath=base+'/api/projects/'+teamId+'/files/'+fileVersion+'/csv';
    const status=page=>page.evaluate(async path=>(await fetch(path)).status,filePath);
    assert.equal(await status(member),403);
    assert.equal(await status(admin),200);
    assert.equal(await member.locator('[data-project=knowledge],[data-project=nodes],[data-project=usage]').count(),0);
    await click(admin,'usage');
    await admin.waitForSelector('#usage-filter');
    await admin.selectOption('#usage-filter [name=member]',memberName);
    await admin.click('#usage-filter [type=submit]');
    await admin.waitForSelector('#usage-detail [data-kind=file]');
    await admin.click('#usage-detail [data-kind=file] summary');
    assert.match(await admin.innerText('#usage-detail'),new RegExp(fileVersion));
    assert.doesNotMatch(await admin.innerText('#usage-detail'),/183.55|000047/);
    await admin.fill('#usage-filter [name=end]','2000-01-01');
    await admin.click('#usage-filter [type=submit]');
    await admin.waitForSelector('#usage-detail');
    assert.equal(await admin.locator('#usage-detail [data-kind=file]').count(),0);
    console.log('PASS resource accounting by team member, storage version and UTC time filter');
    await click(admin,'knowledge');
    await admin.selectOption('#kb-column','amount');
    await admin.click('#kb-build [type=submit]');
    await admin.waitForSelector('#kb-query');
    await admin.fill('#kb-query','183.55');
    await admin.click('#kb-search [type=submit]');
    await admin.waitForSelector('#kb-results blockquote');
    assert.match(await admin.innerText('#kb-results'),/1:0-6/);
    assert.equal(await admin.innerText('#kb-results blockquote'),'183.55');
    await admin.fill('#kb-query','not found');
    assert.equal(await admin.locator('#kb-results blockquote').count(),0);
    console.log('PASS local knowledge index, evidence offsets and project export permission');
    await admin.fill('#rag-cases [name=query]','183.55');
    await admin.fill('#rag-cases [name=refs]','1:0-6');
    await admin.click('#rag-cases [type=submit]');
    await admin.waitForSelector('#rag-replay');
    assert.match(await admin.innerText('#rag-scores'),/100%/);
    await admin.fill('#rag-replay [name=answer]','unsupported');
    await admin.click('#rag-replay [type=submit]');
    await admin.waitForSelector('[data-project=rag]');
    assert.match(await admin.innerText('#rag-scores'),/100%.*0%.*0%/s);
    await click(admin,'assets');
    await admin.selectOption('#asset-kind','rag');
    const ragReports=admin.locator('details[data-kind=rag]');
    assert.equal(await ragReports.count(),2);
    await ragReports.first().locator('summary').click();
    await ragReports.first().locator('[data-project=rag]').click();
    await admin.waitForSelector('#rag-replay');
    console.log('PASS frozen RAG baseline, answer replay, evidence and report index');
    child.stdin.write('sources\n');
    assert.equal((await lines.next()).value,'online');
    child.stdin.write('flows\n');
    assert.equal((await lines.next()).value,'online');
    await click(admin,'etl');
    await click(admin,'flow-design');
    await click(admin,'flow-publish');
    await admin.waitForSelector('[data-project=flow-withdraw]');
    await click(admin,'members');
    await click(member,'etl');
    await member.fill('#projects [type=date]','2026-01-03');
    await click(member,'flow-start');
    await member.getByText('Submitted',{exact:true}).waitFor();
    assert.equal(await member.locator('[data-project=flow-design],[data-project=flow-withdraw],[data-project=flow-preview]').count(),0);
    assert.equal(await member.evaluate(async()=>(await fetch('/api/etl')).status),403);
    await click(member,'flow-refresh');
    await member.getByText('Stopped',{exact:true}).waitFor();
    await click(member,'tasks');
    await member.fill('#task-search','2026-01-03');
    const stopped=member.locator('details[data-task=etl]:visible');
    await stopped.locator('summary').click();
    assert.match(await stopped.innerText(),/Dolphin.*STOP/);
    assert.match(await stopped.innerText(),/DataForge ·\s*Stopped/);
    assert.doesNotMatch(await stopped.innerText(),/000047|183.55|never-display-token/);
    await member.fill('#task-search','2026-01-04');
    assert.equal(await stopped.count(),0);
    await member.fill('#task-search','2026-01-03');
    await stopped.locator('[data-project=etl]').click();
    await member.waitForSelector('[data-run]:focus');
    assert.ok(await member.locator('#dialog').evaluate(el=>el.scrollWidth<=el.clientWidth));
    await click(member,'sources');
    await member.click('[data-source=orders] summary');
    await click(member,'probe');
    await member.getByText('Read-only check passed',{exact:true}).waitFor();
    assert.doesNotMatch(await member.innerText('[data-source=orders]'),/000047|183.55|Rotate credential/);
    assert.match(await member.innerText('[data-source=orders]'),/amount · text/);
    await member.click('#source-plan summary');
    await member.check('#source-plan [name=keep]');
    await member.fill('#source-plan [name=alias]','total');
    await member.click('#source-plan [type=submit]');
    await member.waitForSelector('#source-result [data-proof]');
    assert.match(await member.innerText('#source-result'),/total · text/);
    assert.doesNotMatch(await member.innerText('#source-result'),/000047|183.55/);
    const template=await member.locator('#source-result [data-template]').getAttribute('data-template');
    assert.match(template,/^[a-f0-9]{64}$/);
    assert.equal(await member.locator('[data-download-selection]').count(),0);
    await click(admin,'sources');
    await admin.click('#source-plan summary');
    await admin.check('#source-plan [name=keep]');
    await admin.fill('#source-plan [name=alias]','total');
    await admin.click('#source-plan [type=submit]');
    const [configDownload]=await Promise.all([
      admin.waitForEvent('download'),
      admin.click('#source-result [data-download-selection]')
    ]);
    const script=await require('node:fs/promises').readFile(await configDownload.path(),'utf8');
    assert(script.startsWith('# DAB-SELECT '+template+'\n'));
    assert.match(script,/DabSelection/);
    assert.doesNotMatch(script,/000047|183\.55|never-display-token/);
    await configDownload.delete();
    await member.fill('#source-plan [name=alias]','changed');
    assert.equal(await member.locator('#source-result [data-proof]').count(),0);
    child.stdin.write('template '+template+'\n');
    assert.equal((await lines.next()).value,'online');
    await click(admin,'etl');
    await click(admin,'flow-design');
    await click(admin,'flow-publish');
    await admin.waitForSelector('[data-project=flow-withdraw]');
    assert.equal(await admin.locator('[data-project=flow-start]').count(),0);
    await click(admin,'members');
    await member.fill('#source-plan [name=alias]','total');
    await member.click('#source-plan [type=submit]');
    await member.fill('#source-result [type=date]','2026-01-05');
    await member.click('#source-result [data-transfer]');
    await member.getByText('Submitted',{exact:true}).waitFor();
    child.stdin.write('failed-worker\n');
    assert.equal((await lines.next()).value,'online');
    await click(member,'flow-refresh');
    await member.waitForSelector('[data-project=flow-retry]');
    await click(member,'flow-retry');
    await member.getByText('Submitted',{exact:true}).waitFor();
    assert.equal(await member.locator('[data-project=flow-retry]').count(),0);
    child.stdin.write('received\n');
    assert.equal((await lines.next()).value,'online');
    await click(member,'flow-refresh');
    await member.getByText('Received',{exact:true}).waitFor();
    assert.equal(await member.locator('[data-project=flow-register]').count(),0);
    await click(admin,'etl');
    await click(admin,'flow-register');
    await admin.waitForSelector('details[data-kind=table][open] [data-delivery]');
    assert.match(await admin.innerText('[data-delivery]'),/orders/);
    assert.doesNotMatch(await admin.innerText('[data-delivery]'),/183.55|000047/);
    await click(admin,'members');
    assert.ok(await member.locator('#dialog').evaluate(el=>el.scrollWidth<=el.clientWidth));
    await click(member,'recipes');
    await member.fill('#recipe-form [name=name]','Filtered');
    await member.fill('#recipe-form [name=col-0]','order_code');
    await member.selectOption('#recipe-form [name=column]','amount');
    await member.selectOption('#recipe-form [name=comparison]','gt');
    await member.fill('#recipe-form [name=expected]','100');
    await member.click('#recipe-form [type=submit]');
    await member.waitForSelector('[data-publish-plan]');
    assert.match(await member.innerText('[data-plan-preview]'),/order_code/);
    assert.ok(await member.locator('#dialog').evaluate(el=>el.scrollWidth<=el.clientWidth));
    await member.fill('#recipe-form [name=expected]','110');
    assert.equal(await member.locator('[data-publish-plan]').count(),0);
    await member.click('#recipe-form [type=submit]');
    await member.click('[data-publish-plan]');
    await member.click('details[data-kind=derived] summary');
    await click(member,'verify');
    await member.getByText('Output verified',{exact:true}).waitFor();
    await click(member,'parent');
    await member.waitForSelector('details[data-kind=table][open]');
    await click(member,'recipes');
    await member.selectOption('#recipe-form [name=draft]',{index:1});
    assert.equal(await member.inputValue('#recipe-form [name=col-0]'),'order_code');
    await click(member,'graphs');
    const graph=async action=>member.click('[data-graph="'+action+'"]');
    await graph('add-filter');
    await member.selectOption('#project-graphs [name=column]','amount');
    await member.selectOption('#project-graphs [name=test]','gt');
    await member.fill('#project-graphs [name=value]','100');
    await graph('step');
    await member.waitForSelector('[data-graph-result] .project-row');
    assert.equal(await member.locator('[data-graph=publish]').count(),0);
    await graph('add-output');
    await member.fill('#project-graphs [name=name]','Filtered graph');
    await member.click('[data-node=n2]');
    await graph('add-deduplicate');
    await graph('add-output');
    await member.fill('#project-graphs [name=name]','Distinct graph');
    await graph('review');
    await member.waitForSelector('[data-graph=publish]');
    assert.equal(await member.locator('[data-graph-result] .project-row').count(),5);
    await member.fill('#project-graphs [name=name]','Distinct graph 2');
    assert.equal(await member.locator('[data-graph=publish]').count(),0);
    await graph('review');
    await member.waitForSelector('[data-graph=publish]');
    assert.ok(await member.locator('#dialog').evaluate(el=>el.scrollWidth<=el.clientWidth));
    await graph('publish');
    await member.click('details[data-kind=derived][open] [data-project=verify]');
    await member.getByText('Output verified',{exact:true}).waitFor();
    await click(member,'graphs');
    await member.selectOption('[data-graph-history]',{index:1});
    assert.equal(await member.locator('[data-node]').count(),5);
    await graph('new');
    await graph('add-input');
    await graph('add-union');
    await graph('add-output');
    await member.fill('#project-graphs [name=name]','Append two inputs');
    await graph('review');
    await member.waitForSelector('[data-graph=publish]');
    assert.match(await member.innerText('[data-graph-result]'),/1 \+ 1 → 2/);
    await graph('publish');
    await member.click('details[data-kind=derived][open] [data-project=verify]');
    await member.getByText('Output verified',{exact:true}).waitFor();
    await click(member,'graphs');
    await graph('add-aggregate');
    await member.selectOption('#project-graphs [name=column]','amount');
    await member.fill('#project-graphs [name=name]','order_total');
    await graph('add-convert');
    await member.selectOption('#project-graphs [name=column]','order_total');
    await graph('add-output');
    await member.fill('#project-graphs [name=name]','Order totals');
    await graph('review');
    await member.waitForSelector('[data-graph=publish]');
    assert.match(await member.innerText('[data-graph-result]'),/order_total ← id, amount/);
    assert.doesNotMatch(await member.innerText('[data-graph-result]'),/183.55|000047|undefined/);
    await graph('publish');
    await member.click('details[data-kind=derived][open] [data-project=verify]');
    await member.getByText('Output verified',{exact:true}).waitFor();
    console.log('PASS aggregate, conversion, field lineage and table replay');
    console.log('PASS graph editor, fork, node preview, invalidate, union, publish, replay');
    child.stdin.write('computing\n');
    assert.equal((await lines.next()).value,'online');
    await click(member,'tasks');
    await member.click('details[data-task=compute] summary');
    await click(member,'stop-compute');
    await member.waitForSelector('#projects .project-saved');
    child.stdin.write('cancelled\n');
    assert.equal((await lines.next()).value,'online');
    if(process.env.DATAFORGE_TEST_PG_BIN){
      child.stdin.write('postgres\n');
      assert.equal((await lines.next()).value,'online');
      await click(member,'sources');
      await member.click('#source-plan summary');
      await member.selectOption('#source-plan [name=table]',{index:1});
      await member.check('#source-plan [name=keep]');
      await member.click('#source-plan [type=submit]');
      await member.click('[data-pg-snapshot]');
      const evidence=member.locator('details[data-kind=table][open] [data-delivery]');
      await evidence.waitFor();
      assert.match(await evidence.innerText(),/repeatable read/);
      assert.doesNotMatch(await evidence.innerText(),/12\.50|127\.0\.0\.1|first_reader|private sample/);
      assert.ok(await member.locator('#dialog').evaluate(el=>el.scrollWidth<=el.clientWidth));
      await click(member,'sql');
      await member.fill('#project-sql textarea','SELECT amount AS price FROM public.orders WHERE amount >= :min ORDER BY price');
      await member.fill('#project-sql [data-param=min]','10');
      await member.fill('#project-sql [name=title]','Order prices');
      await member.click('[data-save-query]');
      await member.getByText('Saved without running.',{exact:true}).waitFor();
      await click(member,'items');
      await click(member,'sql');
      await member.selectOption('#project-sql [name=saved]',{label:'Order prices'});
      assert.equal(await member.inputValue('#project-sql [data-param=min]'),'');
      await member.fill('#project-sql [data-param=min]','10');
      await member.click('#project-sql [type=submit]');
      await member.waitForSelector('[data-publish-query]');
      assert.doesNotMatch(await member.innerText('[data-query-result]'),/12\\.50|private sample/);
      await member.fill('#project-sql [data-param=min]','11');
      assert.equal(await member.locator('[data-publish-query]').count(),0);
      await member.click('#project-sql [type=submit]');
      await member.waitForSelector('[data-publish-query]');
      assert.ok(await member.locator('#dialog').evaluate(el=>el.scrollWidth<=el.clientWidth));
      await member.click('[data-publish-query]');
      await evidence.waitFor();
      assert.match(await evidence.innerText(),/price/);
      console.log('PASS native PostgreSQL snapshot, SQL templates and publication, member cancellation');
      await click(member,'sources');
      await member.click('#source-plan summary');
      await member.selectOption('#source-plan [name=table]',{label:'Changes · public.orders'});
      const modes=member.locator('#source-plan [name=syncMode]');
      assert.deepEqual(await modes.locator('option').allTextContents(),['Snapshot','Incremental','Full rebuild']);
      await modes.selectOption('merge');
      await member.click('#dialog .language-switch');
      assert.deepEqual(await modes.locator('option').allTextContents(),['普通快照','增量同步','全量重建']);
      assert.equal(await modes.inputValue(),'merge');
      await member.click('#dialog .language-switch');
      await member.selectOption('#source-plan [name=syncStamp]','changed');
      await member.selectOption('#source-plan [name=syncDeleted]','removed');
      await member.locator('#source-plan [name=keep]').first().check();
      await member.locator('#source-plan [name=keep]').nth(1).check();
      await member.click('#source-plan [type=submit]');
      await member.waitForSelector('#source-result [data-sync-info]');
      assert.match(await member.innerText('#source-result'),/Watermark.*2026-01-01/);
      await member.click('[data-pg-snapshot]');
      await evidence.locator('[data-sync-info]').waitFor();
      assert.match(await evidence.innerText(),/Inserted 1/);
      console.log('PASS incremental publication and UTC watermark');
    }
    child.stdin.write('http-source\n');
    assert.equal((await lines.next()).value,'online');
    await click(member,'sources');
    await member.click('#source-plan summary');
    await member.selectOption('#source-plan [name=table]',{label:'HTTP orders · records'});
    await member.locator('#source-plan [name=keep]').last().check();
    await member.click('#source-plan [type=submit]');
    await member.waitForSelector('[data-pg-snapshot]');
    assert.match(await member.innerText('#source-result'),/HTTP · 2 pages/);
    assert.equal(await member.locator('#source-result [data-template]').count(),0);
    await member.click('[data-pg-snapshot]');
    const http=member.locator('details[data-kind=table][open] [data-delivery]');
    await http.waitFor();
    assert.match(await http.innerText(),/HTTP snapshot/);
    assert.doesNotMatch(await http.innerText(),/127\.0\.0\.1|sensitive|http_read/);
    console.log('PASS HTTP cursor snapshot and evidence');
    await click(member,'sources');
    await member.click('#source-plan summary');
    await member.selectOption('#source-plan [name=table]',{label:'Daily orders · records'});
    await member.locator('#source-plan [name=keep]').first().check();
    await member.click('#source-plan [type=submit]');
    await member.click('#source-result [data-objects] summary');
    assert.match(await member.innerText('#source-result'),/2026-01-01 · #1 · csv/);
    await member.click('[data-pg-snapshot]');
    await member.click('details[data-kind=table][open] [data-objects] summary');
    assert.match(await http.innerText(),/v16/);
    assert.doesNotMatch(await http.innerText(),/orders-test|object_read|127\.0\.0\.1/);
    console.log('PASS partition manifest and object version history');
    await click(member,'audit');
    await member.waitForSelector('#projects details');
    assert.doesNotMatch(await member.innerText('#projects'),/private-sample|private-column|Active alerts/);
    await click(admin,'edit');
    assert.ok(await admin.isChecked('[name=permissions][value=data]'));
    await admin.check('[name=permissions][value=export]');
    await save(admin,'grant');
    await member.bringToFront();
    await click(member,'reset');
    await member.selectOption('#project-select',{label:team});
    await click(admin,'annotations');
    const form=admin.locator('#annotation-create');
    await form.locator('[name=title]').fill('Order labels');
    await form.locator('[name=source]').selectOption({label:'orders · v1'});
    await form.locator('[name=choices]').fill('small\nlarge');
    await form.locator('[name=assignees]').first().check();
    await form.locator('[type=submit]').click();
    await admin.waitForSelector('[data-publish-labels]');
    await click(member,'annotations');
    await member.click('#project-annotations [data-id]');
    await member.click('[data-choice]');
    await member.locator('[data-sample] .helper').filter({hasText:'small'}).waitFor();
    await click(admin,'annotations');
    await admin.click('#project-annotations [data-id]');
    await admin.click('[data-choice]');
    await admin.click('[data-publish-labels]');
    await admin.waitForSelector('details[data-kind=derived][open]');
    console.log('PASS assignment, independent labeling, sampling and published derived version');
    child.stdin.write('writeback\n');
    assert.equal((await lines.next()).value,'online');
    await click(member,'writeback');
    const picker=member.locator('#project-writeback [name=version]');
    await picker.waitFor();
    const choice=await picker.locator('option').filter({hasText:/^orders · v1 ·/}).first().getAttribute('value');
    await picker.selectOption(choice);
    await member.click('#project-writeback [type=submit]');
    await member.click('[data-request-write]');
    await member.waitForSelector('#project-writeback [data-intent]');
    assert.equal(await member.locator('[data-sink=approve]').count(),0);
    await click(admin,'writeback');
    await admin.click('[data-sink=approve]');
    await admin.locator('#project-writeback [data-intent]').filter({hasText:/Completed|已写入/}).waitFor();
    await click(admin,'members');
    await click(member,'items');
    console.log('PASS external staging, member request and separate admin approval');
    const dataRow=member.locator('#projects .project-row').filter({has:member.locator('.badge',{hasText:'Data'})});
    await dataRow.locator('[data-project=detail]').click();
    const download=member.waitForEvent('download');
    await member.click('#projects [download]');
    assert.equal(await (await download).failure(),null);
    const path=await member.getAttribute('#projects [download]','href');
    // Delay an already-authorized preview until after revocation. The client must discard it.
    const delayed=Promise.withResolvers(),release=Promise.withResolvers();
    await member.route(base+path.replace('/download',''),async route=>{
      const response=await route.fetch();
      delayed.resolve(response.status());
      await release.promise;
      await route.fulfill({response});
    },{times:1});
    const timeout=setTimeout(()=>delayed.reject(Error('Preview did not arrive')),12000);
    try{
      await click(member,'refresh');
      assert.equal(await delayed.promise,200);
      await click(admin,'revoke');
      await admin.waitForSelector('#projects .project-saved');
    }finally{
      clearTimeout(timeout);
      release.resolve();
    }
    await member.waitForSelector('#projects [role=alert]');
    assert.doesNotMatch(await member.innerText('#projects'),/private-column|private-sample/);
    assert.equal(await member.evaluate(async path=>(await fetch(path)).status,path),403);
    const assets=path.split('/items/')[0]+'/assets';
    assert.equal(await member.evaluate(async path=>(await fetch(path)).status,assets),403);
    assert.equal(await member.evaluate(async path=>(await fetch(path)).status,base+'/api/projects/'+teamId+'/sources'),403);
    for(const route of ['etl','tasks']){
      assert.equal(await member.evaluate(async path=>(await fetch(path)).status,base+'/api/projects/'+teamId+'/'+route),403);
    }
    assert.equal(await status(member),403);
    assert.doesNotMatch(await member.evaluate(()=>JSON.stringify([sessionStorage,localStorage])),/private-column|private-sample/);
    await click(admin,'items');
    await admin.locator('#projects .project-row').filter({hasText:'训练'}).locator('[data-project=detail]').click();
    await admin.getByRole('button',{name:'删除项目任务'}).click();
    await admin.waitForSelector('#projects .project-saved');
    await click(admin,'detail');
    await admin.getByRole('button',{name:'移出项目'}).click();
    await admin.waitForSelector('#projects .project-saved');
    assert.equal(await admin.locator('#projects .project-row').count(),0);
    await admin.selectOption('#project-select',{index:0});
    await admin.locator('#projects .project-row').filter({hasText:sample}).waitFor();
    await admin.click('#close-dialog');
    child.stdin.write('online\n');
    assert.equal((await lines.next()).value,'online');
    await admin.click('[data-open=workspace]');
    await admin.getByText('告警恢复',{exact:true}).waitFor();
    await admin.click('#close-dialog');
    child.stdin.write('weights\n');
    assert.equal((await lines.next()).value,'online');
    await admin.click('[data-open=items]');
    await click(admin,'logs');
    await admin.waitForSelector('#log-lines [data-event=started]');
    await admin.click('#log-pause');
    child.stdin.write('log-more\n');
    assert.equal((await lines.next()).value,'online');
    assert.equal(await admin.locator('#log-lines [data-event=done]').count(),0);
    await admin.click('#log-pause');
    await admin.waitForSelector('#log-lines [data-event=done]');
    assert.equal(await admin.locator('#log-lines [data-event]').count(),2);
    const exportLog=admin.waitForEvent('download');
    await admin.click('#log-export');
    const logText=await (await exportLog).createReadStream();
    let data='';
    for await(const chunk of logText)data+=chunk;
    assert.match(data,/box-0/);
    assert.doesNotMatch(data,/private-credential|password/);
    console.log('PASS verified project log pause, cursor resume and sanitized JSONL export');
    await click(admin,'models');
    await admin.click('details[data-model-version] summary');
    await click(admin,'keep-model');
    await admin.waitForSelector('details[data-model-version] [data-project=forget-model]',{state:'attached'});
    await admin.click('details[data-model-version] summary');
    assert.match(await admin.locator('details[data-model-version]').innerText(),/CPU/);
    assert.equal(await admin.locator('details[data-model-version] a[download]').count(),1);
    await click(admin,'assets');
    await admin.selectOption('#asset-kind','weights');
    await admin.click('details[data-kind=weights] summary');
    await click(admin,'parent');
    await admin.waitForSelector('details[data-kind=training_data][open]');
    assert.equal(await admin.inputValue('#asset-kind'),'');
    const fromData=admin.locator('details[data-kind=training_data][open]');
    await fromData.locator('[data-project=related]').filter({hasText:'Holdout'}).click();
    await admin.waitForSelector('details[data-kind=assessment][open]');
    await click(admin,'open-assessment');
    await admin.waitForSelector('#assessment-table tbody');
    assert.equal(await admin.inputValue('#assessment-baseline'),'b'.repeat(32));
    await admin.click('#close-dialog');
    await admin.goto(base+'/#validation/'+'a'.repeat(32));
    await admin.waitForSelector('[data-explanation]');
    const topFeature=admin.locator('[data-explanation] tbody tr').first();
    assert.match(await topFeature.textContent(),/amount.*multiply\(price, units\)/);
    assert.equal(await topFeature.locator('td').last().textContent(),'0.4');
    await admin.click('[data-action=studio-delete]');
    await admin.getByText(/已保留的模型版本仍可使用/).waitFor();
    await admin.click('#close-dialog');
    await admin.goto(base+'/#reports');
    await admin.click('[data-action=studio-filter][data-id=assessment]');
    await admin.waitForSelector('[data-action=studio-assessments][data-id]');
    assert.equal(await admin.locator('a.activity-line[href^="#validation/"]').count(),0);
    await admin.setViewportSize({width:360,height:800});
    await admin.emulateMedia({colorScheme:'dark'});
    await admin.click('[data-action=studio-trace]');
    await admin.waitForSelector('details[data-kind=assessment][open]');
    assert.ok(await admin.locator('#dialog').evaluate(el=>el.scrollWidth<=el.clientWidth));
    await admin.click('#close-dialog');
    await admin.setViewportSize({width:1320,height:810});
    await admin.goto(base+'/#settings');
    await admin.waitForSelector('[data-open=items]');
    await admin.click('[data-open=items]');
    await click(admin,'upload');
    const table='buyer,amount,region,label,split\n'+Array.from({length:160},(_,i)=>
      `B${Math.floor(i/2)},${i},${i%3?'A':'B'},${i%2},${i<120?'train':'test'}\n`).join('');
    await admin.setInputFiles('#project-upload [type=file]',{...orders,buffer:Buffer.from(table)});
    await admin.click('#project-upload [type=submit]');
    const qualityRule=admin.locator('[data-rule="0"]');
    await admin.click('[data-dictionary]>summary');
    await qualityRule.locator('summary').click();
    await qualityRule.locator('[data-key=definition]').fill('买家编号');
    await qualityRule.locator('[data-key=unique]').check();
    await qualityRule.locator('[data-key=level]').selectOption('block');
    assert.equal(await admin.locator('[data-store-sheet]').count(),0);
    await admin.click('#project-upload [type=submit]');
    await admin.waitForSelector('[data-quality] .error');
    assert.doesNotMatch(await admin.innerText('[data-quality]'),/B79/);
    assert.equal(await admin.locator('[data-store-sheet]').count(),0);
    await admin.click('[data-dictionary]>summary');
    await qualityRule.locator('summary').click();
    await qualityRule.locator('[data-key=level]').selectOption('warn');
    await admin.click('#project-upload [type=submit]');
    await admin.click('[data-store-sheet]');
    await admin.click('details[data-kind=table] summary');
    await click(admin,'quality');
    await admin.waitForSelector('[data-quality] .warn');
    assert.match(await admin.innerText('[data-quality]'),/买家编号/);
    child.stdin.write('cpu\n');
    assert.equal((await lines.next()).value,'cpu-done');
    await click(admin,'tasks');
    await admin.locator('[data-task]').filter({hasText:'CPU · bootstrap'}).waitFor();
    await click(admin,'usage');
    await admin.click('#usage-detail [data-kind=cpu] summary');
    assert.match(await admin.innerText('#usage-detail [data-kind=cpu]'),/done/);
    console.log('PASS CPU lease visibility and attempt accounting');
    await admin.locator('.filter-group [data-project=assets]').click();
    for(const purpose of ['train','test']){
      await admin.click('details[data-kind=table] summary');
      await click(admin,'dataset');
      const form=admin.locator('[data-write=dataset]');
      await form.locator('[name=name]').fill('Orders-'+purpose);
      assert.equal(await form.locator('[name=purpose]').inputValue(),'');
      for(const [key,value] of Object.entries({purpose,group:'buyer',target:'label',partition:'split',binColumn:'amount'})){
        await form.locator('[name='+key+']').selectOption(value);
      }
      await form.locator('[name=value]').fill(purpose);
      for(const key of ['amount','region'])await form.locator('[name=features][value='+key+']').check();
      await form.locator('[type=submit]').click();
      await admin.waitForSelector('#projects .project-saved');
    }
    await admin.click('details[data-kind=test_data] summary');
    await admin.locator('details[data-kind=test_data] [data-project=parent]').click();
    await admin.waitForSelector('details[data-kind=table][open]');
    await click(admin,'questions');
    const draft=admin.locator('[data-write=questions]');
    await draft.locator('[name=name]').fill('本地订单金额');
    await draft.locator('[name=brief]').fill('按区域计算订单金额。');
    assert.ok(await draft.locator('[type=submit]').isDisabled());
    for(const column of ['amount','region'])await draft.locator('[value='+column+']').check();
    await draft.locator('[type=submit]').click();
    await admin.waitForSelector('#sc-editor');
    assert.ok(!await admin.isChecked('#sc-share'));
    await admin.click('#sc-preview');
    await admin.waitForSelector('#sc-payload');
    const preview=JSON.parse(await admin.innerText('#sc-payload'));
    assert.ok(!preview.request.sample);
    assert.doesNotMatch(preview.request.schema,/buyer|label|split/);
    await admin.click('#sc-add');
    await admin.fill('.sc-question','全部订单金额合计是多少？');
    await admin.fill('.sc-sql','SELECT SUM(amount) FROM records');
    await admin.click('#sc-save');
    await admin.waitForFunction(()=>document.querySelector('#sc-cards output')?.textContent.includes('12720'));
    assert.ok(!await admin.isChecked('#sc-reviewed'));
    await admin.check('#sc-reviewed');
    await admin.click('#sc-publish');
    await admin.waitForSelector('#modal-form');
    admin.removeAllListeners('dialog');
    const decisions=[];
    admin.on('dialog',async d=>{
      if(d.message().includes('确认本次评测外发')){
        decisions.push(d.message());
        if(decisions.length===1)return d.dismiss();
      }
      await d.accept();
    });
    let reviewed=0;
    await admin.route('**/api/batches',async route=>{
      const body=route.request().postDataJSON();
      assert.ok(body.project_egress&&body.snapshots.models.default);
      reviewed++;
      await route.fulfill({status:400,json:{error:'Mock stopped before queue'}});
    });
    await admin.click('#modal-form [type=submit]');
    await admin.waitForSelector('#form-error:not(:empty)');
    assert.equal(reviewed,0);
    assert.match(decisions[0],/127\.0\.0\.1:1/);
    await admin.click('#modal-form [type=submit]');
    await admin.getByText('Mock stopped before queue').waitFor();
    assert.equal(reviewed,1);
    await admin.click('#close-dialog');
    await admin.click('[data-open=items]');
    await click(admin,'upload');
    await admin.setInputFiles('#project-upload [type=file]',{...orders,name:'temp.csv'});
    await admin.fill('#project-upload [name=retention]','1');
    await admin.click('#project-upload [type=submit]');
    await admin.click('[data-policies]>summary');
    const policy=admin.locator('[data-policy="0"]');
    await policy.locator('summary').click();
    await policy.locator('[data-flag=mask]').check();
    await policy.locator('[data-flag=download]').uncheck();
    await admin.click('#project-upload [type=submit]');
    await admin.click('[data-store-sheet]');
    const temporary=admin.locator('details[data-kind=table]').filter({hasText:'temp'});
    await temporary.locator('summary').click();
    assert.equal(await temporary.locator('[download],[data-project=questions],[data-project=dataset]').count(),0);
    const removedId=(await temporary.getAttribute('id')).slice(8);
    const restricted='/api/projects/'+await admin.inputValue('#project-select')+'/files/'+removedId;
    const allowed=async path=>admin.evaluate(async url=>(await fetch(url)).status,path);
    assert.equal(await allowed(restricted+'/csv'),403);
    await temporary.locator('[data-project=controls]').click();
    await admin.getByText('已脱敏',{exact:true}).waitFor();
    await click(admin,'retire');
    await admin.waitForSelector('#projects .project-saved');
    assert.equal(await allowed(restricted+'/columns'),403);
    assert.equal(await allowed(restricted+'/quality'),403);
    await click(admin,'upload');
    const daily='store,day,total\n'+Array.from({length:30},(_,i)=>'A,2026-01-'+String(i+1).padStart(2,'0')+','+(i*2)+'\n').join('');
    await admin.setInputFiles('#project-upload [type=file]',{...orders,name:'daily.csv',buffer:Buffer.from(daily)});
    await admin.click('#project-upload [type=submit]');
    await admin.click('[data-store-sheet]');
    const history=admin.locator('details[data-kind=table]').filter({hasText:'daily'});
    await history.locator('summary').click();
    await history.locator('[data-project=forecast]').click();
    for(const [field,value] of Object.entries({entity:'store',day:'day',target:'total'})){
      await admin.selectOption('#forecast-form [name='+field+']',value);
    }
    await admin.click('#forecast-form [type=submit]');
    await admin.waitForSelector('#forecast-window');
    assert.match(await admin.locator('#forecast-detail .project-row').last().innerText(),/2026-02-02\s+预测 64/);
    await admin.selectOption('#forecast-window','0');
    assert.match(await admin.locator('#forecast-detail .project-row').first().innerText(),/2026-01-22\s+预测 42/);
    assert.match(await admin.innerText('#forecast-result'),/RMSE 0/);
    await admin.fill('#forecast-form [name=horizon]','4');
    assert.equal(await admin.locator('#forecast-detail').count(),0);
    console.log('PASS daily forecast, rolling window selection, step errors and invalidation');
    await admin.click('#close-dialog');
    let submitted=0,recovered=0;
    admin.on('request',request=>{
      if(request.method()==='GET'&&request.url().includes('/commands/'))recovered++;
    });
    const lose=async route=>{
      submitted++;
      const response=await route.fetch();
      assert.ok(response.ok(),String(response.status()));
      await route.abort('failed');
    };
    await admin.route('**/api/training/datasets',lose);
    await admin.goto(base+'/#training-data');
    const holdout=admin.locator('.studio-item').filter({hasText:'Orders-test'});
    await holdout.getByText('仅限独立测试').waitFor();
    assert.equal(await holdout.locator('a').count(),0);
    await admin.click('[data-action=studio-save-data]');
    await admin.setInputFiles('#data-file',orders);
    await admin.click('#modal-form [type=submit]');
    await admin.waitForSelector('#modal-form',{state:'detached'});
    assert.equal(submitted,1);
    assert.equal(recovered,1);
    await admin.route('**/api/scenarios/create',lose);
    await admin.goto(base+'/#datasets');
    await admin.click('[data-action=build-scenario]');
    await admin.fill('#sc-title','订单草稿');
    await admin.fill('#sc-brief','测试断线后恢复原草稿');
    await admin.click('#sc-create');
    await admin.waitForSelector('#sc-instruction');
    assert.equal(submitted,2);
    assert.equal(recovered,2);
    console.log('PASS interrupted dataset and draft receipts, one POST per action');
    child.stdin.write('online\n');
    assert.equal((await lines.next()).value,'online');
    await admin.goto(base+'/#compute');
    await admin.reload();
    await admin.locator('.hardware-stat').filter({hasText:'orders-cpu'}).waitFor();
    await admin.goto(base+'/#training?algorithm=logistic');
    await admin.reload();
    await admin.fill('#train-name','断点测试');
    await admin.check('#train-saving');
    await admin.fill('#train-patience','2');
    const posted=admin.waitForRequest(r=>r.method()==='POST'&&r.url().endsWith('/api/training'));
    await admin.click('#train-submit');
    assert.deepEqual((await posted).postDataJSON().control,{patience:2,step:5});
    await admin.waitForURL(/#jobs\/[a-f0-9]{32}$/);
    await admin.locator('.job-facts').filter({hasText:'orders-cpu'}).waitFor();
    const interrupted=admin.url().split('/').at(-1);
    child.stdin.write('interrupt '+interrupted+'\n');
    assert.equal((await lines.next()).value,'online');
    await admin.reload();
    await admin.click('[data-action=studio-continue-job]');
    const resume=admin.waitForRequest(r=>r.method()==='POST'&&r.url().endsWith('/api/training'));
    await admin.click('#modal-form [type=submit]');
    assert.equal((await resume).postDataJSON().resume_from,interrupted);
    await admin.waitForURL(url=>url.hash.startsWith('#jobs/')&&!url.hash.includes(interrupted));
    await admin.locator('.job-progress').waitFor();
    assert.ok((await admin.locator('body').innerText()).includes(interrupted));
    console.log('PASS checkpoint settings and explicit resume to new job');
    await admin.goto(base+'/#jobs/'+interrupted);
    await admin.click('[data-action=studio-diagnosis]');
    await admin.click('#diagnosis-preview');
    await admin.waitForSelector('#diagnosis-consent');
    assert.doesNotMatch(await admin.innerText('#diagnosis-payload'),new RegExp(interrupted+'|断点测试'));
    await admin.fill('#diagnosis-budget','0.1');
    await admin.check('#diagnosis-consent');
    await admin.click('#diagnosis-confirm');
    await admin.waitForSelector('#diagnosis-history pre');
    assert.match(await admin.innerText('#diagnosis-history'),/Review the worker/);
    await admin.click('#diagnosis-recheck');
    await admin.click('#diagnosis-retry');
    const retry=admin.waitForRequest(r=>r.method()==='POST'&&r.url().endsWith('/api/training'));
    await admin.click('#modal-form [type=submit]');
    assert.equal((await retry).postDataJSON().retry_from,interrupted);
    await admin.waitForURL(url=>url.hash.startsWith('#jobs/')&&!url.hash.includes(interrupted));
    await admin.locator('.job-progress').waitFor();
    assert.ok((await admin.locator('body').innerText()).includes(interrupted));
    console.log('PASS failed job diagnosis, reviewed advice, recheck and separate explicit retraining');
    assert.deepEqual(errors,[]);
    console.log('PASS project access, upload, cancel, masked preview, version lookup, export, training queue, cancellation, removal, audit, alerts, late response, dark mobile and language');
  }finally{
    child.stdin.end();
    await browser?.close();
  }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
