'use strict';

const vm=require('node:vm'), fs=require('node:fs'), assert=require('node:assert/strict');
const source=name=>fs.readFileSync('static/'+name,'utf8');
const fixtures=JSON.parse(fs.readFileSync(0,'utf8'));
const lock=JSON.parse(fs.readFileSync('official/lock.json','utf8'));
fixtures.catalogNames=[...new Set(lock.catalog.map(q=>q.path.split('/')[0].slice('query_'.length)))];
const views={};
const context=vm.createContext({fixtures,views,assert,URLSearchParams,crypto:require('node:crypto'),localStorage:{},location:{hash:'#report/batch1'}});
// Evaluate the same sections as the server, excluding only the DOM startup hooks.
const bundles = JSON.parse(source('bundles.json'));
for (const name of ['reports.js', 'app.js']) {
  const files = bundles[name].filter(path => path !== 'js/main.js');
  vm.runInContext(files.map(source).join('\n;\n'), context, {filename: name});
}
vm.runInContext(`
(async()=>{
  const [e,plan]=fixtures.runs, ds=e.manifest.datasets[0], ids=ds.tasks.map(t=>t.id);
  const catalog={name:'stockindex',dataset_id:ds.id,tasks:ids.length,task_ids:ids,
    engines:['sqlite'],external:[],registered:true,bytes:417020,prepared:true,missing_env:[]};
  state={experiments:fixtures.runs,models:e.models,capabilities:{thinking:true,python:true,python_runtime:'Monty'},
    datasets:[{...ds,task_count:ids.length,scored_count:ids.length,task_ids:ids,engines:['sqlite']},
              {id:'custom',name:'demo',source:'demo',task_count:1,task_ids:['q1'],scored_count:0,engines:['mongodb']}],
    official_dab:{commit:'9f4',datasets:[catalog,{...catalog,name:'external',dataset_id:'ext',external:['postgres'],
      prepared:false,registered:false,missing_env:['DB'],prerequisites:['Import data']}]}
  };
  route=readRoute();
  assert.equal(route.batchId,'batch1');
  assert.equal(selectedRuns(state,route).length,2);
  assert.equal(reportHref(e),'#report/batch1');
  let calls=0;
  api=async(url,payload)=>{
    assert.equal(url,'/api/reports');
    assert.equal(payload.experiment_ids.join(','),[e.id,plan.id].join(','));
    calls++;
    return fixtures.report;
  };
  await loadReport(state,route);
  await loadReport(state,route);
  assert.equal(calls,1);
  for(const tab of Object.keys(reportTabs)) {
    reportView.tab=tab;
    views[tab]=reportsPage();
  }
  assert.match(views.questions,/逐题对比组/);
  assert.match(views.questions,/复跑/);
  assert.match(views.questions,/query1/);
  assert.equal(firstToolDifference([{trace:[{event:'tool',name:'db',arguments:{a:1,b:2}}]},
    {trace:[{event:'tool',name:'db',arguments:{b:2,a:1}}]}]),-1);
  assert.equal(firstToolDifference([{trace:[]},{trace:[{event:'tool',name:'db',arguments:{}}]}]),0);
  assert.match(views.overview,/同一模型的架构差异/);
  assert.match(views.overview,/data-action="q-linked"/);
  assert.match(resultLabel({status:'failed',budget_stop:'trial_tokens'}),/预算停止 · 未评分/);
  const link=fixtures.report.architecture_pairs[0];
  assert.ok(pairButtons(link).includes('q-linked'));
  assert.ok(questionPanels(fixtures.report).some(p=>p.b?.experiment_id===link.candidate_experiment_id&&p.a.experiment_id===link.baseline_experiment_id));
  assert.match(thinkingTable({pair:{...link,architecture:'react'},series:[0,1].map(i=>({model:fixtures.report.groups[i].models[0],label:String(i)})),protocol:'ReAct'}),/data-action="q-linked"/);
  assert.match(views.overview,/基准得分柱状图/);
  assert.match(views.overview,/class="score-bar"/);
  const scores=[0,null,1].map((v,i)=>({model_name:'M'+i,model:'test',scored:v===null?0:1,passed:v,total:1,pass1:v}));
  const sampleGroup={architecture:'vision',question_count:1,complete:true,models:scores};
  const onePass={complete:true,scope:[{id:'ds'}],repeats:1,question_count:2,
    pairs:[{baseline_id:'a',candidate_id:'b',delta:-.5,losses:1,wins:0,decision:'insufficient',small_sample:true}],
    models:['a','b'].map((model_id,i)=>({name:i?'候选':'参照',model_id,scored:2,passed:2-i,pass1:1-i/2,
      questions:[{scores:[1],errors:{}},{scores:[1-i],errors:{}}]}))};
  assert.equal(directCounts(onePass),true);
  assert.match(simpleScores(onePass),/候选 比 参照 少答对 1 题/);
  assert.match(simpleScores(onePass),/样本不足/);
  assert.match(simpleScores(onePass),/费用未知/);
  assert.match(simpleScores({...onePass,pairs:[]}),/仅反映本轮表现/);
  const failedQuestion={...onePass.models[1],questions:[{scores:[1],errors:{}},{scores:[0],errors:{0:'模型接口'}}]};
  for(const change of [
    {repeats:2},{scope:[{id:'ds'},{id:'other'}]},{complete:false},
    {models:[onePass.models[0],failedQuestion]},
    {models:[onePass.models[0],{...onePass.models[1],scored:1}]},
    {models:[onePass.models[0],{...failedQuestion,questions:[{scores:[1],errors:{}},{scores:[null],errors:{}}]}]}
  ]){
    const summary={...onePass,...change};
    assert.ok(!directCounts(summary));
    assert.doesNotMatch(simpleScores(summary),/少答对|多答对|NaN/);
    assert.match(simpleScores(summary),/低 50.0 个百分点/);
  }
  const scoreChart=benchmarkChart({groups:[sampleGroup]},[]);
  assert.ok(scoreChart.includes('0.0% · 通过 0 / 1'));
  assert.ok(scoreChart.includes('100.0% · 通过 1 / 1'));
  assert.ok(scoreChart.includes('未评分'));
  assert.ok(scoreChart.includes('Pass@1 (%)'));
  assert.ok(scoreChart.includes('Fig. 1.'));
  assert.ok(!scoreChart.includes('NaN'));
  for(const kind of ['svg','png','print','zoom']) assert.ok(scoreChart.includes('data-action="figure-'+kind+'"'));
  const part=benchmarkChart({groups:[{...sampleGroup,models:[{...scores[0],model:'<abc>',total:4}],complete:false}]},[]);
  assert.ok(part.includes('部分结果 · 已评分 1 / 4'));
  assert.ok(part.includes('&lt;abc&gt;') && !part.includes('<abc>'));
  const grouped=benchmarkChart({groups:[{...sampleGroup,models:[{...scores[0],datasets:[
    {...scores[0],name:'one'},{...scores[2],name:'two'}
  ]}]}]},[]);
  assert.ok(grouped.includes('>Overall</text>') && grouped.includes('>two</text>'));
  assert.ok(!grouped.includes('NaN'));
  assert.equal(benchmarkPanels({groups:[{...sampleGroup,complete:false}]},[]).length,3);
  assert.match(views.overview,/严格复核（辅助）/);
  assert.match(views.overview,/相对基线/);
  assert.match(views.overview,/&lt;candidate&gt;/);
  assert.doesNotMatch(views.costs,/P95/);
  assert.match(views.failures,/工具错误率/);
  assert.match(views.overview,/class="scope-list"/);
  assert.match(views.overview,/class="report-back" href="#experiments"/);
  assert.match(views.overview,/class="report-brief"/);
  assert.doesNotMatch(views.overview,/引入历史成绩/);
  state.experiments.push({...e,id:'prior',batch_id:'older',stats:{scored:1}});
  assert.match(reportsPage(),/引入历史成绩/);
  state.experiments.pop();
  const selected={group_index:0,dataset_id:'dataset/中文',selections:[{experiment_id:'old',model_id:'modelA'}]};
  location.hash=historyHref(selected);
  route=readRoute();
  assert.deepEqual(JSON.parse(JSON.stringify(route.history)),selected);
  assert.equal(historyHref({...selected,selections:[]}),'#report/batch1');
  const a={task_keys:[['db','a'],['db','b']]},b={task_keys:[['db','b'],['db','c']]};
  assert.equal(historyCount([a,b]),1);
  assert.equal(historyCount([a,b,{task_keys:[['db2','b']]}]),0);
  const original=api;
  api=async(url,body)=>{
    if(url==='/api/reports')return {...fixtures.report};
    assert.equal(url,'/api/reports/history');
    assert.deepEqual(JSON.parse(JSON.stringify(body.selections)),selected.selections);
    const group=fixtures.report.groups[0];
    return {candidates:['not exported'],matched:false,common_count:1,anchor_count:2,warnings:['参考'],
      group:{...group,complete:true,question_count:1,models:group.models.map((m,i)=>({
        ...m,history:i>0,architecture:'react',thinking_mode:'off',repeats:1,differences:i?['思考模式']:[],
        ...(i?selected.selections[0]:{})
      }))}};
  };
  resetReport();
  await loadReport(state,route);
  assert.equal(reportView.tab,'history');
  assert.ok(!('candidates' in reportView.result.history));
  views.historyPanel=reportsPage();
  assert.match(views.historyPanel,/仅供参考/);
  assert.ok(views.historyPanel.includes('共同 1 / 2 题'));
  assert.match(views.historyPanel,/移除全部/);
  api=original;
  resetReport();
  reportView.result=fixtures.report;
  location.hash='';
  assert.equal(readRoute().page,'home');
  state.can_evaluate=true;
  state.training={enabled:true,worker:null,waiting:0,jobs:[],datasets:[]};
  views.workspaceHome=overviewPage();
  assert.match(views.workspaceHome,/新建训练/);
  assert.match(views.workspaceHome,/新建实验/);
  assert.ok(views.workspaceHome.includes('href="#report/batch1"'));
  assert.ok(views.workspaceHome.includes('2 组配置'));
  const adminState=state;
  {
    const prepare='etl training-data workbench';
    const train='algorithms designer training automl jobs registry';
    const evaluate='models datasets experiments assistant protocol';
    const manage='compute scheduler operations users settings';
    const limited='home training-data workbench '+train+' compute scheduler settings';
    for(const [admin,can_evaluate,training_enabled,order] of [
      [true,true,true, ['home reports',prepare,train,evaluate,manage].join(' ')],
      [true,true,false,['home reports',evaluate,prepare,train,manage].join(' ')],
      [true,false,true,limited],
      [false,false,true,limited]
    ]){
      const account={admin,can_evaluate,training_enabled};
      const html=workspaceNavHtml(account);
      const workspace=sidebarSteps('workspace',account),data=sidebarSteps('data',account);
      for(const [target] of [...workspace,...data]){
        if(target==='#rail .rail-links')continue;
        const id=target.match(/data-nav="([^"]+)"/)[1];
        assert.ok(html.includes('data-nav="'+id+'"'),target);
      }
      assert.equal(workspace.some(([target])=>target.includes('"reports"')),can_evaluate);
      assert.equal(data.some(([target])=>target.includes('"etl"')),admin&&can_evaluate);
      assert.equal(data.some(([target])=>target.includes('"compute"')),!training_enabled);
      const ids=Array.from(html.matchAll(/data-nav="([^"]+)"/g),m=>m[1]);
      assert.equal(ids.join(' '),order);
      assert.equal(new Set(ids).size,ids.length);
      assert.equal((html.match(/data-action="new"/g)||[]).length,Number(can_evaluate));
      assert.equal(html.includes('aria-label="大模型评测"'),can_evaluate);
    }
  }
  state={...state,can_evaluate:false,experiments:[]};
  const memberHome=overviewPage();
  assert.match(memberHome,/查看训练步骤/);
  assert.doesNotMatch(memberHome,/新建实验|实验记录|评测报告|报告中心|查看示例报告/);
  assert.ok(!memberHome.includes('href="#reports"'));
  state=adminState;
  views.reportIndex=reportIndexPage();
  assert.ok(views.reportIndex.includes('#report/batch1'));
  location.hash='#experiments';
  assert.equal(readRoute().page,'experiments');
  location.hash='#report';
  assert.equal(readRoute().page,'reports');
  assert.equal(readRoute().reportKey,'');
  location.hash='#report/compare/'+e.id+','+plan.id+'/M2';
  route=readRoute();
  assert.equal(route.baseline,'M2');
  assert.equal(selectedRuns(state,route).length,2);
  assert.equal(trialEstimate(['react','plan'],2,3,5,null,4096).calls,null);
  assert.equal(trialEstimate(['single','plan'],2,3,5,0,4096).outputTokens,null);
  assert.equal(trialEstimate(['single'],2,3,5,0,4096).calls,30);
  assert.equal(trialEstimate(['plan'],1,1,1,50,4096).calls,51);
  assert.equal(trialEstimate(['single','react','plan'],2,3,5,20,4096).calls,1260);
  assert.equal(trialEstimate(['single','react','plan'],2,3,5,20,4096).attempts,90);
  assert.equal(trialEstimate(['single','react','plan'],4,1,2,null,4096).minimum,32);
  assert.equal(trialEstimate(['plan'],1,1,1,5,4096).minimum,2);
  views.datasetsPage=datasetsPage();
  assert.match(views.datasetsPage,/下载文件/);
  assert.equal((views.datasetsPage.match(/<th>主要考查能力/g)||[]).length,1);
  assert.equal((views.datasetsPage.match(/class="ds-item/g)||[]).length,3);
  assert.equal(datasetRows().filter(r=>r.key===ds.id).length,1);
  Object.assign(datasetView,{source:'official',status:'ready',engine:'sqlite',skill:'时间序列分析',query:'股指',open:ds.id});
  views.datasetManaged=datasetsPage();
  assert.match(views.datasetManaged,/重新校验/);
  assert.match(views.datasetManaged,/data-hints="false"/);
  assert.match(views.datasetManaged,/检查连接/);
  assert.equal(datasetRows().filter(datasetVisible).length,1);
  datasetView.engine='postgres';
  assert.match(datasetsPage(),/没有匹配的数据集/);
  Object.assign(datasetView,initialDatasetView,{status:'pending',engine:'setup',open:'ext'});
  views.datasetMissing=datasetsPage();
  assert.match(views.datasetMissing,/尚未设置 DB/);
  assert.equal(datasetRows().filter(datasetVisible).length,1);
  Object.assign(datasetView,initialDatasetView);
  const remote=state.official_dab.datasets[1];
  remote.install={status:'running',message:'下载 25%'};
  assert.equal(datasetRows()[1].bucket,'running');
  assert.match(datasetsPage(),/value="25"/);
  remote.install={status:'failed',message:'检查失败'};
  datasetView.status='error';
  assert.equal(datasetRows().filter(datasetVisible).length,1);
  delete remote.install;
  dbErrors.set(ds.id,'连接失败');
  assert.equal(datasetRows().filter(datasetVisible)[0].id,ds.id);
  dbErrors.clear();
  Object.assign(datasetView,initialDatasetView);
  const plainCopy={...state.datasets[0],id:ds.id+'-nohint',hints:false};
  state.datasets.push(plainCopy);
  assert.equal(datasetRows().length,3);
  assert.equal(datasetRows()[0].versions.filter(v=>v.ready).length,2);
  datasetView.preferPlain=true;
  assert.equal(datasetRows()[0].id,plainCopy.id);
  Object.assign(datasetView,initialDatasetView);
  state.datasets.pop();
  assert.equal(fixtures.catalogNames.length,17);
  for(const name of fixtures.catalogNames) {
    const spec={name,dataset_id:'dab-'+name};
    const connected={source:'dab-official',official:{dataset:name},name:'DAB · '+name};
    const profile=datasetProfile(spec);
    assert.ok(profile.topic && profile.skill && profile.note,name);
    assert.deepEqual(datasetProfile(connected),profile);
    assert.ok(datasetMatches(connected,profile.skill));
    assert.ok(datasetMatches(spec,profile.note));
  }
  assert.ok(datasetMatches(catalog,'股票指数 定投 sqlite'));
  assert.ok(!datasetMatches(catalog,'引用追踪'));
  assert.ok(datasetMatches({id:'demo-retail',source:'demo'},'配送天数'));
  const imported={source:'custom',name:'stockindex',id:'myset',ability:'<candidate>',ability_note:'自定义统计'};
  assert.ok(!datasetMatches(imported,'时间序列分析'));
  assert.ok(datasetMatches(imported,'自定义统计'));
  state.datasets.push(imported);
  datasetView.source='custom';
  assert.equal(datasetRows().filter(datasetVisible).length,1);
  assert.match(datasetsPage(),/&lt;candidate&gt;/);
  imported.ability=null;
  assert.match(datasetsPage(),/未标注/);
  state.datasets.pop();
  Object.assign(datasetView,initialDatasetView);
  api=async()=>ds;
  modal=(title,body)=>views.datasetDetail=body;
  await datasetDetail(ds.id);
  assert.match(views.datasetDetail,/时间序列分析/);
  assert.match(views.datasetDetail,/定投收益/);
  views.protocolPage=protocolPage();
  views.modelsPage=modelsPage();
  assert.doesNotMatch(views.modelsPage,/API Key|••••|未设置/);
  assert.match(views.modelsPage,/未测试/);
  const connection=state.models[0];
  assert.match(modelRow(connection),/并发测试/);
  assert.doesNotMatch(modelRow({...connection,has_key:false}),/并发测试/);
  const levels=[2,4,8,16,32,64,128];
  const testRow={success:3,failed:1,total:4,errors:{'HTTP 429':1},status:'completed',seconds:2,rps:1.5,
    mean_ms:500,output_tps:320,mean_ttft_ms:70,mean_request_tps:99,peak:2,
    samples:[{index:1,input:256,output:3,ttft:0.2,tpot:0.01,seconds:0.23}]};
  const testRun={id:'speed',name:'速度测试',created_at:e.created_at,grading_kind:'benchmark',
    models:[connection],config:{architecture:'benchmark',levels,mode:'both',targets:[256,8192],requests_per_level:128,max_tokens:512},
    status:'completed',total:1792,stats:{success:3,completed:4,seconds:2,failed:1},
    results:[...levels,...levels].map(x=>({...testRow,concurrency:x}))};
  views.contextResults=detailPage(testRun,null);
  assert.match(views.contextResults,/短上下文/);
  assert.match(views.contextResults,/长上下文/);
  assert.match(views.contextResults,/图 1/);
  assert.match(views.contextResults,/表 1/);
  assert.match(views.contextResults,/首 Token 等待/);
  assert.match(views.contextResults,/HTTP 429 × 1/);
  assert.match(views.contextResults,/320.00/);
  assert.doesNotMatch(views.contextResults,/P[0-9]{2}|TPOT|TTFT|Pass@1/);
  const latencies={...testRun,config:{...testRun.config,levels:[1,2,4],targets:[256],mode:'short',requests_per_level:100},
    results:[1,2,4].map(width=>({...testRow,target:256,concurrency:width,peak:width,total:100,success:100,failed:0,
      success_rate:1,p50_ms:1000,p95_ms:2000,p99_ms:2500,p50_ttft_ms:100,p95_ttft_ms:200*width,p99_ttft_ms:950}))};
  const dist=benchmarkSeries(latencies)[0];
  assert.equal(recommendedLevel(latencies,dist,latencyDefaults).width,4);
  assert.equal(recommendedLevel(latencies,dist,{...latencyDefaults,first:'0.5'}).width,2);
  assert.equal(recommendedLevel({...latencies,status:'cancelled'},dist,latencyDefaults),null);
  assert.equal(recommendedLevel({...latencies,config:{...latencies.config,requests_per_level:null}},dist,latencyDefaults),null);
  assert.equal(checkedLimits({...latencyDefaults,success:''}),null);
  assert.equal(checkedLimits({...latencyDefaults,success:'101'}),null);
  dist.rows[2].success_rate=.95;dist.rows[2].success=95;dist.rows[2].failed=5;
  dist.rows[1].peak=1;
  assert.equal(recommendedLevel(latencies,dist,latencyDefaults).width,1);
  dist.rows[0].success=10;dist.rows[0].failed=90;
  assert.equal(recommendedLevel(latencies,dist,latencyDefaults),null);
  views.latency=detailPage(latencies,null);
  assert.match(views.latency,/建议 4 路/);
  assert.match(views.latency,/耗时 P99/);
  state.experiments.unshift(testRun);
  views.speedIndex=experimentsPage();
  assert.ok(views.speedIndex.includes('href="#experiments/speed"'));
  assert.match(views.speedIndex,/2–128 路 · 7 档/);
  testRun.status='running';
  testRun.results=[];
  views.speedProgress=experimentsPage();
  assert.match(views.speedProgress,/并发测试进度/);
  const activeRun={...testRun,config:{...testRun.config,levels:[1,2,4],requests_per_level:null},
    total:14,results:[{...testRow,concurrency:1,total:1,success:1,failed:0}],
    current:{...testRow,concurrency:2,total:2,success:1,failed:0,stage:2,status:'running',target:256}};
  const activePage=detailPage(activeRun,null);
  assert.ok(activePage.includes('第 2 / 6 档'));
  assert.match(activePage,/还剩 1 次请求。下一档 4 路/);
  assert.ok(activePage.indexOf('sweep-table')<activePage.indexOf('journal-figure'));
  assert.ok(activePage.includes('class="sweep-active"'));
  assert.match(activePage,/本档进度/);
  assert.ok(activePage.includes('<td>1 / 2</td>'));
  assert.ok(activePage.includes('<td>0 / 4</td>'));
  assert.match(activePage,/每档一批/);
  assert.deepEqual(benchmarkSeries(activeRun).map(s=>s.rows.map(r=>r.total)),[[1,2,4],[1,2,4]]);
  activeRun.current={...activeRun.current,stage:3,concurrency:4,total:4};
  assert.match(benchmarkProgress(activeRun),/下一档 1 路（8,192 Token）/);
  state.experiments.shift();
  views.performance=performanceTable([{name:'Model',performance:{elapsed:10,peak:128,success:200,
    failed:2,trials_per_second:10,rps:20,mean_ms:200,p95_ms:350}}]);
  assert.match(views.performance,/128/);
  assert.match(views.performance,/200 ms/);
  assert.match(modelRow({...connection,has_key:false}),/配置密钥/);
  assert.doesNotMatch(modelRow({...connection,has_key:false}),/data-action="test-model"/);
  ui.connections[connection.id]={pending:true};
  assert.match(modelRow(connection),/测试中…/);
  ui.connections[connection.id]={error:'<candidate>'};
  views.failedConnection=modelsPage();
  assert.match(views.failedConnection,/&lt;candidate&gt;/);
  assert.match(views.failedConnection,/重新测试/);
  ui.modelSearch='missing-model-123';
  assert.match(modelsPage(),/data-action="clear-model-search"/);
  ui.modelSearch='';
  ui.connections[connection.id]={seconds:0.8,at:e.created_at};
  assert.match(modelRow(connection),/连接正常/);
  delete ui.connections[connection.id];
  views.experimentsPage=experimentsPage();
  assert.equal(groupRuns(state.experiments).length,1);
  assert.match(views.experimentsPage,/展开成绩/);
  assert.ok(views.experimentsPage.includes('href="#report/batch1"'));
  assert.doesNotMatch(views.experimentsPage,/focus-panel/);
  const oldStatus=e.status;
  e.status='running';
  views.active=experimentsPage();
  e.status=oldStatus;
  for (const key of ['react','plan']) {
    assert.ok(views.active.includes('class="bench-line" data-arch="'+key+'"'));
    assert.ok(views.overview.includes('<tr data-arch="'+key+'"'));
  }
  openGroups.add('batch1');
  views.batchOpen=experimentsPage();
  assert.equal((views.batchOpen.match(/class="child-line"/g)||[]).length,2);
  openGroups.clear();
  home.architecture='plan';
  assert.doesNotMatch(experimentsPage(),/展开成绩/);
  assert.match(experimentsPage(),/找到 1 组实验/);
  home.architecture='all';
  const scoredRun={...e,models:[e.models[0]],stats:{...e.stats,pass1:0}};
  const renderScore=()=>rowsForGroup(groupRuns([scoredRun])[0]);
  assert.match(renderScore(),/<meter [^>]*value="0"/);
  scoredRun.stats.pass1=null;
  assert.doesNotMatch(renderScore(),/<meter/);
  scoredRun.stats.pass1=1;
  scoredRun.models=e.models;
  assert.doesNotMatch(renderScore(),/<meter/);
  ui.search='missing-experiment-123';
  assert.match(experimentsPage(),/data-action="clear-filters"/);
  ui.search='';
  assert.match(views.datasetsPage,/data-action="run-dataset"/);
  localStorage.getItem=()=>JSON.stringify({name:'定制工作台',logo:'https://example.org/test'});
  assert.equal(savedIdentity().name,'定制工作台');
  assert.equal(savedIdentity().logo,'');
  localStorage.getItem=()=>'{';
  assert.equal(savedIdentity().name,'DataForge');
  await assert.rejects(readLogo({type:'image/svg+xml',size:14}),/PNG/);
  await assert.rejects(readLogo({type:'image/png',size:3000000}),/2 MB/);
  views.detail=detailPage(e,{models:[],pairs:[]});
  views.config=configPanel(e);
  views.logs=logsPanel(e);
  detail=e;
  modal=(title,body)=>views.trace=body;
  showTrace(e.results[0].id);
  assert.match(views.trace,/两种判定不一致/);
  const stop={};
  for (const [name,fn] of Object.entries({newExperiment,chooseRuns,modelForm,importDab,importJson,settingsForm,clone:()=>newExperiment(e)})) {
    modal=(title,body)=>{views[name]=body;throw stop;};
    try {fn();} catch(error) {if(error!==stop) throw error;}
  }
  assert.match(views.newExperiment,/name="architectures"/);
  assert.match(views.newExperiment,/并发性能测试/);
  assert.doesNotMatch(views.clone,/experiment-modes/);
  const performanceHost={set innerHTML(markup){views.performanceForm=markup;throw stop;}};
  try {benchmarkForm(e.models[0].id,performanceHost);}
  catch(error){if(error!==stop)throw error;}
  assert.match(views.performanceForm,/name="connection"/);
  assert.equal((views.performanceForm.match(/name="level" value="[0-9]+" checked/g)||[]).length,7);
  assert.match(views.performanceForm,/逐档增加/);
  assert.match(views.performanceForm,/value="batch" selected/);
  assert.match(views.performanceForm,/value="short" selected/);
  assert.match(views.performanceForm,/name="total"[^>]+max="1024"/);
  assert.match(views.performanceForm,/name="long_tokens"/);
  assert.match(views.performanceForm,/name="max_tokens"/);
  assert.doesNotMatch(views.performanceForm,/name="architectures"/);
  modal=(title,body)=>{views.datasetBenchmark=body;throw stop;};
  try {newExperiment(null,[],null,{id:e.models[1].id,concurrency:128});}
  catch(error){if(error!==stop)throw error;}
  assert.match(views.datasetBenchmark,/name="concurrency"[^>]+max="128"[^>]+value="128"/);
  assert.ok(views.datasetBenchmark.includes('name="model_ids" value="'+e.models[1].id+'"  checked'));
  for(const label of ['Single-Pass SQL','ReAct','Plan-and-Execute']){
    assert.ok(views.newExperiment.includes(label));
    assert.ok(views.experimentsPage.includes(label));
  }
  assert.match(views.newExperiment,/title="先规划后执行/);
  assert.match(views.newExperiment,/name="thinking_mode"/);
  assert.match(views.newExperiment,/value="compare">开关对比/);
  assert.match(views.newExperiment,/name="thinking_api"/);
  assert.match(views.newExperiment,/class="bank-skill">时间序列分析/);
  for (const key of ['single','react','plan']) {
    assert.ok(views.newExperiment.includes('class="check" data-arch="'+key+'"'));
  }
  assert.match(views.settingsForm,/恢复默认/);
  assert.match(views.settingsForm,/导航栏预览/);
  assert.match(views.newExperiment,/name="task-0"/);
  assert.match(views.newExperiment,/name="task-1" value="query3" +disabled/);
  assert.match(views.newExperiment,/已选 0 题/);
  assert.match(views.modelForm,/name="version"/);
  assert.match(views.chooseRuns,/name="experiment_ids"/);
  assert.match(views.newExperiment,/name="max_steps"[^>]*value=""/);
  assert.doesNotMatch(views.newExperiment,/name="max_steps"[^>]*(?: max=| required)/);
  assert.match(views.clone,/name="max_steps"[^>]+value="20"/);
  // A minimal in-memory form exercises event handlers and payload serialization.
  const button=()=>({addEventListener(type,fn){this[type]=fn;},setAttribute(k,v){this[k]=v;}});
  const all=button(), five=button(), submit=button(), controls={};
  const nodes={
    '#baseline':{value:e.models[0].id},'#data-source':{value:'official'},
    '#run-warning':{classList:{toggle(){}}},'#bank-tag':{value:'',options:[{}]}
  };
  for(const key of ['clear','ready','quick','matches','full'])nodes['#bank-'+key]=button();
  function mockFields(bank) {
    nodes['#data-source'].value=bank.source;
    nodes['#bank-tag'].value='';
    return bank.groups.map((d,i)=>{
      const main={checked:d.initial,value:d.id,name:'dataset_ids',disabled:!d.ready};
      const tasks=d.tasks.map(t=>({value:t.id,checked:d.selected.has(t.id),name:'task-'+i,
        label:{},closest(){return this.label;},disabled:!d.ready}));
      const details={},tally={};
      return {
        main,tasks,details,tally,dataset:{idx:String(i),source:d.source},
        querySelector:q=>q==='.bank-tally'?tally:q==='.task-list'?details:main, querySelectorAll:()=>tasks
      };
    });
  }
  let fields=mockFields(experimentBank());
  const models=e.models.map((m,i)=>({name:'model_ids',value:m.id,checked:!i}));
  const architectures=Object.keys(arch).filter(k=>!['vision','text'].includes(k)).map(value=>({value,checked:value==='react'}));
  const pending={prepend(node){this.note=node},querySelector(){return this.cancel},cancel:{}};
  globalThis.window={addEventListener(){},removeEventListener(){}};
  globalThis.setInterval=()=>1;
  globalThis.clearInterval=()=>{};
  const form={
    children:[pending],
    ...button(),elements:{max_steps:{value:'20'},repeats:{value:'1'},max_tokens:{value:'4096'},python_tool:{}},
    querySelector:q=>q==='.form-actions'?pending:q==='#run-estimate'?controls[q]:q==='[type=submit]'?submit:q.includes('repeat-five')?five:all
  };
  globalThis.document={
    documentElement:{lang:'zh-CN'},
    createElement(){return {remove(){pending.note=null}};},
    querySelector(q){
      if(q==='#modal-form')return form;
      return nodes[q] || (controls[q]??={});
    },
    querySelectorAll(q){
      if(q.includes('data-bank-source'))return [];
      if(q.includes('.dataset-choice'))return fields;
      const options=q.includes('model_ids')?models:architectures;
      return q.includes(':checked')?options.filter(o=>o.checked):options;
    }
  };
  let post;
  modal=()=>{};
  bindForm=fn=>post=fn;
  toast=()=>{};
  state.datasets.find(d=>d.id===ds.id).snapshot_id='before';
  state.models[0].snapshot_id='model-before';
  newExperiment();
  state.datasets=state.datasets.map(d=>({...d,snapshot_id:'changed'}));
  state.models=state.models.map(m=>({...m,snapshot_id:'changed'}));
  assert.ok(submit.disabled);
  nodes['#bank-quick'].click();
  assert.match(controls['#run-estimate'].innerHTML,/3 次试验/);
  form.elements.thinking_mode={value:'compare'};
  form.change({target:form.elements.thinking_mode});
  assert.match(controls['#run-estimate'].innerHTML,/6 次试验/);
  assert.match(controls['#run-estimate'].innerHTML,/2 种模式/);
  form.elements.thinking_mode.value='default';
  form.change({target:form.elements.thinking_mode});
  assert.ok(fields[1].main.disabled);
  assert.ok(fields[2].disabled);
  assert.ok(controls['#bank-filter'].hidden);
  all.click();
  five.click();
  models[1].checked=true;
  form.change({target:models[1]});
  assert.match(controls['#run-estimate'].innerHTML,/90 次试验/);
  fields[0].tasks[1].checked=false;
  form.change({target:fields[0].tasks[1]});
  assert.equal(fields[0].main.indeterminate,true);
  assert.match(controls['#run-estimate'].innerHTML,/60 次试验/);
  nodes['#data-source'].value='demo';
  fields[2].main.checked=true;
  form.change({target:fields[2].main});
  assert.ok(submit.disabled);
  assert.ok(fields[2].main.disabled);
  assert.match(controls['#bank-limit'].textContent,/MongoDB/);
  nodes['#data-source'].value='official';
  form.change({target:nodes['#data-source']});
  assert.equal(submit.disabled,false);
  api=async(url,payload)=>{
    assert.equal(url,'/api/batches');
    assert.ok(pending.cancel.hidden);
    assert.match(pending.note.textContent,/请勿刷新/);
    assert.equal(payload.model_ids[0],models[1].value);
    assert.equal(payload.snapshots.datasets[ds.id],'before');
    assert.equal(payload.snapshots.models[models[0].value],'model-before');
    assert.ok(payload.submission_id);
    assert.equal(payload.task_ids[ds.id].join(','),[ids[0],ids[2]].join(','));
    assert.equal(Object.keys(payload.task_ids).length,1);
    assert.equal(payload.architectures.join(','),'single,react,plan');
    assert.equal(payload.python_tool,true);
    assert.equal(payload.repeats,5);
    assert.equal(payload.trial_timeout,600);
    assert.equal(payload.concurrency,3);
    return {id:'new-batch',experiments:fixtures.runs};
  };
  const values={baseline:models[1].value,trial_timeout:'600',concurrency:'3',repeats:'5',max_steps:'20',max_tokens:'4096',temperature:'0',
    model_ids:models.map(m=>m.value),architectures:architectures.map(a=>a.value),dataset_ids:[ds.id]};
  await post({get:k=>values[k],getAll:k=>values[k],has:k=>k==='python_tool'});
  assert.equal(location.hash,'report/new-batch');
  assert.equal(pending.note,null);
  assert.equal(pending.cancel.hidden,false);
  const lostForm={};
  let posts=0, reads=0;
  api=async(url,body)=>{
    if(body){
      posts++;
      throw Object.assign(Error('offline'),{unknown:true});
    }
    assert.ok(url.startsWith('/api/submissions/'));
    if(++reads===1)throw Error('still offline');
    return {id:'saved',experiment_ids:['run']};
  };
  await assert.rejects(submitRun(lostForm,'/api/batches',{}),/实验记录/);
  assert.equal((await submitRun(lostForm,'/api/batches',{})).experiments[0].id,'run');
  assert.equal(posts,1);
  assert.equal(reads,2);
  assert.match(views.overview,/复跑批次/);
  assert.match(views.overview,/只接受单值，附加说明、单位或输出对象可能导致分歧/);
  assert.doesNotMatch(reportsPage(),/复跑批次/);
  let read=0;
  api=async(url,body)=>{
    assert.equal(body,undefined);
    assert.equal(url,'/api/experiments/'+e.id);
    read++;
    return e;
  };
  await prepareBatchReplay();
  assert.equal(read,0);
  location.hash='#report/batch1';
  route=readRoute();
  // Put a SQL-only experiment first so that restoring the Python choice
  // requires consulting the other architecture's configuration.
  e.config.architecture='single';
  e.config.repeats=5;
  plan.config.python_tool=true;
  e.models.reverse();
  e.manifest.datasets[0].tasks=e.manifest.datasets[0].tasks.filter(t=>t.id!==ids[1]);
  nodes['#baseline'].value='';
  modal=(title,body)=>{views.replay=body;};
  await prepareBatchReplay();
  assert.equal(read,1);
  assert.match(views.replay,/可勾选新模型/);
  assert.match(views.replay,/name="architectures" value="single" checked/);
  assert.match(views.replay,/name="architectures" value="plan" checked/);
  assert.doesNotMatch(views.replay,/name="architectures" value="react" checked/);
  assert.match(views.replay,/name="python_tool" checked/);
  assert.match(views.replay,/name="repeats"[^>]+value="5"/);
  assert.match(views.replay,/name="max_tokens"[^>]+value="4096"/);
  assert.match(views.replay,/name="task-0" value="query1" checked/);
  assert.doesNotMatch(views.replay,/name="task-0" value="query2" checked/);
  assert.match(nodes['#baseline'].innerHTML,/value="M2" selected/);
  // Exercise the full-size catalog without reading the runtime DB or invoking a model.
  const counts=[3,3,2,4,5,10,4,3,7,10,13,4,10,3,10,10,3];
  const specs=counts.map((n,i)=>{
    const task_ids=Array.from({length:n},(_,j)=>'query'+(j+1));
    const name=i?'group'+i:'stockindex';
    return {name,dataset_id:'set'+i,tasks:n,task_ids,engines:[i===5?'mongodb':'sqlite'],
      registered:i<3,prepared:i<3,questions:task_ids.map((id,j)=>({id,
        question:'Question '+i+' '+id+' <candidate>',tags:['official-dab',name,j?'时间分析':'排序比较']}))};
  });
  const localData=d=>({id:d.dataset_id,name:d.name,source:'dab-official',task_ids:d.task_ids,engines:d.engines,
    task_count:d.tasks,scored_count:d.tasks,hints:true});
  const custom=state.datasets.find(d=>d.source==='demo');
  state.official_dab={datasets:specs,catalog_tasks:104};
  state.datasets=[...specs.slice(0,2).map(localData),custom];
  nodes['#bank-tag'].options=[{},{},{}];
  const resetPicker=()=>{
    fields=mockFields(experimentBank());
    models.forEach((m,i)=>m.checked=!i);
    architectures.forEach(a=>a.checked=a.value==='react');
    form.elements.repeats.value='1';
    modal=(title,body)=>views.catalogPicker=body;
    newExperiment();
  };
  resetPicker();
  assert.equal(fields.length,35); // 17 datasets with and without hints plus Retail.
  assert.equal(controls['#bank-hints'].hidden,false);
  assert.ok(fields[2].main.disabled); // A registered catalog row with no local data.
  assert.equal(fields[2].tasks.filter(t=>!t.disabled).length,0);
  assert.match(views.catalogPicker,/17 个数据集 · 104 题/);
  assert.match(views.catalogPicker,/Question 16 query3 &lt;candidate&gt;/);
  assert.match(views.catalogPicker,/name="task-16" value="query3" +disabled/);
  assert.match(controls['#bank-progress'].innerHTML,/可选 6 题/);
  assert.ok(submit.disabled);
  assert.ok(nodes['#bank-full'].disabled);
  nodes['#bank-ready'].click();
  assert.match(controls['#run-estimate'].innerHTML,/6 次试验/);
  nodes['#bank-tag'].value='排序比较';
  form.change({target:nodes['#bank-tag']});
  assert.equal(fields[1].tasks[1].label.hidden,true);
  assert.equal(fields[5].details.open,true);
  assert.match(controls['#bank-limit'].textContent,/匹配 17 题/);
  assert.match(controls['#bank-summary-title'].textContent,/已选 6 题/);
  assert.match(controls['#bank-limit'].textContent,/4 道已选题不在筛选内/);
  assert.ok(nodes['#bank-ready'].hidden);
  nodes['#bank-matches'].click();
  assert.match(controls['#run-estimate'].innerHTML,/2 次试验/);
  fields[2].tasks[0].checked=true; // A disabled control must never enter a request.
  let submitted;
  api=async(url,payload)=>{
    assert.equal(url,'/api/batches');
    submitted=payload;
    return {id:'preview',experiments:[e]};
  };
  const submitPicker=()=>post({get:k=>k==='repeats'?'1':values[k],
    getAll:k=>k==='architectures'?architectures.filter(a=>a.checked).map(a=>a.value):
      k==='model_ids'?[models[0].value]:[],has:()=>false});
  await submitPicker();
  assert.equal(submitted.dataset_ids.join(','),'set0,set1');
  assert.equal(submitted.task_ids.set1.join(','),'query1');
  nodes['#bank-clear'].click();
  assert.ok(submit.disabled);
  await assert.rejects(submitPicker(),/请选择|请先选择/);
  nodes['#bank-quick'].click();
  assert.match(controls['#run-estimate'].innerHTML,/3 次试验/);
  const noHint={...localData(specs[4]),id:'set4-nohint',hints:false};
  specs[4].prepared=true;
  state.datasets.push(noHint);
  const plain=experimentBank(null,noHint.id);
  assert.equal(plain.source,'plain');
  assert.ok(plain.groups.find(g=>g.id===noHint.id).ready);
  assert.ok(!plain.groups.find(g=>g.id==='set4').ready);
  const mixed=experimentBank({manifest:{datasets:[
    {id:'set0',tasks:[{id:'query1'}]}, {id:noHint.id,tasks:[{id:'query2'}]}
  ]}});
  const diag=experimentBank({diagnostic:{kind:'selection'},manifest:{datasets:[{id:noHint.id,tasks:[{id:'query2'}]}]}});
  assert.equal(diag.total,1);
  assert.equal(diag.source,'plain');
  assert.match(datasetChoices(diag),/1 个数据集 · 1 题/);
  assert.deepEqual([...quickSample({id:'invoice-zh-v2',tasks:[{id:'bill-02'}]})],['bill-02']);
  assert.equal(mixed.source,'replay');
  assert.equal(mixed.groups.filter(g=>g.source==='replay').length,2);
  assert.equal(mixed.groups.filter(g=>g.source==='replay').map(g=>[...g.selected][0]).join(','),'query1,query2');
  assert.equal(experimentBank(null,custom.id).source,'demo');
  const importedSet={...custom,id:'custom-one',name:'Imported',source:'custom'};
  state.datasets.push(importedSet);
  const categories=experimentBank(null,importedSet.id);
  assert.equal(categories.source,'custom');
  const tabs=datasetChoices(categories);
  for(const key of ['demo','official','custom']){
    assert.ok(tabs.includes('data-bank-source="'+key+'"'));
    assert.ok(datasetsPage().includes('data-ds-source="'+key+'"'));
  }
  assert.ok(!tabs.includes('data-bank-source="plain"'));
  assert.equal((tabs.match(/17 个数据集 · 104 题/g)||[]).length,1);
  assert.ok(tabs.includes('id="bank-hints"'));
  state.datasets=[];
  resetPicker();
  assert.match(controls['#bank-progress'].innerHTML,/可选 0 题/);
  assert.ok(submit.disabled);
  assert.ok(nodes['#bank-ready'].disabled);
  assert.match(views.catalogPicker,/Question 16 query3/);
  for(const d of specs) d.prepared=d.registered=true;
  state.datasets=specs.map(localData);
  state.datasets[8].task_ids=['missing'];
  resetPicker();
  assert.ok(nodes['#bank-full'].disabled);
  state.datasets[8]=localData(specs[8]);
  resetPicker();
  assert.equal(nodes['#bank-full'].disabled,false);
  nodes['#bank-full'].click();
  assert.match(controls['#bank-summary-title'].textContent,/已选 104 题/);
  assert.ok(nodes['#bank-ready'].hidden);
  assert.equal(nodes['#bank-full']['aria-pressed'],'true');
  await submitPicker();
  assert.equal(submitted.dataset_ids.length,17);
  assert.equal(Object.values(submitted.task_ids).flat().length,104);
  all.click();
  assert.ok(nodes['#bank-full'].disabled);
  assert.ok(submit.disabled);
  assert.match(nodes['#run-warning'].textContent,/MongoDB/);
  assert.match(controls['#bank-summary-title'].textContent,/已选 104 题/);
  await assert.rejects(submitPicker(),/MongoDB/);
  architectures[0].checked=false;
  form.change({target:architectures[0]});
  assert.equal(submit.disabled,false);
  assert.match(controls['#run-estimate'].innerHTML,/208 次试验/);
  const bills=Array.from({length:10},(_,i)=>({id:'bill-'+String(i+1).padStart(2,'0'),
    filename:'发票'+(i+1)+'.pdf',tags:['PDF','单页'],question:'识别'}));
  state.datasets.push({id:'invoice-zh-v2',name:'发票测试',source:'invoice',questions:bills,
    task_ids:bills.map(t=>t.id),engines:['image'],task_count:10,scored_count:10});
  globalThis.Event=class Event {};
  const defaults={system:'系统指令',user:'原有要求'};
  state.capabilities.ocr_prompt=defaults;
  state.capabilities.ocr_type_rule='电子发票（铁路电子客票）、机票、高速票、其他';
  state.capabilities.ocr_prompt_limit=12000;
  const makeText=value=>({value,maxLength:12000,focus(){},setSelectionRange(){},setCustomValidity(s){this.error=s;}});
  const systemInput=nodes['#ocr-system']=makeText(defaults.system);
  const userInput=nodes['#ocr-instructions']=makeText(defaults.user);
  const shortcuts={};
  const promptBox=nodes['#ocr-prompt']={querySelector(selector){
    assert.equal(selector,'.ocr-shortcuts');
    return shortcuts;
  }};
  const pressRule=rule=>promptBox.onclick({target:{closest(){return {dataset:{rule}};}}});
  const sourceNode=nodes['#data-source'];
  sourceNode.dispatchEvent=()=>form.change({target:sourceNode});
  resetPicker();
  assert.match(views.catalogPicker,/Direct LLM/);
  assert.match(views.catalogPicker,/原有要求/);
  assert.equal(promptBox.disabled,true);
  const direct=controls['#direct-llm'];
  direct.checked=true;
  direct.onchange();
  assert.equal(sourceNode.value,'invoice');
  assert.equal(architectures.some(a=>a.checked),false);
  assert.equal(controls['#python-options'].hidden,true);
  assert.equal(promptBox.hidden,false);
  assert.equal(shortcuts.hidden,false);
  assert.equal(userInput.readOnly,false);
  pressRule('types');pressRule('zeros');pressRule('zeros');
  assert.equal((userInput.value.match(/连续的 0/g)||[]).length,1);
  assert.match(userInput.value,/电子发票（铁路电子客票）/);
  systemInput.value='系统提示词2';
  nodes['#bank-quick'].click();
  assert.match(controls['#run-estimate'].innerHTML,/3 次模型调用/);
  await submitPicker();
  assert.equal(submitted.architectures.join(','),'vision');
  assert.equal(submitted.ocr_prompt.user,userInput.value);
  assert.equal(submitted.ocr_prompt.system,'系统提示词2');
  const saved={architecture:'vision',system_prompt:'<guard>',user_prompt:'新提示</textarea>'};
  const editor=ocrPromptEditor(defaults,{manifest:saved},12000);
  assert.ok(editor.includes('新提示&lt;/textarea&gt;'));
  assert.ok(!editor.includes('<guard>'));
  pressRule('reset');
  assert.equal(userInput.value,defaults.user);
  assert.equal(systemInput.value,defaults.system);
  assert.equal(submitted.task_ids['invoice-zh-v2'].join(','),'bill-01,bill-05,bill-07');
  assert.equal(submitted.python_tool,false);
  direct.checked=false;
  direct.onchange();
  assert.equal(sourceNode.value,'official');
  assert.equal(promptBox.disabled,true);
  assert.equal(architectures[1].checked,true);
  sourceNode.value='invoice';
  sourceNode.dispatchEvent();
  assert.equal(direct.checked,true);
  architectures[2].name='architectures';
  architectures[2].checked=true;
  form.change({target:architectures[2]});
  assert.equal(sourceNode.value,'official');
  assert.equal(direct.checked,false);
  assert.equal(architectures[2].checked,true);
  assert.equal(architectures[1].checked,false);
  assert.match(invoiceResult({passed:false,grading:{filename:'a.pdf',image_ids:['p1','p2'],
    fields:{票号:{actual:'<script>',expected:'abc',passed:false}}}}),/&lt;script&gt;/);
  const ocrRows=bills.map((b,i)=>({
    id:b.id,task_id:b.id,model_id:'reader',model_name:'Reader',passed:i!==3,status:'completed',repeat:0,
    grading:{valid_json:true,filename:b.filename,image_ids:['page1'],fields:{
      发票类型:{expected:'电子发票（铁路电子客票）',actual:i===3?'铁路电子客票':'电子发票（铁路电子客票）',passed:i!==3},
      发票号码:{expected:'00001',actual:'00001',passed:true},
      发票金额:{expected:'1.00',actual:'1',passed:true},
      发票日期:{expected:'2024-01-01',actual:'2024年1月1日',passed:true}
    }}
  }));
  const sample={id:'invoice-run',models:[{id:'reader',name:'Reader'}],status:'completed',
    name:'票据识别',config:{architecture:'vision',repeats:1},total:10,grading_kind:'invoice',
    results:ocrRows,stats:{completed:10,scored:10,passed:9,pass1:.9},manifest:{protocol:'invoice-zh-v2',datasets:[]}};
  const ocrModel={...ocrModels(sample)[0],model_id:'reader',experiment_id:sample.id,model:'Reader',pass1:.9};
  const ocrGroup={grading_kind:'invoice',protocol:'invoice-zh-v2',architecture:'vision',models:[ocrModel],complete:true,question_count:10,repeats:1,experiment_ids:[sample.id]};
  resetReport();
  route={page:'report',reportKey:'ocr',ids:[sample.id]};
  state.experiments=[sample];
  api=async url=>url==='/api/reports'?{groups:[ocrGroup]}:sample;
  await loadReport(state,route);
  views.ocrReport=reportsPage();
  views.ocrDetail=detailPage(sample,{});
  for(const page of [views.ocrReport,views.ocrDetail]){
    assert.match(page,/97.5%/);
    assert.match(page,/90.0%/);
    assert.ok(page.includes('39 / 40'));
    assert.match(page,/识别不完整/);
    assert.ok(page.indexOf('发票4.pdf')<page.indexOf('发票1.pdf'));
  }
  assert.match(views.ocrReport,/各字段识别准确率/);
  assert.doesNotMatch(views.ocrReport,/Pass@1 by capability/);
  assert.equal((views.ocrReport.match(/<g role="img"/g)||[]).length,4);
  assert.ok(!JSON.stringify(reportView.result).includes('00001'));
  ocrState.filter='failed';
  assert.doesNotMatch(ocrReview(ocrRows),/发票1.pdf/);
  ocrState.field='发票号码';
  assert.doesNotMatch(ocrReview(ocrRows),/发票4.pdf/);
  assert.ok(!ocrCsv(ocrRows).includes('发票4.pdf'));
  ocrState.field='发票类型';
  const csvExample=ocrCsv(ocrRows.map(r=>({...r,model_name:'=SUM(1,1)'})));
  assert.ok(csvExample.includes("'=SUM(1,1)"));
  assert.ok(!csvExample.includes('发票号码'));
  const promptLink=historyHref({...selected,prompt_model_id:'m1'});
  assert.equal(historyOptions(promptLink.split('?')[1]).prompt_model_id,'m1');
  const promptRow=(wrong,i)=>({invoice_fields:{号码:{passed:1,scored:2}},
    questions:[{dataset_id:'d',task_id:'t1',scores:i?[1,0]:[0,1],errors:{},wrong_fields:{号码:[wrong]}}]});
  const paired={scope:[{id:'d',name:'票据'}],models:[promptRow(0,0),promptRow(1,1)]};
  assert.equal(promptFieldCounts(paired)[0].fixed,1);
  assert.equal(promptFieldCounts(paired)[0].broken,1);
  const turns=reviewRows({a:paired.models[0],b:paired.models[1],g:paired,prompts:true,history:true},false);
  assert.ok(turns[0].fixed&&turns[0].broken);
  assert.equal(turns[0].added[0],'号码');
  assert.equal(fieldMistakes(turns[0].a,'toString').length,0);
  const skipped={...ocrRows[0],passed:null,status:'failed'};
  assert.equal(ocrCounts(ocrModels({...sample,results:[skipped]})[0]).rate,null);
  assert.equal(ocrMistakes(skipped).length,0);
  assert.equal(ocrReason({grading:{valid_json:false}},{}),'JSON 格式错误');
  assert.equal(ocrReason(ocrRows[0],{actual:null}),'漏识别');
  await loadOcrList(state);
  assert.equal(ocrListScores.get(sample.id).rate,.975);
})()
`,context).then(()=>process.stdout.write(JSON.stringify(views))).catch(error=>{
  process.stderr.write(error.stack); process.exitCode=1;
});
