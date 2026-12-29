document.addEventListener('click',async event=>{
  if(event.target.closest('.skip-link')){event.preventDefault();$('#main').focus();return;}
  const link=event.target.closest('#rail a[href^="#"]');
  if(link && link.hash===(location.hash||'#home') && !event.ctrlKey && !event.metaKey && !event.shiftKey){
    event.preventDefault();
    window.scrollTo({top:0,behavior:'instant'});
    $('#main').focus({preventScroll:true});
    return;
  }
  const b=event.target.closest('[data-action]');if(!b)return;
  const menu=b.closest('.dropdown');
  if(menu){
    menu.open=false;
    menu.querySelector('summary').focus({preventScroll:true});
  }
  const name=b.dataset.action,id=b.dataset.id;
  const prior=typeof dabLocale==='undefined'?b.textContent:dabLocale.sourceLabel(b);
  try {
    if(name==='guide-center')guideCenter();
    else if(name.startsWith('studio-'))await studioAction(name.slice(7),id,b);
    else if(name.startsWith('bank-'))await bankAction(name,id,b);
    else if(name.startsWith('task-'))await taskAction(name,id,b);
    else if(name.startsWith('flow-'))await homeAction(name,id,b);
    else if(name==='guide-skip')closeModal();
    else if(name==='guide-topic'){b.disabled=true;await openGuideTopic(id);}
    else if(name==='guide-topic-help')startGuide(id);
    else if(name.startsWith('assistant-'))await assistantClick(name.slice(10),id,b);
    else if(name==='logout') {
      b.disabled=true;
      await api('/api/auth/logout',{});
      sessionEvents?.postMessage('logout');
      lockView();
    }
    else if(name==='change-password')changePassword();
    else if(name==='dismiss-run'){forgetSubmission(id);render();}
    else if(name==='lookup-run'){
      const receipt=await lookupSubmission(id);
      forgetSubmission(id);
      location.hash=receipt.experiment_ids.length===1?'experiments/'+receipt.experiment_ids[0]:'report/'+receipt.id;
    }
    else if(name==='new') {
      event.preventDefault();
      newExperiment(null,[],null,null,{quick:true});
    }
    else if(name==='close')closeModal();
    else if(name==='experiment-mode')switchExperimentMode(id);
    else if(name==='settings')settingsForm();
    else if(name==='run-dataset')newExperiment(null,[],id);
    else if(name==='compare-dataset')newExperiment(null,[],id,null,{quick:true,compare:true});
    else if(name==='quick-retail')newExperiment(null,[],'demo-retail',{quickRetail:true},{quick:true});
    else if(name==='more-records'){
      const firstNew=home.limit;
      home.limit+=15;render();
      $$('.home-table .group-line .row-title')[firstNew]?.focus();
    }
    else if(name==='expand-group') {
      const type=b.classList.contains('fold-title')?'fold-title':'fold-score';
      if(openGroups.has(id))openGroups.delete(id);else openGroups.add(id);
      render();
      $$('.'+type).find(el=>el.dataset.id===id)?.focus({preventScroll:true});
    }
    else if(name==='replay-single') {
      b.disabled=true;
      const priorRoute=route, snapshot=await api('/api/experiments/'+encodeURIComponent(id));
      if(priorRoute===route && !$('#dialog').open)newExperiment(snapshot);
    }
    else if (name==='manage-bank') {
      const source=$('#data-source').value;
      Object.assign(datasetView,initialDatasetView,{source:source==='plain'?'official':source==='replay'?'all':source,preferPlain:source==='plain',preset:b.dataset.preset||''});
      closeModal();
      if(route.page==='datasets')render();else location.hash='datasets';
    }
    else if (name==='setup') { closeModal();location.hash=id; }
    else if (name==='compare-runs') chooseRuns();
    else if (name==='history-open') chooseHistory();
    else if (name==='prompt-open') chooseHistory(true);
    else if (name==='prompt-questions') reviewPromptChanges(id);
    else if (name==='prompt-turn') reviewPromptChanges('',id);
    else if (name==='prompt-replay'){
      const form=b.closest('form'),model=$('#anchor-model').value;
      b.disabled=true;
      const snapshot=await api('/api/experiments/'+encodeURIComponent(id)+'/snapshot');
      if(!form.isConnected||!$('#dialog').open)return;
      newExperiment({...snapshot,models:snapshot.models.filter(m=>m.id===model)});
      $('#ocr-instructions')?.focus();
    }
    else if (name==='history-replay'){
      const form=b.closest('form');
      b.disabled=true;
      const snapshot=await api('/api/experiments/'+encodeURIComponent(id));
      if(!form.isConnected||!$('#dialog').open)return;
      const alternatives=state.models.filter(m=>m.has_key&&!snapshot.models.some(a=>a.model===m.model && a.version===m.version));
      const datasetId=$('#anchor-data').value;
      const datasets=snapshot.manifest.datasets.filter(d=>!datasetId||d.id===datasetId);
      newExperiment({...snapshot,manifest:{...snapshot.manifest,datasets},models:alternatives.slice(0,1)});
    }
    else if(name==='delete-run')confirmDelete(id.split(','));
    else if (name==='replay-batch') { b.disabled=true;await prepareBatchReplay(id||route.batchId,b.dataset.supplement==='true'); }
    else if(name==='review-first')openReview(0,id);
    else if(name==='q-jump')jumpToQuestions(id);
    else if(name==='q-linked')jumpToLinked(id);
    else if(name==='q-filter'){const v=reportView.review;v.filter=id;v.chosen.clear();render();}
    else if(name==='q-clear'){reportView.review.chosen.clear();render();}
    else if(name==='q-swap'){const v=reportView.review;v.reverse=!v.reverse;v.chosen.clear();render();}
    else if(name==='q-detail')showQuestion(Number(id));
    else if(name==='q-cutoff'){b.disabled=true;await replayCutoff(Number(id));}
    else if(name==='q-replay'){b.disabled=true;await replayQuestions();}
    else if(name==='replay-failures')replayDetail(id);
    else if (name==='report-tab') { reportView.tab=id; render(); }
    else if (name==='chart-dimension') { reportView.dimension=id; render(); }
    else if (name==='figure-zoom') {
      const sheet=$('.figure-sheet'), zoom=sheet.classList.toggle('zoomed');
      b.setAttribute('aria-pressed',String(zoom));
      b.title=zoom?'还原图表':'放大图表';
      b.setAttribute('aria-label',b.title);
      if(!zoom)sheet.scrollLeft=0;
    }
    else if (name==='figure-print') window.print();
    else if (name==='figure-svg'||name==='figure-png') {
      b.disabled=true;
      await downloadChart(name.slice(7));
    }
    else if (name==='export-report') exportReport();
    else if (name==='check-report') openReportCheck();
    else if (name==='share-report'){b.disabled=true;await shareReport();}
    else if (name==='cancel-batch') {
      b.disabled=true;await api('/api/batches/cancel',{id});toast('已请求停止该批次的全部实验');await refresh();
    }
    else if (name==='resume') {
      b.disabled=true;await api('/api/experiments/resume',{id});toast('已加入队列，继续运行剩余题目');await refresh();
    }
    else if(name==='filter'){ui.filter=id;home.limit=15;render();}
    else if(name==='clear-filters'){
      ui.filter='all';ui.search='';home.architecture='all';home.limit=15;render();
      $('#experiment-search')?.focus();
    }
    else if(name==='clear-model-search'){
      ui.modelSearch='';render();$('#model-search')?.focus();
    }
    else if(name==='result-filter'){ui.resultFilter=id;render();}
    else if(name==='detail-tab'){
      ui.detailTab=id;
      if(id==='logs')selectLog(ui.selectedLog);
      else render();
    }
    else if(name==='retry-log'){selectedTrace=null;selectLog(id);}
    else if(name==='sft-jobs')openSftJobs();
    else if(name==='private-rollout')openPrivateRollout();
    else if(name==='add-model')modelForm();else if(name==='edit-model')modelForm(id);
    else if(name==='build-scenario'){b.disabled=true;await openScenarios();}
    else if(name==='sample-draft'){
      b.disabled=true;
      const doc=await scenarioApi('example',{kind:'text'});
      if(b.isConnected)scenarioEditor(doc);
    }
    else if(name==='resume-draft'||name==='discuss-draft'){
      b.disabled=true;
      const doc=await scenarioApi($('#ds-draft').value);
      if(!b.isConnected)return;
      if(name==='resume-draft')scenarioEditor(doc);
      else assistantSelect(doc,true);
    }
    else if(name==='import-table'){b.disabled=true;await openScenarios('table');}
    else if(name==='import-scenario')restoreScenario();
    else if(name==='import-invoices')importInvoices();
    else if(name==='visual-qa')visualQuestion();
    else if(name==='import-json')importJson();else if(name==='import-dab')importDab();
    else if(name==='install-official'){
      b.disabled=true;b.textContent='提交中…';
      await api('/api/datasets/official',{dataset:id,hints:b.dataset.hints!=='false',download_only:b.dataset.mode==='download'});toast(`${id} 已提交准备`);await refresh();
    }
    else if(name==='preview-dataset')previewDataset(id);
    else if(name==='dataset-detail'){b.disabled=true;await datasetDetail(id);}
    else if(name==='answers'){b.disabled=true;await answersForm(id);}
    else if(name==='clone')newExperiment(detail);
    else if(name==='refresh')refresh();
    else if(name==='benchmark-model') benchmarkForm(id);
    else if(name==='benchmark-stage') showBenchmarkStage(Number(id));
    else if(name==='test-model'){
      const model=state.models.find(m=>m.id===id);
      const request={id,snapshot:model.snapshot_id};
      if(model.private_endpoint){
        const target=[model.model,model.version,model.base_url].join(' · ');
        if(!uiConfirm(target+'\n'+projectText('发送一次探测，最多输出 256 Token，可能产生费用。继续吗？','Send one probe with up to 256 output tokens? Charges may apply.')))return;
        Object.assign(request,{confirm:true,probe_id:crypto.randomUUID().replaceAll('-','')});
      }
      ui.connections[id]={pending:true};render();
      try{const r=await api('/api/models/test',request);ui.connections[id]={ok:r.ok,cost:r.cost,usage_known:r.usage_known,seconds:r.seconds,at:new Date().toISOString()};}
      catch(e){ui.connections[id]={error:e.message};}
      render();
    } else if(name==='check-db'){
      b.disabled=true;b.textContent='检查中…';
      // Both official prompt variants share the same databases.
      const key=state.official_dab?.datasets?.find(d=>d.dataset_id+'-nohint'===id)?.dataset_id||id;
      try {
        const r=await api('/api/datasets/check',{id});
        if(dbErrors.delete(key))render();
        modal('数据库连接正常',`<pre class="sample-code">${esc(json(r))}</pre>`);
      } catch(e) {
        dbErrors.set(key,e.message);
        render();
        throw e;
      }
    } else if(name==='cancel'){
      b.disabled=true;await api('/api/experiments/cancel',{id});toast('已请求取消，当前调用结束后停止');await refresh();
    } else if(name==='ocr-review')reviewOcr(id);
    else if(name==='ocr-csv'){
      const rows=route.page==='report'?reportView.ocrTrials:detail.results;
      downloadLocalFile('OCR-字段核对.csv',new Blob([ocrCsv(rows)],{type:'text/csv;charset=utf-8'}));
    }
    else if(name==='ocr-filter'){ocrState.filter=id;ocrState.field='';render();}
    else if(name==='ocr-trace'||name==='trace')await showTrace(id);
    else if(name==='dialogues')await dialogueWorkspace();
    else if(name==='prompt-versions')await promptWorkspace();
    else if(name==='prompt-comparison')await promptComparison(detail);
    else if(name==='blind'&&traceData?.id===id)await createBlindRound(detail,traceData);
    else if(name==='judge'&&traceData?.id===id)openJudge(detail,traceData);
    else if(name==='manifest')modal('协议快照',`<pre class="sample-code">${esc(json(detail.manifest))}</pre>`);
    else if(name==='copy-trace'){await navigator.clipboard.writeText(json(traceData));toast('已复制运行记录');}
  } catch(e){toast(e.message);}
  finally{if(b.isConnected&&name!=='assistant-send'){b.disabled=false;if(name==='check-db')b.textContent='检查连接';if(name==='install-official')b.textContent=prior;}}
});
document.addEventListener('input',event=>{
  if(event.isComposing)return;
  if(event.target.id==='studio-search'){platformFilters.text=event.target.value;render();}
  if(event.target.closest('.latency-controls'))updateLatency();
  if(event.target.id==='model-search'){ui.modelSearch=event.target.value;render();}
  if(event.target.id==='experiment-search'){ui.search=event.target.value;home.limit=15;render();}
  if(event.target.id==='ocr-search'){ocrState.query=event.target.value;render();}
  if(event.target.id==='result-search'){ui.resultSearch=event.target.value;render();}
  if(event.target.id==='question-search'){
    const q=event.target.value.trim().toLowerCase(),rows=$$('#dialog .question-item');
    rows.forEach(row=>row.hidden=!row.dataset.question.includes(q));$('#question-empty').hidden=rows.some(row=>!row.hidden);
  }
});
document.addEventListener('compositionend',event=>event.target.dispatchEvent(new Event('input',{bubbles:true})));
document.addEventListener('change',event=>{
  if(event.target.matches('select[data-catalog]')){
    platformFilters[event.target.dataset.catalog]=event.target.value;
    render();
  }
  if(event.target.id==='ocr-field'){ocrState.field=event.target.value;ocrState.filter=ocrState.field?'failed':'all';render();}if(event.target.id==='arch-filter'){home.architecture=event.target.value;home.limit=15;render();}if(event.target.id==='log-selection')selectLog(event.target.value);});
document.addEventListener('click',event=>{$$('.dropdown[open]').forEach(d=>{if(!d.contains(event.target))d.open=false;});});
document.addEventListener('keydown',event=>{
  if(event.isComposing || event.defaultPrevented)return;
  if(event.key==='Escape'){
    const menu=$('.dropdown[open]');
    if(menu){
      event.preventDefault();
      menu.open=false;
      menu.querySelector('summary').focus({preventScroll:true});
    }
  }
  if((event.ctrlKey||event.metaKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase()==='k'){
    const scope=$('#dialog').open?$('#dialog'):$('#main').inert?$('#rail'):$('#main');
    const input=scope.querySelector('#ds-search')||scope.querySelector('input[type=search]:enabled');
    if(!input?.getClientRects().length)return;
    event.preventDefault();
    input.focus();input.select();
  }
});
$('#close-dialog').addEventListener('click',closeModal);
$('#dialog').addEventListener('cancel',event=>{
  if(!mayCloseDialog()||returnFromModel())event.preventDefault();
});
$('#dialog').addEventListener('close',()=>{
  if($('#dialog').open)return;
  const homeView=route.page==='experiments'&&!route.id;
  if($('#sc-editor')&&(route.page==='datasets'||homeView))refresh();
  else if(homeView&&!demoPage)render();
  $('#dialog-body').replaceChildren();
  if(route.page==='assistant')updateAssistant();
  traceData=null;
  if(!activeGuide&&dialogTrigger?.isConnected)dialogTrigger.focus({preventScroll:true});
  dialogTrigger=null;
});
if('scrollRestoration' in history)history.scrollRestoration='manual';
const smallScreen=matchMedia('(max-width:1099px)');
let locking=false;
const demoPage=location.pathname==='/demo'||!!document.getElementById('demo-data');
const sessionEvents=!demoPage&&typeof BroadcastChannel==='function'?new BroadcastChannel('dab-session'):null;
function lockView(){
  if(locking)return;
  locking=true;
  $('#etl')?.dispose?.();
  clearTabWork();
  disposeAssistant();
  document.body.hidden=true;
  location.reload();
}

function startInterface(){
  bindGuideControls();
  bindReportControls();
  bindQuestionReview();
  if(demoPage)startDemo();
  else startWorkspace();
}
if(typeof bindReportControls==='function')startInterface();
else{
  // A lost static script must not leave navigation and sign-in stuck on the loader.
  // Recover once by reading the module. Never repeat an API request here.
  const retry=document.createElement('script');
  retry.src='/reports.js';
  retry.onload=startInterface;
  retry.onerror=()=>{
    $('#main').innerHTML=empty('未能加载工作台','请检查本机服务和网络，再重新加载页面。','<button type="button" id="reload-page" class="btn">重新加载</button>');
    $('#reload-page').onclick=()=>location.reload();
  };
  document.head.append(retry);
}

function startWorkspace(){
  watchReading();
  matchMedia('(max-width:820px)').addEventListener('change',e=>{
    if(e.matches&&$('#dialog').open&&$('#sc-editor .sc-card')&&!$('#sc-editor').contains(document.activeElement))$('#sc-jump-review').click();
  });
  window.addEventListener('hashchange',routeChanged);
  window.addEventListener('beforeunload',e=>{
    if(!locking&&($('#sc-editor[data-dirty=true],#etl[data-dirty=true]')||[...scenarioJobs.values()].some(j=>!j.result&&!j.error))){
      e.preventDefault();e.returnValue=true;
    }
  });
  async function checkSession(){
    try{
      const status=await api('/api/auth/status');
      if(!status.username)lockView();
    }catch{ /* Temporary connection failures do not imply logout. */ }
  }
  document.addEventListener('visibilitychange',()=>{
    if(!document.hidden){if($('#dialog').open)checkSession();else refresh();}
  });
  if(sessionEvents)sessionEvents.onmessage=e=>{if(e.data==='logout')lockView();};
  let lastTouch=0;
  function touchSession(event){
    if(!event.isTrusted||document.hidden||Date.now()-lastTouch<30000)return;
    lastTouch=Date.now();
    api('/api/auth/touch',{}).catch(()=>{});
  }
  for(const event of ['pointerdown','keydown','wheel','touchstart']){
    document.addEventListener(event,touchSession,{passive:true});
  }
  window.addEventListener('pageshow',e=>{if(e.persisted)lockView();});
  window.addEventListener('pagehide',e=>{if(e.persisted)document.body.hidden=true;});
  bindDatasetControls();
  window.addEventListener('storage',e=>{if(e.key===BRAND_KEY || e.key===null)applyIdentity(savedIdentity());});
  route=readRoute();applyIdentity(savedIdentity());refresh();
  let refreshTick=0;
  setInterval(()=>{
    if(document.hidden)return;
    const paused=$('#dialog').open&&!$('#background-tasks') || document.activeElement?.matches('input:not([type=checkbox]),textarea,select') || $$('.dropdown[open]').length;
    if(route.page==='assistant'&&!$('#dialog').open&&!assistantStream&&(assistantState.data?.busy||(paused&&refreshTick%5===4)))pollAssistant();
    const runningSweep=!paused&&route.id&&detail?.grading_kind==='benchmark'&&liveStatus(detail.status);
    const activeJob=route.page==='jobs'&&state.training?.jobs.some(j=>liveStatus(j.status));
    if(++refreshTick%(activeJob?2:5)&&!runningSweep)return;
    if(paused)checkSession();
    else refresh();
  },1000);

  function restoreRail(){
    let expanded=false;
    try{expanded=localStorage.getItem('dab.rail')==='open';}catch{}
    setRail(!smallScreen.matches && expanded);
  }
  bindNavGroups();
  restoreRail();
  smallScreen.addEventListener('change',restoreRail);
  $('#rail-open').onclick=()=>{
    setRail(true);
    ($('#rail nav a.active')||$('#rail nav a')||$('#rail-toggle')).focus();
  };
  $('#rail-toggle').onclick=()=>{
    const open=document.body.classList.contains('rail-closed');
    setRail(open);
    if(smallScreen.matches){
      $('#rail-open').focus({preventScroll:true});
    }else{
      try{localStorage.setItem('dab.rail',open?'open':'closed');}catch{}
    }
  };
  function dismissRail(){
    if(smallScreen.matches && !document.body.classList.contains('rail-closed')){
      setRail(false);
      $('#rail-open').focus({preventScroll:true});
    }
  }
  $('#rail-shade').onclick=dismissRail;
  $('#rail').addEventListener('click',event=>{
    if(event.target.closest('a,button[data-action]'))dismissRail();
  });
  document.addEventListener('keydown',event=>{
    if(event.key!=='Escape'||event.defaultPrevented||event.isComposing||$('#dialog').open)return;
    if(event.target.matches('input[type=search]')&&event.target.value)return;
    dismissRail();
  });
  window.addEventListener('hashchange',dismissRail);
  $('#rail-query').oninput=renderRail;
}
