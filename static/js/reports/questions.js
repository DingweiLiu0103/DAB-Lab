// IDs and grading outcomes come from the report. Fetch only the visible pair of traces.
const questionKey=q=>JSON.stringify([q.dataset_id,q.task_id]);
const questionFilters={all:'全部',loss:'退步',win:'提升',tie:'持平',wrong:'错题',cutoff:'输出截断',format:'格式不符',numeric:'数值错误',errors:'异常',missing:'未完整判分'};
function questionPanels(report){
  const options=[], lookup=new Map();
  for(const g of report.groups){
    if(!g.models[0]?.questions?.length)continue;
    const label=arch[g.architecture]+thinkingSuffix(g);
    for(const m of g.models)lookup.set(JSON.stringify([m.experiment_id,m.model_id]),{g,m});
    const base=g.models[0];
    if(g.models.length===1)options.push({g,a:base,label:label+' · '+modelLabel(base)});
    else for(const b of g.models.slice(1))options.push({g,a:base,b,label:label+' · '+modelLabel(base)+' / '+modelLabel(b)});
  }
  for(const p of [...(report.architecture_pairs||[]),...(report.thinking_pairs||[])]){
    const left=lookup.get(JSON.stringify([p.baseline_experiment_id,p.model_id]));
    const right=lookup.get(JSON.stringify([p.candidate_experiment_id,p.model_id]));
    if(!left||!right)continue;
    const names=[left,right].map(({g})=>arch[g.architecture]+thinkingSuffix(g));
    options.push({g:left.g,a:left.m,b:right.m,names,label:modelLabel(left.m)+' · '+names.join(' / '),
      note:p.tools_changed?'可用工具也发生变化，差异不能单独归因于架构。':''});
  }
  const hist=report.history?.group;
  if(hist?.models[0]?.questions?.length){
    const a=hist.models[0];
    if(report.history.prompt_model_id){
      const names=['A · 历史提示词','B · 当前提示词'];
      options.push({g:hist,a,b:hist.models[1],names,prompts:true,history:true,
        label:'提示词 · '+modelLabel(a)+' · A / B',note:'A 为历史，B 为当前。整票通过要求所有字段正确。'});
    }else for(const b of hist.models.slice(1).filter(m=>m.history)){
      const names=[a,b].map(m=>modelLabel(m)+' · '+m.experiment_name);
      options.push({g:hist,a,b,names,history:true,label:'历史 · '+names.join(' / '),
        note:report.history.matched?'历史对比仅描述共同题结果。':'历史评测条件不同，仅描述共同题结果，不做选型判断。'});
    }
  }
  return options;
}
function fieldMistakes(row,field){
  return Object.hasOwn(row.wrong_fields,field)?row.wrong_fields[field]:[];
}
function reviewRows(panel,reversed){
  const names=new Map(panel.g.scope.map(d=>[d.id,shortDataset(d.name)]));
  const prompts=new Map(route.sftRun?[]:(state.datasets||[]).filter(d=>['scenario-text','scenario-table'].includes(d.source))
    .flatMap(d=>(d.questions||[]).map(q=>[questionKey({dataset_id:d.id,task_id:q.id}),q])));
  const files=new Map((reportView.ocrTrials||[]).filter(r=>r.grading?.filename).map(r=>[questionKey(r),r.grading.filename]));
  const [base,candidate]=reversed&&panel.b?[panel.b,panel.a]:[panel.a,panel.b];
  const index=new Map((candidate?.questions||[]).map(q=>[questionKey(q),q]));
  return base.questions.map((a,i)=>{
    const b=index.get(questionKey(a)),last=b||a;
    const sides=b?[a,b]:[a];
    const missing=sides.some(q=>q.scores.some(s=>s==null));
    const errors=sides.some(q=>Object.values(q.errors).some(v=>!['已取消','未评分'].includes(v)));
    const wrong=last.scores.some((score,i)=>score===0&&!last.errors[i]);
    // Match the backend's paired denominator. History can have unequal repeat counts.
    const paired=b?a.scores.flatMap((x,j)=>x!=null&&b.scores[j]!=null?[b.scores[j]-x]:[]):[];
    const avg=xs=>xs.reduce((total,x)=>total+x,0)/xs.length;
    const delta=panel.history&&b&&!missing?avg(b.scores)-avg(a.scores):paired.length?avg(paired):null;
    const change=delta===null?'':delta<0?'loss':delta>0?'win':'tie';
    const issues=[...new Set(sides.flatMap(q=>[...Object.values(q.errors),...Object.values(q.misses||{})]))];
    const fields=Object.keys(last.wrong_fields);
    const fixes=panel.prompts?Object.keys(a.wrong_fields).filter(k=>a.wrong_fields[k].some(i=>!fieldMistakes(b,k).includes(i))):[];
    const added=panel.prompts?fields.filter(k=>b.wrong_fields[k].some(i=>!fieldMistakes(a,k).includes(i))):[];
    const broken=panel.prompts&&a.scores.some((v,j)=>v===1&&b.scores[j]===0);
    const fixed=panel.prompts&&a.scores.some((v,j)=>v===0&&b.scores[j]===1);
    return {i,a,b,key:questionKey(a),prompt:prompts.get(questionKey(a)),file:files.get(questionKey(a)),label:names.get(a.dataset_id)||a.dataset_id,fields,fixes,added,broken,fixed,issues,
      cutoff:issues.includes('输出截断'),format:issues.includes('格式不符'),numeric:issues.includes('数值错误'),
      delta,paired:paired.length,change,missing,errors,wrong};
  });
}
function reviewSelect(index=0,filter='all'){
  reportView.review={index,filter,reverse:false,chosen:new Set(),query:''};
}
function reviewState(){
  const options=questionPanels(reportView.result);
  if(!options[reportView.review?.index])reviewSelect();
  const view=reportView.review,panel=options[view.index];
  if(!panel)return null;
  const models=[panel.a,panel.b].filter(Boolean);
  const names=panel.names?.slice()||models.map(modelLabel);
  if(view.reverse){models.reverse();names.reverse();}
  const rows=reviewRows(panel,view.reverse);
  const matches=(row,f)=>{
    if(view.field){
      const a=fieldMistakes(row.a,view.field),b=fieldMistakes(row.b,view.field);
      if(a.length===b.length && a.every(i=>b.includes(i)))return false;
    }
    return f==='all'||row.change===f||row[f]===true;
  };
  const visible=rows.filter(r=>matches(r,view.filter)&&[r.label,r.a.task_id,r.file,r.prompt?.question,...(r.prompt?.tags||[]),...r.issues,...r.fields,...r.fixes].join(' ').toLowerCase().includes(view.query.toLowerCase().trim()));
  return {options,view,panel,rows,models,names,matches,visible};
}
function pairButtons(pair,group){
  return [['win',pair.wins,'胜'],['tie',pair.ties,'平'],['loss',pair.losses,'负']].map(([filter,n,s])=>{
    const label=fmt(n)+' '+s;
    if(!n)return label;
    const id=group?group.group_id+':'+pair.candidate_id+':'+filter:
      JSON.stringify([pair.baseline_experiment_id,pair.candidate_experiment_id,pair.model_id,filter]);
    return action(label,group?'q-jump':'q-linked',id,'text-btn q-jump');
  }).join(' ');
}
function jumpToLinked(id){
  const [left,right,model,filter]=JSON.parse(id);
  const index=questionPanels(reportView.result).findIndex(p=>p.a.experiment_id===left&&
    p.b?.experiment_id===right&&p.b.model_id===model&&(filter==='history'?p.history:!p.history&&p.a.model_id===model));
  openReview(index,filter==='history'?'all':filter);
}
function jumpToQuestions(id){
  const last=id.lastIndexOf(':'),first=id.indexOf(':');
  const group=id.slice(0,first),candidate=id.slice(first+1,last),filter=id.slice(last+1);
  const options=questionPanels(reportView.result);
  const index=options.findIndex(p=>p.g.group_id===group&&p.b?.model_id===candidate);
  openReview(index,filter);
}
function openReview(index,filter){
  if(index<0)return toast('当前配对已不可用，请刷新报告。');
  reviewSelect(index,filter||'all');
  reportView.tab='questions';
  render();
  $('#report-tab-questions')?.scrollIntoView({block:'nearest'});
  $('#report-tab-questions')?.focus({preventScroll:true});
}
function outcomeCount(q){
  const known=q.scores.filter(v=>v!=null);
  return known.length?known.filter(Boolean).length+' / '+known.length:'—';
}
function questionsPanel(){
  const readOnly=route.demo||route.sftRun;
  const ctx=reviewState();
  if(!ctx)return empty('暂无逐题数据','请先完成评测。');
  const {options,view,panel,rows,models,names,matches,visible}=ctx;
  const pair=!!panel.b,live=models.some(m=>liveStatus(state.experiments.find(e=>e.id===m.experiment_id)?.status));
  const choices=options.map((p,i)=>`<option value="${i}" ${i===view.index?'selected':''}>${i+1}. ${esc(p.label)}</option>`).join('');
  const filters=panel.prompts?{...questionFilters,broken:'新增错票',fixed:'整票改对'}:questionFilters;
  const categories=Object.entries(filters).flatMap(([f,name])=>{
    if(!pair&&['loss','win','tie'].includes(f))return [];
    const n=rows.filter(r=>matches(r,f)).length;
    return n||f===view.filter||f==='all'?[[f,name+' '+n]]:[];
  });
  const chosen=visible.filter(r=>view.chosen.has(r.key)).length;
  const hint=pair?'仅对齐相同题目和重复序号。差值为候选减去基线，正值表示提升。': '通过次数 / 已评分次数。';
  const header=pair?`<div class="q-sides"><span>基线　<b>${esc(names[0])}</b></span>
      <button ${panel.prompts?'hidden':''} class="text-btn" data-action="q-swap" title="交换两侧，仅影响逐题视图" aria-label="交换基线和候选">${icon('swap')} 交换</button>
      <span>候选　<b>${esc(names[1])}</b></span></div>`:`<h2>${esc(names[0])}</h2>`;
  const table=visible.map(r=>{
    const status=[...r.issues,...r.fixes.map(x=>x+' 有改善'),...r.fields.map(x=>x+(r.added.includes(x)?' 新增错误':' 有误'))].join(' · ')||(r.missing?'未完整判分':r.wrong?'答案未通过':'');
    const change=r.change?questionFilters[r.change]:'未配对';
    return `<tr>
      ${readOnly?'':`<td class="q-mark"><input type="checkbox" data-q-check="${r.i}" aria-label="选择 ${esc(r.label+' '+r.a.task_id)}" ${view.chosen.has(r.key)?'checked':''}></td>`}
      <td class="q-title"><button type="button" class="text-btn row-title" data-action="q-detail" data-id="${r.i}">${esc(r.file||r.a.task_id)}</button>${r.prompt?`<div class="q-brief">${esc(r.prompt.question)}</div>`:''}<div class="subline">${esc(r.file?r.label+' · '+r.a.task_id:r.label)}</div></td>
      <td class="numeric q-a" data-title="${pair?'基线':'通过 / 已评分'}">${outcomeCount(r.a)}</td>
      ${pair?`<td class="numeric q-b" data-title="候选">${r.b?outcomeCount(r.b):'—'}</td><td class="numeric q-change q-${r.change}" data-title="差值"><b>${deltaText(r.delta)}</b><div class="subline">${change}${r.missing&&r.paired?' · 配对 '+r.paired+' 次':''}</div></td>`:''}
      <td class="q-status" data-empty="${!status}">${esc(status||'—')}</td><td class="numeric q-details">${action(pair?'对照':'详情','q-detail',String(r.i),'text-btn')}</td></tr>`;
  }).join('');
  const replay=view.chosen.size?'复跑所选 '+view.chosen.size+' 题':'复跑筛选结果 '+visible.length+' 题';
  const canRun=view.chosen.size||view.field||view.filter!=='all'||view.query.trim();
  const retries=models.flatMap((m,i)=>{
    const run=state.experiments.find(e=>e.id===m.experiment_id);
    const n=cutoffKeys(m).size;
    if(!n||live||!(run?.config?.max_tokens<16384))return [];
    return [action((pair?esc(names[i])+' · ':'')+'提高上限复跑 '+n+' 道截断题','q-cutoff',String(i),'text-btn')];
  });
  const compact=panel.history&&!panel.prompts?'历史共同题按两侧各自的重复次数计算通过率。':hint;
  return `<section class="panel question-review">
    <div class="q-controls">
      ${view.field?`<div class="q-toolbar">仅显示「${esc(view.field)}」正误变化的票据 ${action('移除字段筛选','prompt-questions','','text-btn')}</div>`:''}
      <div class="q-toolbar">${header}
      ${options.length>1?`<select id="q-panel" aria-label="逐题对比组">${choices}</select>`:''}</div>
      <div class="q-toolbar">${filterButtons(categories,view.filter,'q-filter')}
        <input id="q-query" type="search" aria-label="搜索题号、场景题干、标签、文件名、数据集或错误" placeholder="${panel.g.grading_kind==='invoice'||panel.prompts?'文件名、题号或字段':rows.some(r=>r.prompt)?'题干、能力标签或题号':'题号、数据集或错误'}" value="${esc(view.query)}"></div>
      <div class="q-toolbar"><p class="helper">${esc(panel.note||'')} ${compact} ${pair?'错题按候选统计。':''}运行异常单列，可与已判分结果重合。</p>
      ${readOnly?'':`<div class="q-run">${retries.join('')}${supplementButton(reportView.result,ctx)}${view.chosen.size?action('清空勾选','q-clear','','text-btn'):''}
        <button type="button" class="btn small" data-action="q-replay" ${!canRun||live||(!visible.length&&!view.chosen.size)?'disabled':''}>${live?'实验进行中':canRun?replay:'勾选或筛选后复跑'}</button></div>`}</div>
    </div>
    ${visible.length?`<div class="table-wrap"><table class="q-table" data-pair="${pair}"><thead><tr>
      ${readOnly?'':`<th class="q-mark"><input type="checkbox" id="q-all" aria-label="选择全部筛选结果" ${chosen===visible.length?'checked':''}></th>`}
      <th>题目 / 数据集</th><th class="numeric">${pair?'基线':'通过 / 已评分'}</th>
      ${pair?'<th class="numeric">候选</th><th class="numeric">差值（百分点）</th>':''}<th>问题</th><th></th></tr></thead>
      <tbody>${table}</tbody></table></div>
      <div class="table-foot">共 ${visible.length} 题 · 通过次数 / 已评分次数${pair?' · 总分按数据集等权平均，逐题胜负按题计数。':''}</div>`:
      empty('没有匹配的题目','请切换筛选条件或修改搜索词。')}
    </section>`;
}

function trialColumn(r,label,side,diff){
  const header=`<h3><small>${side}</small> ${esc(label)}</h3>`;
  if(r.missing)return `<section>${header}<p class="helper">此序号暂无试验记录</p></section>`;
  const tools=(r.trace||[]).filter(t=>t.event==='tool');
  const calls=tools.map((t,i)=>{
    const arg=t.arguments||{},sql=arg.query||arg.code;
    return `<div class="q-tool ${i===diff?'q-first':''}"><b>${i+1} · ${esc(t.name)}</b> ${i===diff?'<small>首次不同</small>':''}
      <pre class="sample-code">${esc(sql||json(arg))}</pre>
      ${sql&&arg.database?`<small>数据库 · ${esc(arg.database)}</small>`:''}
      ${t.result?.error?`<div class="bad-text">${esc(t.result.error)}</div>`:''}</div>`;
  }).join('');
  return `<section>${header}<div class="trace-meta">${resultLabel(r)}
      <span>${secondsText(r.seconds)}</span><span>${r.usage_known===false?'用量未知':amountText(r.tokens)+' Token'}</span>
      <span>${moneyText(r.cost)}</span></div>
    ${r.error||r.validation_error?`<div class="note error">${esc(r.error||r.validation_error)}</div>`:''}
    ${r.ocr_prompt?showOcrPrompt(r.ocr_prompt,'查看实际提示词',side):''}
    ${r.grading?.fields?invoiceResult(r):''}
    <div class="log-label">模型答案</div><pre class="sample-code">${esc(r.answer==null?'—':typeof r.answer==='string'?r.answer:json(r.answer))}</pre>
    ${officialGrading(r)}${calls?`<div class="log-label">工具调用 · ${tools.length} 次</div>${calls}`:''}
    <details class="q-log"><summary>完整运行记录</summary>${logEvents(r.trace,side)}</details></section>`;
}
function firstToolDifference(trials){
  if(trials.length!==2||trials.some(t=>t.missing))return -1;
  function ordered(value){
    if(Array.isArray(value))return value.map(ordered);
    if(value && typeof value==='object')return Object.fromEntries(Object.keys(value).sort().map(k=>[k,ordered(value[k])]));
    return value;
  }
  const tools=trials.map(r=>(r.trace||[]).filter(t=>t.event==='tool').map(t=>json([t.name,ordered(t.arguments)])));
  for(let i=0;i<Math.max(...tools.map(t=>t.length));i++)if(tools[0][i]!==tools[1][i])return i;
  return -1;
}
function showQuestion(index){
  const {models,rows,names}=reviewState(),row=rows[index];
  if(!row)return;
  const {a,b}=row,count=Math.max(a.scores.length,b?.scores.length||0);
  if(route.sftRun){
    const sides=[a,b].map((q,i)=>[esc(names[i]),q.scores[0]?'通过':'未通过',q.latency_ms.toFixed(2)+' ms']);
    modal(row.label+' · '+a.task_id,reportTable(['模型','末轮精确匹配','生成耗时'],sides,'离线独立评测只保留题号、判分和耗时。'));
    return;
  }
  let first=a.scores.findIndex((v,i)=>v!=null&&b?.scores[i]!=null&&v!==b.scores[i]);
  const field=reportView.review?.field;
  if(field&&b)first=a.scores.findIndex((_,i)=>fieldMistakes(a,field).includes(i)!==fieldMistakes(b,field).includes(i));
  if(b&&['broken','fixed'].includes(reportView.review?.filter)){
    const initial=reportView.review.filter==='broken'?1:0;
    first=a.scores.findIndex((v,i)=>v===initial&&b.scores[i]===1-initial);
  }
  if(first<0)first=Math.max(0,a.scores.findIndex((v,i)=>v===0||b?.scores[i]===0||a.errors[i]||b?.errors[i]));
  const options=Array.from({length:count},(_,i)=>{
    const marks=[a,b].filter(Boolean).map(s=>s.errors[i]||s.misses?.[i]||(s.scores[i]==null?'未评分':s.scores[i]?'通过':'未通过'));
    return `<option value="${i}" ${i===first?'selected':''}>第 ${i+1} 次 · ${esc(marks.join(' / '))}</option>`;
  }).join('');
  modal(row.label+' · '+a.task_id,`<div class="trial-compare">
    <div class="q-toolbar"><select id="q-repeat" aria-label="对照重复序号" ${count===1?'disabled':''}>${options}</select>
      <span class="helper" id="q-first-note"></span></div><div id="q-contents" aria-live="polite"></div></div>`);
  const select=$('#q-repeat'),content=$('#q-contents'),note=$('#q-first-note');
  let version=0;
  select.onchange=async()=>{
    const repeat=Number(select.value),ticket=++version;
    content.innerHTML='<div class="loading">正在读取试验…</div>';note.textContent='';
    try{
      const trials=await Promise.all(models.map(m=>{
        const item={experiment_id:m.experiment_id,model_id:m.model_id,dataset_id:m.invoice_dataset_id||a.dataset_id,task_id:a.task_id,repeat};
        if(repeat>=[a,b][models.indexOf(m)].scores.length)return {missing:true};
        if(route.demo)return reportView.demoTrials.find(r=>r.model_id===m.model_id&&r.dataset_id===a.dataset_id&&r.task_id===a.task_id&&r.repeat===repeat)||{missing:true};
        return api('/api/reports/trial',item);
      }));
      if(!content.isConnected||ticket!==version)return;
      const diff=firstToolDifference(trials);
      note.textContent=diff>=0?'第 '+(diff+1)+' 次工具调用的名称或参数首次不同':'';
      const question=trials.find(t=>t.question)?.question||'';
      const bill=trials.find(t=>t.grading?.image_ids?.length)?.grading;
      const intro=bill?`<details class="q-invoice"><summary>${esc(bill.filename)} · 查看原图（${bill.image_ids.length} 页）</summary>
        ${bill.image_ids.map(invoiceImage).join('')}</details>`:`<p class="trace-intro">${esc(question)}</p>`;
      const ref=trials.find(t=>t.reference)?.reference;
      const key=ref?`<div class="q-reference"><b>标准答案 · ${esc(scenarioAnswers[ref.validator]?.[0]||ref.validator)}</b>
        <pre class="sample-code">${esc(typeof ref.expected==='string'?ref.expected:json(ref.expected))}</pre>
        ${ref.sql?`<details><summary>查看参考 SQL</summary><pre class="sample-code">${esc(ref.sql)}</pre></details>`:''}</div>`:'';
      content.innerHTML=`${intro}${key}<div class="q-columns">${trials.map((t,i)=>trialColumn(t,names[i],models.length===1?'本次':i?'候选':'基线',diff)).join('')}</div>`;
    }catch(e){if(ticket===version)content.innerHTML=empty('无法读取此试验',e.message);}
  };
  select.onchange();
}
function originalQuestionKeys(keys,model){
  if(!model.invoice_dataset_id)return keys;
  return new Set([...keys].map(key=>JSON.stringify([model.invoice_dataset_id,JSON.parse(key)[1]])));
}
function cutoffKeys(model){
  return new Set((model.questions||[]).filter(q=>Object.values(q.errors).includes('输出截断')).map(questionKey));
}
async function replayCutoff(index){
  if(route.demo||route.sftRun)return;
  const current=route,m=reviewState().models[index],keys=originalQuestionKeys(cutoffKeys(m),m);
  const snap=await api('/api/experiments/'+encodeURIComponent(m.experiment_id)+'/snapshot');
  if(current!==route||$('#dialog').open)return;
  const model=snap.models.find(x=>x.id===m.model_id);
  if(!model||!keys.size||!supplementModels(snap,[model.id]).length)throw Error('原模型连接已变化，请重新选择。');
  const old=snap.config.max_tokens;
  const next=Math.min(16384,Math.max(8192,old*2));
  diagnosticForm({...snap,config:{...snap.config,max_tokens:next}},keys,'errors',[snap.id],[model]);
  $('#modal-form details.advanced').open=true;
  $('#modal-form .note').textContent='仅复跑该模型的 '+keys.size+' 道截断题。每次输出上限由 '+fmt(old)+' 提至 '+fmt(next)+' Token，费用可能增加。确认运行后单独保存成绩。';
}
function diagnosticForm(snapshot,keys,kind,ids,models){
  const selected=snapshot.manifest.datasets.map(d=>({...d,tasks:d.tasks.filter(t=>keys.has(questionKey({dataset_id:d.id,task_id:t.id})))})).filter(d=>d.tasks.length);
  if(!selected.length||selected.reduce((n,d)=>n+d.tasks.length,0)!==keys.size)throw Error('题目与配置快照不一致。');
  for(const ds of selected){
    const current=state.datasets.find(d=>d.id===ds.id);
    if(!current||current.revision!==ds.revision||!ds.tasks.every(t=>current.task_ids.includes(t.id)))throw Error('来源题目或版本已不可用，请先检查数据集。');
  }
  newExperiment({...snapshot,manifest:{...snapshot.manifest,datasets:selected},models,
    diagnostic:{experiment_ids:[...new Set(ids)],kind}});
}
async function replayQuestions(){
  if(route.demo||route.sftRun)return;
  const {view,models,visible,panel}=reviewState();
  const keys=view.chosen.size?view.chosen:new Set(visible.map(r=>r.key));
  const kind=view.chosen.size?'selection':({loss:'regressions',wrong:'wrong',errors:'errors'}[view.filter]||'selection');
  const current=route;
  const snaps=await Promise.all(models.map(m=>api('/api/experiments/'+encodeURIComponent(m.experiment_id)+'/snapshot')));
  if(current!==route||$('#dialog').open)return;
  const selected=models.map((m,i)=>snaps[i].models.find(x=>x.id===m.model_id));
  const candidates=panel.names?selected.slice(-1):selected;
  const crossVersion=panel.prompts&&models[0].invoice_dataset_id!==models[1].invoice_dataset_id;
  const sources=crossVersion?snaps.slice(-1):snaps;
  diagnosticForm(snaps.at(-1),originalQuestionKeys(keys,models.at(-1)),kind,sources.map(s=>s.id),candidates);
}
function replayDetail(kind){
  const trials=detail.results.filter(r=>kind==='wrong'?r.status==='completed'&&r.passed===false&&!r.validation_error:r.status==='failed'||r.validation_error);
  diagnosticForm(detail,new Set(trials.map(questionKey)),kind,[detail.id],detail.models);
}
function failureReplay(e){
  if(liveStatus(e.status))return '';
  const counts={wrong:new Set(),errors:new Set()};
  for(const r of e.results){
    if(r.status==='failed'||r.validation_error)counts.errors.add(questionKey(r));
    else if(r.status==='completed'&&r.passed===false)counts.wrong.add(questionKey(r));
  }
  if(!counts.wrong.size&&!counts.errors.size)return '';
  return `<div class="failure-replay"><span>诊断复跑</span>
    ${counts.wrong.size?action('错题 '+counts.wrong.size+' 题','replay-failures','wrong','text-btn'):''}
    ${counts.errors.size?action('异常 '+counts.errors.size+' 题','replay-failures','errors','text-btn'):''}
    <small>按题去重，在新实验中运行</small></div>`;
}
function bindQuestionReview(){
  document.addEventListener('change',e=>{
    const el=e.target;
    if(el.id==='q-panel'){reviewSelect(Number(el.value));render();}
    if(el.id!=='q-all'&&el.dataset.qCheck==null)return;
    const {view,visible,rows}=reviewState();
    const targets=el.id==='q-all'?visible:[rows[Number(el.dataset.qCheck)]];
    for(const row of targets)el.checked?view.chosen.add(row.key):view.chosen.delete(row.key);
    render();
    if(el.id!=='q-all')document.querySelector('[data-q-check="'+el.dataset.qCheck+'"]')?.focus({preventScroll:true});
  });
  document.addEventListener('input',e=>{
    if(e.target.id!=='q-query'||e.isComposing)return;
    reportView.review.query=e.target.value;reportView.review.chosen.clear();render();
  });
}
