'use strict';

// A batch is a stable permalink. An ad hoc comparison carries its exact selection in the URL.
const reportView = {tab:'overview', chartIndex:0, dimension:'', result:null, signature:'', error:''};
const reportTabs = {overview:'总览', questions:'逐题对比', datasets:'数据集', tags:'能力标签', costs:'耗时与成本', failures:'失败分析'};
const decisions = {insufficient:'样本不足', inconclusive:'差异不确定', retain:'保留基线', tradeoff:'需权衡', candidate:'候选占优'};

function modelLabel(m) {
  return [m.name || m.model_name || m.model, m.version].filter(Boolean).join(' · ');
}
function reportHref(e) {
  if(e.grading_kind==='benchmark')return '#experiments/'+encodeURIComponent(e.id);
  return e.batch_id ? '#report/'+encodeURIComponent(e.batch_id) : '#report/compare/'+encodeURIComponent(e.id);
}
function selectedRuns(source, request) {
  if (request.batchId) return source.experiments.filter(e=>e.batch_id===request.batchId);
  const byId = new Map(source.experiments.map(e=>[e.id,e]));
  return request.ids.map(id=>byId.get(id)).filter(Boolean);
}
function resetReport() {
  Object.assign(reportView,{review:null,ocrTrials:[],tab:'overview', chartIndex:0, dimension:'', result:null, signature:'', error:''});
}

function visibleTabs(){
  if(isOcrReport(reportView.result))return {overview:'OCR 结果',questions:'逐题对比',...(route.history?{history:route.history.prompt_model_id?'提示词对比':'历史对比'}:{}),tags:'票种与格式',costs:'耗时与成本'};
  return route.history?{overview:'总览',history:'历史对比',...reportTabs}:reportTabs;
}
async function loadReport(next, request) {
  const runs = selectedRuns(next, request);
  if (!runs.length || (!request.batchId && runs.length!==request.ids.length)) {
    if (route.reportKey===request.reportKey) {
      resetReport();
      reportView.error='找不到所选实验，请重新选择。';
    }
    return;
  }
  // Completed runs are immutable. Avoid recalculating bootstrap intervals on every poll.
  const signature=JSON.stringify([request.reportKey,runs.map(e=>[e.id,e.status,e.stats.completed,e.stats.scored])]);
  if (signature===reportView.signature) return;
  try {
    const payload={experiment_ids:runs.map(e=>e.id),baseline_id:request.baseline||runs[0].models[0]?.id};
    const result=await api('/api/reports',payload);
    const ocrTrials=isOcrReport(result)?await ocrTrialsFor(runs):[];
    let historyError='';
    if(request.history){
      // The base report stays available if a comparison link is stale.
      try{
        const {candidates,...comparison}=await api('/api/reports/history',{...payload,...request.history});
        result.history={...comparison,...request.history};
      }catch(e){historyError=e.message;}
    }
    if (route.reportKey===request.reportKey) {
      if(!reportView.signature && request.history)reportView.tab='history';
      Object.assign(reportView,{result,ocrTrials,signature,historyError,error:''});
    }
  } catch (error) {
    if (route.reportKey===request.reportKey) Object.assign(reportView,{result:null,signature:'',error:error.message});
  }
}
async function prepareBatchReplay(batchId=route.batchId,supplement=false) {
  if (!batchId) return;
  const current=route,request={...route,batchId};
  const runs=selectedRuns(state,request);
  if (!runs.length) throw Error('未找到批次记录，请刷新后重试。');
  // Batch members share a question snapshot and budget. Fetch the manifest once.
  const snapshot=await api('/api/experiments/'+encodeURIComponent(runs[0].id));
  if (current!==route || $('#dialog').open) return;
  if (snapshot.batch_id!==request.batchId) throw Error('实验与原批次不匹配，请刷新后重试。');
  newExperiment(snapshot,runs);
  if(supplement){
    const repeats=$('#modal-form [name=repeats]');
    if(!repeats)return;
    repeats.focus();
    repeats.scrollIntoView({block:'center'});
    repeats.select();
  }
}
async function shareReport(){
  const request=route;
  const experiment_ids=selectedRuns(state,request).map(e=>e.id);
  const {html}=await api('/api/reports/share',{experiment_ids,baseline_id:reportView.result.baseline_id});
  if(route!==request)return;
  const link=document.createElement('a');
  link.download='dab-summary.html';
  const body=typeof dabLocale==='undefined'?html:dabLocale.summary(html);
  link.href=URL.createObjectURL(new Blob([body],{type:'text/html;charset=utf-8'}));
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),1000);
  toast('已导出当前实验汇总，未包含逐题内容或引入的历史成绩');
}
function exportReport() {
  if (!reportView.result) return;
  const link=document.createElement('a');
  link.download='dab-report-'+(route.batchId||route.ids[0])+'.json';
  link.href=URL.createObjectURL(new Blob([json(reportView.result)],{type:'application/json'}));
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),1000);
}
function chooseRuns() {
  const initial=route.reportKey ? selectedRuns(state,route) : [];
  const selected=new Set(initial.map(e=>e.id));
  modal('对比历史实验',`<form id="modal-form">
    <input id="history-search" type="search" placeholder="搜索实验、架构或模型" aria-label="搜索历史实验">
    <div class="checks history-list">${state.experiments.filter(e=>e.grading_kind!=='benchmark').map(e=>`<label class="check" data-history="${esc([e.name,arch[e.config.architecture],...e.models.map(modelLabel)].join(' ').toLowerCase())}">
      <input type="checkbox" name="experiment_ids" value="${esc(e.id)}" ${selected.has(e.id)?'checked':''}>
      <span class="check-label"><span translate="no">${esc(e.name)}</span><span class="subline">${arch[e.config.architecture]}${thinkingSuffix(e.config)} · ${esc(e.models.map(modelLabel).join(' / '))} · ${date(e.created_at)}</span></span>${badge(e.status)}</label>`).join('')}
      <span class="list-placeholder" id="history-empty" hidden>没有匹配的实验</span>
    </div>
    <label class="field baseline-field">基线模型<select name="baseline" id="history-baseline"></select></label>
    <p class="helper">按架构、题目和评测协议分组。只有同组且包含基线的模型才能计算配对差值。</p>
    ${formActions('生成报告','<div class="run-estimate" id="history-count"></div>')}</form>`);
  const form=$('#modal-form'), baseline=$('#history-baseline');
  function updateModels() {
    const ids=new Set(new FormData(form).getAll('experiment_ids'));
    const models=new Map(state.experiments.filter(e=>ids.has(e.id)).flatMap(e=>e.models.map(m=>[m.id,m])));
    const prior=baseline.value || reportView.result?.baseline_id || initial[0]?.models[0]?.id;
    baseline.innerHTML=Array.from(models,([id,m])=>`<option value="${esc(id)}" ${id===prior?'selected':''}>${esc(modelLabel(m))} · ${esc(m.model)}</option>`).join('') || '<option>请先勾选实验</option>';
    baseline.disabled=!models.size;
    $('#history-count').textContent=`已选 ${ids.size} 个实验`;
    form.querySelector('[type=submit]').disabled=!ids.size;
  }
  form.addEventListener('change',event=>{if (event.target.name==='experiment_ids') updateModels();});
  $('#history-search').addEventListener('input',event=>{
    const q=event.target.value.trim().toLowerCase(), rows=$$('#modal-form [data-history]');
    rows.forEach(row=>row.hidden=!row.dataset.history.includes(q));
    $('#history-empty').hidden=rows.some(row=>!row.hidden);
  });
  updateModels();
  bindForm(async f=>{
    location.hash='report/compare/'+f.getAll('experiment_ids').map(encodeURIComponent).join(',')+'/'+encodeURIComponent(f.get('baseline'));
  });
}
function bindReportControls() {
  document.addEventListener('change',event=>{
    if(event.target.id!=='chart-panel')return;
    reportView.chartIndex=Number(event.target.value);
    reportView.dimension='';
    render();
  });
  document.addEventListener('keydown',event=>{
    if(event.target.dataset?.action!=='report-tab' || event.altKey || event.ctrlKey || event.metaKey) return;
    const tabs=Object.keys(visibleTabs()), i=tabs.indexOf(event.target.dataset.id);
    const moves={ArrowLeft:(i+tabs.length-1)%tabs.length,ArrowRight:(i+1)%tabs.length,Home:0,End:tabs.length-1};
    if (!Object.hasOwn(moves,event.key)) return;
    event.preventDefault();
    reportView.tab=tabs[moves[event.key]];
    render();
    document.getElementById('report-tab-'+reportView.tab)?.focus();
  });
}

async function startDemo(){
  route={page:'report',batchId:'demo',reportKey:'demo',demo:true};
  try{
    const data=document.getElementById('demo-data');
    const {runs,report,trials}=data?JSON.parse(data.textContent):await (async()=>{
      const response=await fetch('/demo/report.json',{credentials:'omit'});
      if(!response.ok)throw Error('无法读取示例');
      return response.json();
    })();
    state.experiments=runs;
    Object.assign(reportView,{result:report,demoTrials:trials});
    render();
    if(location.hash==='#guide')startGuide('report');
  }catch{
    $('#main').innerHTML=empty('示例报告暂不可用','请检查本机服务。','<a class="btn" href="/demo">重新加载</a>');
  }
}

function reportsPage() {
  const runs=selectedRuns(state,route), report=reportView.result;
  const active=runs.filter(e=>liveStatus(e.status));
  const canReplay=route.batchId && runs.length>0;
  const otherRuns=route.history||state.experiments.some(e=>!runs.some(r=>r.id===e.id)&&e.grading_kind!=='benchmark'&&e.stats?.scored>0);
  const historyButton=report?.groups.length&&otherRuns?action(route.history&&!route.history.prompt_model_id?'编辑历史对比':'引入历史成绩','history-open','',route.history?'btn primary':'btn'):'';
  const supplement=canReplay&&!isOcrReport(report)&&report?.groups.some(g=>g.question_count<10||g.repeats<5);
  const replay=supplement?'<button type="button" class="btn" data-action="replay-batch" data-supplement="true" title="复跑批次，可增加题目或重复次数，另存新批次">补充评测</button>':action('复跑批次','replay-batch');
  const exports=`<button type="button" data-action="share-report" title="仅导出当前实验，使用模型代号，不含逐题记录与提示词">分享摘要 HTML</button>
    <button type="button" data-action="export-report" title="含题号、分数、分组及自定义提示词等信息">导出分析 JSON</button>`;
  const compact=report&&!route.history&&!isOcrReport(report);
  const rerun=canReplay&&!active.length?replay:'';
  const extra=compact?rerun+historyButton:'';
  const menu=report?`<details class="dropdown report-menu"><summary class="btn">${extra?'更多':'导出报告'}</summary>
    <div class="dropdown-menu">${extra}${exports}</div></details>`:'';
  const assistant=report&&!route.history&&runs.length>0&&runs.length<=6?action(icon('assistant')+'助手解读','assistant-from-report'):'';
  const edit=route.batchId?'':action('选择实验','compare-runs');
  const cancelRun=route.batchId&&active.some(e=>!e.cancel_requested)?action('取消批次','cancel-batch',route.batchId,'btn danger'):'';
  const prompt=isOcrReport(report)&&runs.some(e=>e.status==='completed'&&!e.diagnostic)?action(route.history?.prompt_model_id?'修改提示词对比':'对比提示词','prompt-open'):'';
  const primary=reportView.tab==='questions'?'':reportPrimary(report,active);
  const controls=route.demo?action('导出 JSON','export-report')+action('查看退步的 3 题','q-jump',report?.groups[0].group_id+':B:loss','btn primary'):
    cancelRun+edit+assistant+(compact?primary+menu:menu+rerun+prompt+historyButton+primary);
  const title=route.batchId?runs[0]?.batch_name:runs.length===1?runs[0].name:'历史实验对比';
  const back=route.demo?(document.getElementById('demo-data')?'<a class="report-back" href="http://127.0.0.1:8770/" target="_blank" rel="noopener">打开本机工作台 ↗</a>':'<a class="report-back" href="/">← 返回 DAB Lab</a>'):'<a class="report-back" href="#experiments"><svg viewBox="0 0 20 20" aria-hidden="true"><path d="m11 5-5 5 5 5"/></svg>实验记录</a>';
  if (reportView.error) return back+empty('报告暂不可用',reportView.error,action('重试','refresh'));
  if (!report) return '<div class="loading">正在生成报告…</div>';
  const common=(report.groups[0]?.warnings||[]).filter(w=>report.groups.every(g=>g.warnings?.includes(w)));
  const warnings=[...new Set([...(report.warnings||[]),...common])];
  const total=runs.reduce((n,e)=>n+e.total,0), completed=runs.reduce((n,e)=>n+e.stats.completed,0);
  const models=report.groups.flatMap(g=>g.models);
  const strictDisagreements=models.reduce((n,m)=>n+(m.strict_disagreements||0),0);
  const notes={
    overview:'Pass@1 按数据集等权平均。差值和配对区间以百分点计。'+(report.groups.some(g=>g.grading_kind==='official-dab' && g.models.some(m=>m.strict_scored))?' 严格复核只接受单值，附加说明、单位或输出对象可能导致分歧。':''),
    datasets:'按数据集展示 Pass@1。下方为通过次数 / 已评分次数。',
    tags:'能力标签可以重叠，不能相加求题数。每个标签分别计算 Pass@1。下方为通过次数 / 已评分次数。',
    costs:'按试验统计。费用以美元计，缺少价格或完整用量时显示 “—”。',
    failures:'判分异常单独统计，不计为模型答错。'
  };
  const ocr=isOcrReport(report);
  const historical=reportView.tab==='history';
  const overview=reportView.tab==='overview';
  const families=overview?architectureFamilies(report):[];
  const modePairs=overview?thinkingComparisons(report):[];
  const allCompared=(families.length===1 && models.length===families[0].variants.length) || (modePairs.length>0 && modePairs.length*2===models.length);
  const reviewing=reportView.tab==='questions';
  const focused=compact&&overview&&report.groups.length===1&&report.groups[0].pairs?.length===1&&report.groups[0].complete;
  const foldSummary=focused&&report.status==='inconclusive';
  const detailTables=historical||reviewing?'':report.groups.map(g=>reportGroup(g,runs,common)).join('');
  const metrics=modePairs.map(thinkingTable).join('')+families.map(architectureTable).join('');
  const details=allCompared?`<details class="report-fold report-drill" data-preserve="report-drill-${esc(route.reportKey)}" ${strictDisagreements?'open':''}>
    <summary>${modePairs.length?'各模式评分明细':'各架构评分明细'} <small>${strictDisagreements?`${fmt(strictDisagreements)} 次复核分歧`:'置信区间、评分与协议'}</small></summary>
    ${detailTables}</details>`:detailTables;
  const methodLabels={pass1:'Pass@1',strict_pass1:'严格复核',pass_at_k:'Pass@k',stability:'重复一致率',ci95:'95% 区间',decision:'选型建议',architecture_pairs:'架构差异',thinking_pairs:'思考模式'};
  const scopes=[...new Set(report.groups.filter(g=>g.question_scope).map(g=>{
    const q=g.question_scope;
    return q.label+' · '+q.questions+' 题 · '+q.hints+' · 每题 '+g.repeats+' 次 · '+(g.complete?'完整判分':'部分结果');
  }))];
  const progress=`<div class="report-count">${runs.length===1?badge(runs[0].status):'<span>试验进度</span>'} <b>${fmt(completed)} / ${fmt(total)}</b>
    ${active.length?`<progress max="${total}" value="${completed}" aria-label="试验进度"></progress>`:''}</div>`;
  return `<div class="selection-report">
    <div class="report-path">${back}${route.demo?'<button type="button" class="language-switch" translate="no" lang="en" aria-label="Switch to English">English</button>':''}${progress}</div>
    ${heading(title||'实验报告',controls)}
    ${route.demo?'<div class="report-scope">合成示例 · 无需密钥，不调用模型，也不保存到实验记录。<small>模型 A 答对全部 3 道订单题，模型 B 答对全部 9 道库存题。两个数据集各占一半，因此两者 Pass@1 都是 50%。打开逐题对比可核对 SQL 和回答。</small><button type="button" data-action="guide-topic-help" data-id="report" class="text-btn guide-demo-start">分步看报告</button></div>':''}
    ${runs.some(r=>r.diagnostic)?'<div class="note">诊断复跑 · 仅展示所选题目，原批次成绩不变。</div>':''}
    ${!historical&&scopes.length?`<div class="report-scope">${scopes.map(esc).join('<br>')}<small>上游榜单覆盖 54 题。题集相同的实验仍需核对工具和协议。</small></div>`:''}
    ${!route.demo&&overview&&!ocr?reportBrief(report):''}
    ${ocr&&!historical&&!reviewing?ocrSummary(models,reportView.ocrTrials):''}
    ${historical||ocr?'':`<div class="report-caption">
      ${foldSummary?'':`<p>${esc(report.summary)}</p>`}
      ${overview&&!route.demo?supplementButton(report):''}
      ${warnings.length||foldSummary?`<details data-preserve="report-notes-${esc(route.reportKey)}"><summary>样本与限制${warnings.length?'（'+warnings.length+'）':''}</summary>${foldSummary?`<p>${esc(report.summary)}</p>`:''}${reportWarnings(warnings)}</details>`:''}
    </div>
    `}<div class="tabs" role="tablist" aria-label="报告指标">${Object.entries(visibleTabs()).map(([id,label])=>`<button role="tab" class="tab ${id===reportView.tab?'active':''}" id="report-tab-${id}" data-action="report-tab" data-id="${id}" aria-selected="${id===reportView.tab}" aria-controls="report-content" tabindex="${id===reportView.tab?0:-1}">${label}</button>`).join('')}</div>
    <div id="report-content" role="tabpanel" aria-labelledby="report-tab-${reportView.tab}" tabindex="0">
      ${reviewing?questionsPanel():historical?historyPanel():ocr&&overview?`
        ${report.groups.map((g,i)=>showOcrPrompt(g.ocr_prompt,report.groups.length>1?'OCR 提示词 · '+g.experiment_ids.map(id=>runs.find(e=>e.id===id)?.name||id).join(' / '):'本次 OCR 提示词',g.group_id||i)).join('')}
        ${ocrChart(report)}
        ${ocrReview(reportView.ocrTrials||[])}
        <details class="report-method" data-preserve="ocr-notes"><summary>计分口径与实验详情</summary>
        <p>字段准确率按正确字段数除以已评分字段数计算。整票全对率要求所有评分字段均正确。每次重复独立计数，无效 JSON 计错，未评分不计入分母。</p>
        ${reportWarnings(warnings)}${metrics}${details}</details>
        `:`${reportView.tab==='tags'&&!ocr?'<p class="helper">同一道题可有多个能力标签，各列题数不能直接相加。官方 DAB 的能力标签按题干关键词标注。</p>':''}${overview?retestSummary(report,runs)+benchmarkChart(report,families):''}${metrics}${details}
      <details class="report-method" data-preserve="report-method"><summary>指标说明与计算方法</summary>
        <p>${notes[reportView.tab]} ${route.demo?'':'<a href="#protocol">评测说明</a>'}</p>
        ${Object.entries(report.method||{}).map(([name,text])=>`<p>${methodLabels[name]||esc(name)} · ${esc(text)}</p>`).join('')}
      </details>
    `}</div></div>`;
}
