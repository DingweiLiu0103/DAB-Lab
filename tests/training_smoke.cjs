'use strict';

// Use an isolated Compose workspace. GPU coverage requires explicit opt-in.
const {randomUUID}=require('node:crypto');
const {execFileSync}=require('node:child_process');
const {createServer}=require('node:net');
const http=require('node:http');
const https=require('node:https');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const gpu=process.env.DATAFORGE_TEST_GPU==='1';
const nginx=process.env.DATAFORGE_TEST_LINUX_PROXY==='1';


async function exercise(page,base,code,images,checkWeights,excel,deviceId){
  const errors=[];
  page.setDefaultTimeout(14000);
  page.on('pageerror',err=>errors.push(err.message));
  page.on('dialog',dialog=>dialog.accept());
  const shot=async name=>{
    if(process.env.DATAFORGE_TEST_SHOTS)await page.screenshot({path:require('node:path').join(process.env.DATAFORGE_TEST_SHOTS,'see-'+name+'.png'),fullPage:true});
  };
  const click=require('./rail.cjs').clickIn(page);
  const dragLayer=async(from,to)=>{
    const target=page.locator(to);
    await target.scrollIntoViewIfNeeded();
    await page.locator(from).dragTo(target);
  };
  const touchLayer=async(from,to)=>{
    const target=page.locator(to);
    await target.scrollIntoViewIfNeeded();
    const touch=await page.context().newCDPSession(page);
    const point=async locator=>{
      const box=await locator.boundingBox();
      return {x:box.x+box.width/2,y:box.y+box.height/2};
    };
    try{
      await touch.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[await point(page.locator(from))]});
      await touch.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[await point(target)]});
      await touch.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    }finally{await touch.detach();}
  };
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
  if(process.env.DATAFORGE_TEST_HOST_CPU!=='1'){
    await page.getByRole('meter',{name:'CPU 利用率'}).waitFor();
    await page.getByRole('meter',{name:'容器内存'}).waitFor();
  }
  assert.doesNotMatch(await page.innerText('.overview aside'),/<span/);
  assert.deepEqual(await page.locator('#workspace-nav .nav-caption span').allTextContents(),
    ['数据准备','小模型训练','大模型评测','算力与运维','系统管理']);
  await shot('overview-empty');
  assert.equal((await page.request.get(base+'/api/state')).status(),200);
  const shell=await page.locator('#rail').elementHandle();
  await navigate('experiments');
  await page.waitForSelector('.starter');
  if(nginx){
    await page.evaluate(()=>api('/api/models',{
      id:'default',provider:'custom',name:'TLS fixture',model:'proxy-test',
      base_url:'http://127.0.0.1:9001/v1',api_key:'synthetic'
    }));
    await page.locator('.starter a[href="#assistant"]').click();
    await page.waitForFunction(()=>assistantView&&assistantState.data?.runtime.ready);
    await page.locator('#assistant-message').fill('回复两段测试文字');
    const stream=page.waitForResponse(r=>r.url().startsWith(base+'/api/agents/events/'));
    await click('#assistant-send');
    const response=await stream;
    assert.equal(response.status(),200);
    assert.match(response.headers()['content-type'],/text\/event-stream/);
    await page.waitForFunction(()=>assistantState.data.turns.at(-1)?.text==='First segment'&&assistantState.data.busy);
    await page.locator('.dsh-markdown').filter({hasText:'First segment and second segment'}).waitFor();
    await page.waitForFunction(()=>!assistantState.data.busy);
    assert.equal(await page.evaluate(()=>assistantState.data.turns.at(-1).usage.calls),1);
    console.log('PASS Linux nginx TLS, live assistant segments and one local model call');
  }
  await navigate('training');
  await click('[data-action=guide-topic][data-id=training]');
  for(let i=0;i<5;i++)await click('[data-tour=next]');
  assert.equal((await page.request.get(base+'/api/training').then(r=>r.json())).jobs.length,0);
  assert.equal(await page.locator('#train-device option[value=cuda]').evaluate(node=>node.disabled),!gpu);
  if(gpu){
    const {worker}=await page.request.get(base+'/api/training').then(r=>r.json());
    assert.ok(worker.gpu&&worker.vram>0);
    assert.equal(worker.gpu_uuid,deviceId);
    assert.ok(worker.torch.endsWith('+'+(process.env.DATAFORGE_TORCH_BUILD||'cu130')));
    await navigate('compute');
    await page.getByRole('heading',{name:worker.gpu}).waitFor();
    await page.getByRole('meter',{name:'显存'}).waitFor();
    await navigate('training');
    await page.selectOption('#train-algorithm','cnn');
    await page.selectOption('#train-device','cuda');
    await submit('GPU 图像样例',3);
    await finish(48,3);
    assert.ok((await page.locator('.job-facts dd').allTextContents()).includes(deviceId),
      'Training child and GPU inventory must identify the same physical card');
    const download=page.waitForEvent('download');
    await click('.studio-actions a[download]');
    checkWeights(require('node:fs').readFileSync(await (await download).path()));
    console.log('PASS GPU CNN, monitoring and CPU reload',worker.gpu,worker.torch);
    await navigate('training');
  }
  if(process.env.DATAFORGE_TEST_HOST_CPU!=='1'){
    await navigate('compute');
    await page.getByRole('meter',{name:'物理内存'}).waitFor();
    await shot('host-resources');
    await navigate('training');
    await page.fill('#train-cpus','1');
    await page.fill('#train-memory_mib','2048');
    assert.ok(await page.isHidden('#train-vram_mib'));
    await shot('training-resources');
  }
  await submit('表格二分类',4);
  await finish(120,4);
  const sampleId=page.url().split('/').at(-1);
  if(process.env.DATAFORGE_TEST_HOST_CPU!=='1'){
    const {jobs}=await page.request.get(base+'/api/training').then(r=>r.json());
    assert.deepEqual(jobs.find(job=>job.id===sampleId).config.resources,{cpus:1,memory_mib:2048,vram_mib:0});
  }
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
  assert.match(await page.locator('.model-indicators').innerText(),/宏平均 ROC AUC/);
  assert.equal(await page.locator('.ranking-plot:visible svg').count(),2);
  await click('.confusion-report summary');
  assert.equal(await page.locator('.confusion-report tbody tr').count(),2);
  await page.evaluate(()=>window.scrollTo({top:0,behavior:'instant'}));
  assert.equal(await page.locator('#workspace-nav [aria-current=page]').getAttribute('data-nav'),'reports');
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
  await page.locator('.layer-slider').press('ArrowRight');
  assert.equal(await page.inputValue('[data-field=units]'),'65');
  await page.fill('[data-field=units]','48');
  assert.equal(await page.inputValue('.layer-slider'),'48');
  await page.selectOption('[data-field=activation]','gelu');
  await page.fill('[data-field=dropout]','10');
  assert.equal(await page.innerText('[data-layer="1"] .layer-shape'),'48 → 32');
  await click('[data-op=copy]');
  await click('[data-op=down]');
  assert.equal(await page.innerText('[data-layer="2"] .layer-shape'),'32 → 48');
  await click('[data-op=remove]');
  await click('[data-jump="0"]');
  await click('#train-partition summary');
  await page.selectOption('#train-folds','3');
  assert.match(await page.innerText('#train-folds-note'),/共拟合 4 次/);
  await click('#train-partition summary');
  await click('#train-check');
  await page.waitForSelector('#train-preview .sample-profile',{timeout:45000});
  assert.equal(await page.locator('#train-preview .sample-count').count(),2);
  assert.match(await page.innerText('#train-preview'),/训练 32 · 验证 8/);
  assert.equal((await page.request.get(base+'/api/training').then(r=>r.json())).jobs.length,gpu?2:1);
  await shot('network-mlp');
  await submit('小样本分类',3);
  await finish(8,3);
  const mlpId=page.url().split('/').at(-1);
  assert.equal(await page.locator('[aria-label="交叉验证逐折指标"] tbody tr').count(),3);
  await shot('folds');
  assert.equal(await page.innerText('[data-kind=dense] .layer-shape'),'1 → 48');
  await click('a[href^="#training?from="]');
  await page.waitForSelector('[data-field=units]');
  assert.equal(await page.inputValue('[data-field=units]'),'48');
  assert.equal(await page.inputValue('[data-field=activation]'),'gelu');
  assert.equal(await page.inputValue('[data-field=dropout]'),'10');
  assert.equal(await page.inputValue('#train-folds'),'3');
  await page.selectOption('#train-algorithm','logistic');
  assert.equal(await page.inputValue('#train-source'),selected);
  await submit('同一数据的逻辑回归',2);
  await finish(8,2);
  const logisticId=page.url().split('/').at(-1);
  await navigate('registry');
  await click('[data-action=studio-baseline][data-id="'+mlpId+'"]');
  await click('a[href="#registry/compare/'+mlpId+'/'+logisticId+'"]');
  await page.waitForSelector('[aria-label="类别与验证样本数"]');
  assert.equal(await page.locator('[aria-label="类别与验证样本数"] tbody tr').count(),2);
  assert.match(await page.innerText('.studio'),/宏平均 F1/);
  await page.getByRole('heading',{name:'训练集内交叉验证 · 3 折'}).waitFor();
  await shot('compare');
  await click('a[href="#registry/compare/'+logisticId+'/'+mlpId+'"]');
  await page.waitForSelector('a[href="#registry/compare/'+mlpId+'/'+logisticId+'"]');
  const comparison=page.waitForEvent('download');
  await click('[data-action=studio-export-pair]');
  const pair=JSON.parse(require('node:fs').readFileSync(await (await comparison).path(),'utf8'));
  assert.equal(pair.baseline.id,logisticId);
  assert.equal(pair.candidate.id,mlpId);
  assert.equal(pair.per_class.length,2);
  assert.equal(pair.cv_delta.accuracy,pair.candidate.cross_validation.summary.accuracy.mean-pair.baseline.cross_validation.summary.accuracy.mean);
  for(const metric of ['accuracy','balanced_accuracy','macro_auc','macro_ap']){
    assert.ok(Number.isFinite(pair.delta[metric]));
    assert.equal(pair.delta[metric],pair.candidate.metrics[metric]-pair.baseline.metrics[metric]);
  }
  await page.goto(base+'/#registry/compare/'+mlpId+'/'+sampleId);
  await page.getByText(/训练数据不一致/).waitFor();
  assert.equal(await page.locator('[aria-label="类别与验证样本数"]').count(),0);
  await navigate('training');
  await page.selectOption('#train-algorithm','random_forest');
  await page.fill('[data-param=n_estimators]','12');
  assert.ok(await page.isDisabled('#train-device'));
  assert.ok(await page.isHidden('#train-epochs'));
  await page.selectOption('#train-source','upload');
  await page.setInputFiles('#train-file',{name:'invalid.csv',mimeType:'text/csv',buffer:Buffer.from('x,y\n88888\n')});
  await click('#train-check');
  await page.waitForSelector('#train-preview .warn',{timeout:45000});
  assert.ok(await page.isDisabled('#train-submit'));
  assert.doesNotMatch(await page.innerText('#train-preview'),/88888/);
  await page.selectOption('#train-source',selected);
  assert.equal(await page.innerText('#train-preview'),'');
  const fit=async(name,metric)=>{
    await page.fill('#train-name',name);
    await click('#train-submit');
    await page.waitForSelector('.studio-actions a[download]',{timeout:90000});
    assert.equal(await page.innerText('.job-progress b'),'拟合完成');
    assert.match(await page.innerText('.model-indicators'),metric);
    assert.equal(await page.locator('.train-chart').count(),0);
  };
  await click('#train-partition summary');
  await page.fill('#train-seed','777');
  await page.fill('#train-percent','25');
  await page.selectOption('#train-split','tail');
  assert.ok(await page.isDisabled('#train-seed'));
  assert.ok(await page.isDisabled('#train-folds'));
  await click('#train-comparison summary');
  assert.equal(await page.locator('#train-candidate-1 option[value=cnn]').count(),0);
  await page.selectOption('#train-candidate-1','voting');
  assert.equal(await page.locator('#train-candidate-2 option[value=voting]').evaluate(el=>el.disabled),true);
  await page.selectOption('#train-candidate-2','stacking');
  assert.match(await page.innerText('#train-submit'),/提交 3 个训练任务/);
  await click('#train-check');
  await page.waitForSelector('#train-preview .sample-profile',{timeout:45000});
  assert.match(await page.innerText('#train-preview'),/训练 30 · 验证 10 · 按行顺序/);
  assert.match(await page.innerText('#train-preview'),/同批预检通过/);
  await shot('ordered-split');
  await fit('随机森林测试',/宏平均 F1/);
  const forestUrl=page.url();
  await page.locator('.batch-results a[href^="#registry/compare/"]').nth(1).waitFor({timeout:60000});
  assert.equal(await page.locator('.batch-results .job-row').count(),3);
  await shot('batch');
  await click('.batch-results a[href^="#registry/compare/"]');
  await page.waitForSelector('[aria-label="类别与验证样本数"]');
  assert.match(await page.innerText('.studio'),/投票集成/);
  await page.goto(forestUrl);
  await page.waitForSelector('.batch-results');
  assert.match(await page.innerText('.sample-profile'),/训练 30 · 验证 10 · 按行顺序/);
  const zip=page.waitForEvent('download');
  await click('.studio-actions a[download]');
  const artifact=await zip;
  assert.match(artifact.suggestedFilename(),/^dab-[0-9a-f]+\.zip$/);
  assert.equal(await artifact.failure(),null);
  await click('a[href^="#validation/"]');
  await page.waitForSelector('[data-action=studio-evaluate]');
  const originalMetrics=await page.innerText('#main .model-indicators');
  await click('[data-action=studio-threshold]');
  await page.selectOption('#threshold-choice','98');
  await click('#lock-threshold');
  await page.locator('[data-action=studio-threshold]').filter({hasText:'查看锁定阈值'}).waitFor();
  await click('[data-action=studio-evaluate]');
  const reordered='x,y\r\n'+Array.from({length:10},(_,i)=>(39-i)+','+((39-i)%2)).join('\r\n');
  await page.setInputFiles('#test-file',{name:'old.csv',mimeType:'text/csv',buffer:Buffer.from(reordered)});
  await click('#modal-form [type=submit]');
  await page.locator('#form-error').filter({hasText:'整组重复'}).waitFor({timeout:40000});
  assert.equal(await page.innerText('#main .model-indicators'),originalMetrics);
  await page.setInputFiles('#test-file',{name:'partial.csv',mimeType:'text/csv',buffer:Buffer.from('x,y\n0,1\n57,1\n58,0\n')});
  await click('#modal-form [type=submit]');
  await page.locator('#test-state').filter({hasText:'1/3 行'}).waitFor({timeout:40000});
  assert.equal(await page.locator('#test-report').count(),0);
  await page.setInputFiles('#test-file',{name:'new.csv',mimeType:'text/csv',buffer:Buffer.from('x,y\n56,0\n57,1\n58,0\n')});
  await click('#modal-form [type=submit]');
  await page.waitForSelector('#test-report',{timeout:40000});
  assert.match(await page.innerText('#test-report'),/3 个测试样本/);
  assert.match(await page.locator('#test-report .model-indicators').first().innerText(),/测试准确率/);
  assert.ok(await page.locator('#test-report .table-wrap:has(> .validation-table):visible').first().evaluate(node=>node.scrollWidth<=node.clientWidth));
  assert.equal(await page.locator('#test-report .ranking-plot:visible').count(),2);
  await shot('independent-test');
  const testDownload=page.waitForEvent('download');
  await click('#export-test');
  const report=JSON.parse(require('node:fs').readFileSync(await (await testDownload).path(),'utf8'));
  assert.equal(report.samples,3);
  assert.ok(report.training_sha256!==report.data_sha256);
  assert.ok(!report.predictions);
  assert.equal(report.locked.threshold.value,0.99);
  await click('#save-test');
  await page.locator('#save-test').filter({hasText:'已保存'}).click();
  await page.waitForSelector('#assessment-table [data-open]');
  await shot('assessment-center');
  await click('#assessment-table [data-open]');
  await page.waitForSelector('#assessment-samples tbody tr');
  assert.equal(await page.locator('#assessment-samples tbody tr').count(),3);
  await page.selectOption('#sample-filter','adjusted');
  assert.equal(await page.locator('#assessment-samples tbody tr').count(),1);
  await click('#back-assessments');
  await page.waitForSelector('#assessment-table [data-open]');
  await click('#close-dialog');
  assert.equal(await page.innerText('#main .model-indicators'),originalMetrics);
  const forestValidation=page.url();
  const saveTest=async csv=>{
    await click('[data-action=studio-evaluate]');
    await page.setInputFiles('#test-file',{name:'test.csv',mimeType:'text/csv',buffer:Buffer.from(csv)});
    await click('#modal-form [type=submit]');
    await page.waitForSelector('#save-test',{timeout:40000});
    await click('#save-test');
    await page.locator('#save-test').filter({hasText:'已保存'}).click();
    await page.waitForSelector('#assessment-table [data-open]');
  };
  await page.goto(base+'/#validation/'+mlpId);
  await page.waitForSelector('[data-action=studio-evaluate][data-id="'+mlpId+'"]');
  await saveTest('x,y\n56,0\n57,1\n58,0\n');
  assert.equal(await page.locator('#assessment-table [data-open]').count(),2);
  await page.waitForSelector('#assessment-check [data-delta="accuracy"]');
  assert.match(await page.innerText('#assessment-check'),/锁定阈值缺失/);
  const firstBaseline=await page.inputValue('#assessment-baseline');
  await click('#assessment-swap');
  await page.waitForSelector('#assessment-check [data-delta="accuracy"]');
  assert.equal(await page.inputValue('#assessment-candidate'),firstBaseline);
  await shot('assessment-pair');
  await click('#close-dialog');
  await page.goto(forestValidation);
  await page.waitForSelector('[data-action=studio-evaluate][data-id="'+report.job_id+'"]');
  await click('a[href^="#training?from="]');
  assert.equal(await page.inputValue('[data-param=n_estimators]'),'12');
  assert.equal(await page.inputValue('#train-split'),'tail');
  assert.equal(await page.inputValue('#train-candidate-1'),'');
  assert.equal(await page.inputValue('#train-percent'),'25');
  for(const [task,algorithm,metric] of [['regression','ridge',/RMSE/],['clustering','kmeans',/轮廓系数/],
    ['reduction','pca',/重构均方误差/],['anomaly','isolation_forest',/异常检出比例/]]){
    await page.selectOption('#train-task',task);
    await page.selectOption('#train-algorithm',algorithm);
    if(task==='regression'){
      assert.equal(await page.inputValue('#train-source'),selected);
      await page.selectOption('#train-source','sample');
      await shot('regression');
    }
    assert.equal(await page.inputValue('#train-source'),'sample');
    await fit(algorithm,metric);
    assert.doesNotMatch(await page.innerText('.model-indicators'),/准确率/);
    if(task==='regression'){
      await click('a[href^="#validation/"]');
      await saveTest('x1,x2,x3,x4,y\n1,2,3,4,0\n4,5,6,7,900\n');
      assert.equal(await page.locator('#assessment-version option').count(),2);
      await page.locator('#assessment-check').filter({hasText:'任务类型不同'}).waitFor();
      assert.doesNotMatch(await page.innerText('#assessment-center'),/候选 − 基线|排名|排行|占优/);
      assert.equal(await page.locator('#assessment-center [data-delta]').count(),0);
      await shot('assessment-mismatch');
      await click('#assessment-table [data-open]');
      await page.selectOption('#sample-filter','residual');
      assert.equal(await page.innerText('#assessment-samples tbody th'),'2');
      await click('#close-dialog');
    }
    if(task!=='anomaly')await navigate('training');
  }
  await navigate('training');
  await page.selectOption('#train-algorithm','text_cnn');
  assert.equal(await page.locator('#train-split option[value=tail]').evaluate(node=>node.disabled),true);
  assert.equal(await page.inputValue('#train-split'),'random');
  await page.fill('[data-param=length]','18');
  await page.selectOption('#train-algorithm','tfidf_svm');
  await page.selectOption('#train-algorithm','text_cnn');
  assert.equal(await page.inputValue('[data-param=length]'),'18');
  await click('#train-check');
  await page.waitForSelector('#train-preview .sample-profile',{timeout:45000});
  assert.match(await page.innerText('#train-preview'),/文本长度/);
  await submit('文本分类试跑',2);
  await finish(72,2);
  await navigate('training');
  await page.selectOption('#train-algorithm','xgboost');
  assert.ok(await page.isDisabled('#train-device'));
  assert.ok(await page.isHidden('#train-epochs'));
  await page.selectOption('#train-source','upload');
  await page.selectOption('#train-preprocessing','mixed');
  const mixedData='amount,city,label\n'+Array.from({length:40},(_,i)=>[i%5===0?'':i,i%2?'甲城':'乙城',i%2].join(',')).join('\n');
  await page.setInputFiles('#train-file',{name:'mixed.csv',mimeType:'text/csv',buffer:Buffer.from(mixedData)});
  await click('#train-check');
  await page.waitForSelector('#train-preview .sample-profile',{timeout:45000});
  assert.match(await page.innerText('#train-preview'),/1 个类别列，处理空值 8 处/);
  assert.doesNotMatch(await page.innerText('#train-preview'),/甲城|乙城/);
  await fit('提升树分类试跑',/宏平均 F1/);
  assert.match(await page.innerText('.sample-profile'),/1 个类别列，处理空值 8 处/);
  await navigate('scheduler');
  await click('[data-action=studio-limits]');
  await page.fill('#modal-form [name=active]','2');
  await saveModal();
  await page.getByText(/每位成员最多保留 2 个/).waitFor();
  await click('[data-action=studio-pause]');
  await page.waitForSelector('[data-action=studio-resume]');
  await navigate('algorithms');
  assert.ok(await page.locator('.algorithm-card').count()>=100);
  await page.selectOption('[data-catalog=kind]','text');
  await page.selectOption('[data-catalog=engine]','torch');
  assert.equal(await page.locator('.algorithm-card').count(),3);
  if(process.env.DATAFORGE_TEST_SHOTS)await page.waitForFunction(()=>{
    const toast=document.querySelector('#toast');
    return !toast||(!toast.classList.contains('show')&&getComputedStyle(toast).opacity==='0');
  },null,{timeout:6000});
  await shot('algorithms-text');
  await click('[data-action=studio-reset-catalog]');
  await click('[data-action=studio-filter][data-id=regression]');
  await page.fill('#studio-search','LSTM');
  await page.waitForSelector('a[href="#training?algorithm=lstm_reg"]');
  await page.locator('.algorithm-card').first().waitFor();
  assert.equal(await page.locator('.algorithm-card').count(),2);
  await page.waitForSelector('a[href="#training?algorithm=bilstm_reg"]');
  await page.fill('#studio-search','');
  await click('[data-action=studio-filter][data-id=all]');
  await page.selectOption('[data-catalog=engine]','catboost');
  assert.equal(await page.locator('.algorithm-card').count(),2);
  await click('[data-action=studio-reset-catalog]');
  await click('a[href="#training?algorithm=cnn"]');
  assert.equal(await page.inputValue('#train-algorithm'),'cnn');
  await page.fill('[data-field=channels]','0');
  assert.ok(await page.isDisabled('#train-submit'));
  await page.fill('[data-field=channels]','12');
  await page.selectOption('[data-field=stride]','2');
  assert.equal(await page.innerText('[data-layer="1"] .layer-shape'),'12 × 16 × 16 → 12 × 8 × 8');
  assert.equal(await page.innerText('[data-kind=flatten] .layer-shape'),'32 × 4 × 4 → 512');
  await shot('network-cnn');
  await click('[data-op=pool]');
  await click('[data-op=pool]');
  await click('[data-op=pool]');
  assert.match(await page.innerText('#layer-error'),/输出尺寸过小/);
  assert.ok(await page.isDisabled('#train-submit'));
  await click('[data-op=reset]');
  assert.equal(await page.innerText('[data-kind=flatten] .layer-shape'),'32 × 8 × 8 → 2048');
  // Commit the POST but drop its response. Recovery after reload must only read the receipt.
  let submission,original,posts=0;
  await page.route('**/api/training',async route=>{
    if(route.request().method()!=='POST')return route.continue();
    posts++;
    submission=route.request().postDataJSON().submission_id;
    const response=await route.fetch();
    assert.equal(response.status(),202);
    original=(await response.json()).id;
    await route.abort('connectionreset');
  });
  await page.fill('#train-name','暂存测试');
  await page.fill('#train-epochs','2');
  await click('#train-submit');
  await page.waitForSelector('#train-lookup');
  assert.ok(await page.isDisabled('#train-submit'));
  await page.reload();
  await click('#train-lookup');
  await page.waitForSelector('.job-progress .queued');
  assert.equal(new URL(page.url()).hash,'#jobs/'+original);
  assert.equal(posts,1);
  await page.unroute('**/api/training');
  const jobs=(await page.request.get(base+'/api/training').then(r=>r.json())).jobs;
  assert.equal(jobs.filter(j=>j.config.name==='暂存测试').length,1);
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
  await click('[data-op=mlp]');
  await page.fill('[data-field=units]','96');
  assert.equal(await page.innerText('#layer-total'),'3,650 个参数');
  await page.selectOption('#train-algorithm','cnn');
  await page.selectOption('[data-field=kernel]','1');
  assert.equal(await page.inputValue('[data-field=padding]'),'0');
  await page.selectOption('#train-algorithm','mlp');
  assert.equal(await page.inputValue('[data-field=units]'),'96');
  await page.selectOption('#train-algorithm','cnn');
  await click('[data-op=reset]');
  await page.selectOption('[data-field=stride]','2');
  await page.fill('#train-name','条纹方向识别');
  await page.setViewportSize({width:1460,height:1170});
  await page.evaluate(()=>window.scrollTo(0,0));
  await shot('network');
  await page.setViewportSize({width:1460,height:980});
  await click('#train-network a[href="#designer"]');
  await page.waitForSelector('.design-flow');
  assert.equal(await page.inputValue('#design-algorithm'),'cnn');
  await shot('designer');
  assert.equal(await page.locator('.design-parts button:visible').count(),10);
  await page.fill('#design-search','global');
  assert.equal(await page.locator('.design-parts button:visible').count(),1);
  await click('[data-op=global]');
  assert.equal(await page.innerText('[data-kind=flatten] .layer-shape'),'32 × 1 × 1 → 32');
  await page.fill('#design-search','');
  await click('[data-slot="5"][data-spatial=true]');
  await click('[data-insert=norm]');
  assert.equal(await page.innerText('#design-total'),'5,218 个参数');
  await page.keyboard.press('Control+d');
  assert.equal(await page.innerText('#design-total'),'5,282 个参数');
  await page.keyboard.press('Delete');
  assert.equal(await page.innerText('#design-total'),'5,218 个参数');
  await click('#design-direction');
  await page.waitForSelector('.design-map');
  await click('[data-panel=palette]');
  assert.ok(!await page.locator('.design-palette').isVisible());
  await click('[data-panel=palette]');
  await click('[data-scale=fit]');
  await click('#design-direction');
  await click('[data-op=undo]');
  await click('[data-op=undo]');
  await click('[data-op=undo]');
  await click('[data-op=undo]');
  assert.equal(await page.locator('.design-flow [data-layer]').count(),4);
  await click('[data-op=example]');
  assert.equal(await page.locator('.design-flow [data-kind=merge]').count(),2);
  await click('#tensor-toggle');
  assert.equal(await page.innerText('.show-tensors [data-node="1"] .tensor-size'),'16,384 个元素');
  await shot('tensors');
  await click('#tensor-toggle');
  await click('.design-flow [data-layer="2"]');
  await page.fill('[data-field=channels]','12');
  assert.match(await page.innerText('.design-status'),/20 与 16/);
  assert.ok(await page.isDisabled('#train-submit'));
  await click('[data-op=undo]');
  await click('[data-op=undo]');
  await click('[data-op=fork]');
  assert.equal(await page.locator('.design-flow [data-kind=merge]').count(),1);
  await click('[data-op=undo]');
  await page.selectOption('#design-algorithm','mlp');
  assert.equal(await page.locator('.design-parts button:visible').count(),5);
  await click('[data-op=activation]');
  await page.selectOption('[data-field=activation]','silu');
  assert.match(await page.innerText('.design-node.chosen'),/SiLU/);
  await click('[data-op=undo]');
  await click('[data-op=undo]');
  await dragLayer('[data-port="1"]','[data-layer="1"]');
  assert.equal(await page.inputValue('[data-field=mode]'),'concat');
  await page.selectOption('[data-field=mode]','add');
  assert.ok(await page.isDisabled('#train-submit'));
  await page.selectOption('#design-algorithm','cnn');
  await page.locator('[data-op=pool]').hover();
  await page.mouse.down();
  await page.locator('[data-slot="1"]').hover();
  await page.waitForSelector('.design-gap.target');
  await page.keyboard.press('Escape');
  await page.mouse.up();
  assert.equal(await page.locator('.design-flow [data-layer]').count(),4);
  await dragLayer('[data-op=conv]','[data-slot="1"]');
  assert.equal(await page.locator('.design-flow [data-layer]').count(),5);
  await page.fill('[data-field=channels]','24');
  await dragLayer('[data-layer="1"]','[data-slot="3"]');
  assert.equal(await page.innerText('[data-layer="2"] .layer-shape'),'16 × 8 × 8 → 24 × 8 × 8');
  await click('[data-op=undo]');
  assert.equal(await page.innerText('[data-layer="1"] .layer-shape'),'16 × 16 × 16 → 24 × 16 × 16');
  await click('[data-op=redo]');
  await dragLayer('[data-op=dense]','[data-slot="1"]');
  assert.equal(await page.locator('.design-flow [data-layer]').count(),5);
  await page.evaluate(()=>refresh());
  assert.equal(await page.inputValue('[data-field=channels]'),'24');
  await click('.heading a[href="#training"]');
  await page.waitForSelector('#train-name');
  assert.equal(await page.inputValue('#train-name'),'条纹方向识别');
  assert.equal(await page.innerText('[data-layer="2"] .layer-shape'),'16 × 8 × 8 → 24 × 8 × 8');
  await page.setViewportSize({width:375,height:812});
  await page.emulateMedia({colorScheme:'dark'});
  await click('[data-op=reset]');
  await page.selectOption('#train-source','upload');
  await page.setInputFiles('#train-file',{name:'images.zip',mimeType:'application/zip',buffer:images});
  await page.fill('[data-field=channels]','8');
  await shot('mobile-network');
  await navigate('designer');
  assert.ok(await page.locator('#design-algorithm option[value=mlp]').evaluate(o=>o.disabled));
  await shot('designer-mobile');
  await touchLayer('[data-op=dense]','[data-slot="4"][data-spatial=false]');
  await page.waitForSelector('[data-field=units]');
  await page.fill('[data-field=units]','24');
  await click('[data-op=fork]');
  await page.fill('[data-field=units]','12');
  assert.match(await page.innerText('.design-flow [data-kind=output] .layer-shape'),/36 →/);
  await page.fill('#design-search','Dropout');
  await click('[data-op=dropout]');
  await page.fill('[data-field=dropout]','15');
  await click('.design-flow [data-layer="5"]');
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await navigate('training');
  await page.waitForSelector('#train-name');
  await page.fill('#train-name','未提交的草稿');
  await page.evaluate(()=>refresh());
  assert.equal(await page.inputValue('#train-name'),'未提交的草稿');
  assert.equal(await page.locator('#train-file').evaluate(n=>n.files.length),1);
  assert.equal(await page.inputValue('[data-field=units]'),'12');
  await submit('图像分类',2);
  await finish(2,2);
  assert.equal(await page.innerText('.layer-flow [data-kind=output] .layer-shape'),'36 → 2');
  assert.match(await page.innerText('.layer-flow [data-kind=dropout]'),/15%/);
  assert.equal(await page.locator('.network-map [data-kind=merge]').count(),1);
  await shot('mobile-result');
  await page.setViewportSize({width:320,height:700});
  for(const key of ['registry','jobs','reports','scheduler','algorithms','training-data','home']){
    await navigate(key);
    if(key==='registry'){
      await click('[data-action=studio-assessments]');
      await page.waitForSelector('#assessment-table [data-open]');
      assert.ok(await page.locator('#dialog').evaluate(el=>el.scrollWidth<=el.clientWidth));
      await shot('assessment-mobile');
      await click('#close-dialog');
    }
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),key+' overflow');
  }
  await shot('mobile-history');
  await page.setViewportSize({width:1360,height:920});
  await page.emulateMedia({colorScheme:'light'});
  await page.evaluate(()=>Promise.all(document.getAnimations().filter(a=>a instanceof CSSTransition).map(a=>a.finished.catch(()=>{}))));
  await shot('overview-used');
  const prepared=await require('./workbench_smoke.cjs')({page,base,shot,navigate,click,gpu,excel});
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
  const headers={Origin:base,'X-DAB-Client':'web'};
  const post=(request,path,data)=>request.post(base+path,{headers,data});
  assert.equal((await page.request.post(base+'/api/auth/touch',{
    headers:{...headers,Origin:'https://unrelated.invalid'},data:{}
  })).status(),403);
  assert.equal((await page.request.get(base+'/api/v1/tools')).status(),403);
  const other=await page.context().browser().newContext({ignoreHTTPSErrors:true});
  const member={username:'second-member',password:randomUUID()};
  assert.ok((await post(page.request,'/api/users/create',member)).ok());
  assert.ok((await post(other.request,'/api/auth/login',member)).ok());
  const center=base+'/api/training/assessments';
  const {reports}=await (await page.request.get(center)).json();
  assert.equal(reports.length,3);
  assert.deepEqual((await (await other.request.get(center)).json()).reports,[]);
  const savedId=reports[0].id;
  const compareUrl=center+'/compare/'+savedId+'/'+reports[1].id;
  const mismatch=await (await page.request.get(compareUrl)).json();
  assert.match(mismatch.reason,/任务类型不同/);
  assert.deepEqual(mismatch.delta,{});
  assert.ok(Object.values(mismatch.metrics).every(item=>!item.comparable&&item.reason));
  assert.ok(!('rank' in mismatch));
  assert.equal((await other.request.get(compareUrl+'?owner=&admin=true')).status(),400);
  assert.equal((await other.request.get(center+'/'+savedId)).status(),400);
  assert.equal((await post(other.request,'/api/training/remove-assessment',{id:savedId})).status(),400);
  assert.equal((await post(page.request,'/api/training/remove-assessment',{id:savedId})).status(),200);
  assert.ok(!(await page.request.get(center+'/'+savedId)).ok());
  assert.equal((await page.request.get(compareUrl)).status(),400);
  assert.ok(!(await other.request.get(prepared.url)).ok());
  assert.equal((await post(other.request,'/api/training/workbench',{source:'dataset',dataset_id:prepared.id})).status(),400);
  assert.equal((await post(other.request,'/api/training/schedule',{action:'limits',limits:{active:1,jobs:1,datasets:1}})).status(),403);
  assert.ok(!(await other.request.get(base+'/api/training/compare/'+mlpId+'/'+logisticId)).ok());
  assert.equal((await post(other.request,'/api/training/evaluate',{id:mlpId,dataset_id:selected})).status(),400);
  assert.ok((await post(page.request,'/api/training/schedule',{action:'pause'})).ok());
  const queued=await post(other.request,'/api/training',{
    name:'成员任务',algorithm:'cnn',device:'cpu',source:'sample',epochs:1,lr:0.001,submission_id:submission
  });
  assert.equal(queued.status(),202);
  const memberJob=await queued.json();
  const receiptUrl=base+'/api/training/submissions/'+submission;
  assert.deepEqual(await other.request.get(receiptUrl).then(r=>r.json()),memberJob);
  assert.deepEqual(await page.request.get(receiptUrl).then(r=>r.json()),{id:null});
  assert.ok((await page.request.get(base+'/api/training').then(r=>r.json())).jobs.some(j=>j.id===memberJob.id));
  assert.ok((await post(page.request,'/api/users/active',{username:member.username,active:false})).ok());
  assert.equal((await other.request.get(receiptUrl)).status(),401);
  await other.close();
  await click('.account-menu summary');
  await click('[data-action=logout]');
  await page.waitForSelector('#login-submit');
  await page.fill('#username','researcher');
  await page.fill('#password',secret);
  await click('#login-submit');
  await page.waitForSelector('.overview');
  assert.equal(await page.locator('#workspace-nav [data-nav]').count(),12);
  assert.equal(await page.locator('#workspace-nav :is([data-nav=experiments],[data-nav=users],[data-nav=reports],'+
    '[data-nav=etl],[data-nav=operations],[data-action=new],#agent-pending)').count(),0);
  await page.goto(base+'/#reports');
  await page.waitForURL(base+'/#home');
  await page.goto(base+'/training');
  await page.waitForSelector('[data-nav=training][aria-current=page]',{state:'attached'});
  await page.waitForSelector('.nav-group:has([data-nav=training].active) .nav-caption');
  assert.equal(await page.innerText('#main h1'),'手动训练');
  assert.equal((await page.request.get(base+'/api/state')).status(),403);
  assert.equal((await page.request.get(base+'/api/training').then(r=>r.json())).jobs.length,0);
  assert.deepEqual(await page.request.get(base+'/api/training/submissions/'+submission).then(r=>r.json()),{});
  assert.deepEqual(errors,[]);
  console.log('PASS unified HTTPS workspace, shared navigation, guides, CPU training, reports, download, scheduler, CSV, ZIP, mobile dark mode, submission recovery, account isolation and revocation, previews, quotas, five task types, independent test sets and comparison');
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
  const origin=nginx?'https://localhost:'+port:'https://127.0.0.1:'+tlsPort;
  const project='dab-train-'+randomUUID().slice(0,8);
  const files=['compose','-p',project,'-f','compose.yaml','-f','compose.training.yaml'];
  if(gpu)files.push('-f','compose.gpu.yaml');
  if(nginx)files.push('-f','tests/proxy/compose.yaml');
  const compose=(...args)=>execFileSync('docker',[...files,...args],{encoding:'utf8',windowsHide:true,
    env:{...process.env,DATAFORGE_PORT:port,DATAFORGE_TRAINING_ORIGIN:'',DATAFORGE_PLATFORM_ORIGIN:origin},stdio:['ignore','pipe','inherit']}).trim();
  const host=process.env.DATAFORGE_TEST_HOST_CPU==='1';
  if(host&&nginx)throw Error('Linux proxy requires Compose');
  if(host&&gpu)throw Error('Host CPU mode cannot validate GPU deployment');
  const python=process.env.PYTHON||'python';
  let browser, proxy, deviceId, child, closed, code;
  try{
    if(host){
      child=require('node:child_process').spawn(python,['-B','-m','tests.training_host',port,origin],
        {stdio:['pipe','pipe','inherit'],windowsHide:true});
      closed=new Promise((resolve,reject)=>{child.once('close',resolve);child.once('error',reject);});
      const lines=require('node:readline').createInterface({input:child.stdout});
      code=(await lines[Symbol.asyncIterator]().next()).value;
      if(!code)throw Error('Temporary CPU workspace failed to start');
    }else compose('up','-d','--build','--wait','--wait-timeout','120');
    if(gpu){
      const query=['--query-gpu=uuid,name,driver_version,memory.total','--format=csv,noheader,nounits'];
      const actual=compose('exec','-T','trainer','nvidia-smi',...query);
      assert.equal(actual.split('\n').length,1);
      deviceId=actual.split(',')[0].trim();
      const probe=require('node:fs').readFileSync('ops/probe.py','utf8');
      const stats=JSON.parse(compose('exec','-T','trainer','python','-c',
        "__name__='probe'\n"+probe+"\nprint(json.dumps(sample('/tmp')))"));
      assert.equal(stats.gpus.length,1);
      assert.equal(stats.gpus[0].uuid,deviceId);
      const [load,used,total]=compose('exec','-T','trainer','nvidia-smi','-i',deviceId,
        '--query-gpu=utilization.gpu,memory.used,memory.total','--format=csv,noheader,nounits').split(',').map(Number);
      assert.ok(Number.isInteger(total)&&total>0);
      assert.equal(Number(actual.split(',').at(-1)),total);
      assert.equal(stats.gpus[0].memory[1],total*1048576);
      assert.ok(Number.isFinite(stats.gpus[0].load)&&Number.isFinite(load)&&Number.isFinite(used));
      console.log('GPU probe / nvidia-smi samples (% and MiB)',stats.gpus[0].load,load,stats.gpus[0].memory[0]/1048576,used);
      if(process.env.DATAFORGE_TEST_GPU_HOST==='1'){
        const host=execFileSync('nvidia-smi',['-i',process.env.DATAFORGE_GPU_ID||process.env.DAB_GPU_ID||'0',...query],{encoding:'utf8',windowsHide:true});
        assert.equal(actual.trim(),host.trim(),'The worker must see the selected host device');
        console.log('PASS GPU UUID, model, driver and total MiB match host selection',actual.split(',').slice(1).join(',').trim());
      }
      compose('exec','-T','-e','CUDA_VISIBLE_DEVICES=','trainer','python','-c',`
from dataforge.training.worker import probe
try:
    probe()
except SystemExit as error:
    assert 'CUDA 不可用' in str(error)
else:
    raise AssertionError('GPU worker accepted CPU fallback')
`);
      const catalogTest=require('node:fs').readFileSync('tests/gpu_catalog.py','utf8');
      console.log(compose('exec','-T','trainer','python','-c',catalogTest));
    }
    const run=script=>host?execFileSync(python,['-B','-c',script],{encoding:'utf8',windowsHide:true}):compose('exec','-T','web','python','-c',script);
    const fixture=JSON.parse(run(`
import base64, datetime, io, json, zipfile
from openpyxl import Workbook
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
book = Workbook()
sheet = book.active
sheet.append(['id','day','value','status'])
for i in range(1, 31):
    sheet.append([i,datetime.date(2025, 4, i),i * 2,'A' if i % 2 else 'B'])
    sheet.cell(i + 1, 1).number_format = '0000'
book.create_sheet('extra').append(['ignore-second-sheet'])
def make_excel():
    buf = io.BytesIO()
    book.save(buf)
    return base64.b64encode(buf.getvalue()).decode()
excel = dict(valid=make_excel())
sheet['C2'] = '=1+1'
excel['formula'] = make_excel()
print(json.dumps(dict(images=base64.b64encode(out.getvalue()).decode(),excel=excel,
    key=key.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()).decode(),
    cert=cert.public_bytes(s.Encoding.PEM).decode())))
`));
    if(nginx){
      const script=require('node:fs').readFileSync(require.resolve('./proxy/stream.py'),'utf8');
      compose('exec','-T','-d','web','python','-B','-c',script);
    }else{
      proxy=https.createServer({cert:fixture.cert,key:fixture.key},(req,res)=>{
        const upstream=http.request({host:'127.0.0.1',port,path:req.url,method:req.method,headers:req.headers},response=>{
          res.writeHead(response.statusCode,response.headers);
          response.pipe(res);
        });
        upstream.on('error',()=>res.destroy());
        req.pipe(upstream);
      });
      await new Promise(resolve=>proxy.listen(Number(tlsPort),'127.0.0.1',resolve));
    }
    browser=await chromium.launch({channel:process.env.DATAFORGE_CHROME_CHANNEL});
    const checkWeights=input=>execFileSync('docker',[...files,'exec','-T','-e','CUDA_VISIBLE_DEVICES=',
      'trainer','python','-c',`
import io, sys, torch
from PIL import Image
from dataforge.training.inference import run
raw = sys.stdin.buffer.read()
checkpoint = torch.load(io.BytesIO(raw), map_location='cpu', weights_only=True)
assert checkpoint['config']['device'] == 'cuda'
assert 'gpu_uuid' not in checkpoint['validation']
assert [m['epoch'] for m in checkpoint['metrics']] == [1, 2, 3]
assert checkpoint['state_dict'] and all(t.device.type == 'cpu' for t in checkpoint['state_dict'].values())
buf = io.BytesIO()
Image.new('RGB', (32,32), (0,0,0)).save(buf,'PNG')
pred = run(raw, buf.getvalue(), evaluate=False, algorithm='cnn')
assert len(pred) == 1 and pred[0] in checkpoint['meta']['classes']
`],{input,windowsHide:true});
    await exercise(await browser.newPage({ignoreHTTPSErrors:true}),origin,
      host?code:compose('exec','-T','web','cat','/var/lib/dab/setup-code.txt'),Buffer.from(fixture.images,'base64'),checkWeights,fixture.excel,deviceId);
  }finally{
    await browser?.close();
    proxy?.close();
    if(host){
      child?.stdin.end();
      if(closed)assert.equal(await closed,0);
    }else compose('down','-v','--rmi','local');
  }
}

main().catch(err=>{console.error(err);process.exitCode=1;});
