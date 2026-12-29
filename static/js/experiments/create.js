function trialEstimate(architectures,modelCount,questionCount,repeats,maxSteps,maxTokens) {
  const base=modelCount*questionCount*repeats;
  const attempts=base*architectures.length;
  const minimum=attempts+(architectures.includes('plan')?base:0);
  if(!maxSteps && architectures.some(k=>k==='react'||k==='plan')){
    return {attempts,minimum,calls:null,outputTokens:null};
  }
  const calls=base*architectures.reduce((n,key)=>n+(['single','vision','text'].includes(key)?1:maxSteps+Number(key==='plan')),0);
  return {attempts,minimum,calls,outputTokens:calls*maxTokens};
}

function batchReplayNote(clone,python) {
  const notices=['可勾选新模型与原基线同跑。提交时使用当前保存的连接和数据集。'];
  const changedModels=clone.models.some(previous=>{
    const current=state.models.find(m=>m.id===previous.id);
    return !current?.has_key || current.model!==previous.model || current.base_url!==previous.base_url || (current.version||'')!==(previous.version||'');
  });
  if (changedModels) notices.push('部分连接已变更或不可用，请核对模型和基线。');
  if (clone.manifest.datasets.some(d=>{
    const current=state.datasets.find(x=>x.id===d.id);
    return !current || current.revision!==d.revision || d.tasks.some(t=>!current.task_ids?.includes(t.id));
  })) notices.push('原题目或版本有变化，请核对数据范围。');
  if (python && !state.capabilities?.python) notices.push('原批次启用了 Python，但当前沙箱不可用。');
  return `<div class="note ${notices.length>1?'warn':''}">${notices.join(' ')}</div>`;
}

// Store only random IDs in the current tab. Never retry a paid POST after losing its response.
const uncertainRuns=new WeakMap();
function pendingRunIds(){
  const ids=recallWork('submissions');
  return Array.isArray(ids)?ids.filter(id=>typeof id==='string'&&/^[a-f0-9]{32}$/.test(id)):[];
}
function forgetSubmission(id){
  const rest=pendingRunIds().filter(key=>key!==id);
  rememberWork('submissions',rest.length?rest:null);
}
async function lookupSubmission(id){
  const receipt=await api('/api/submissions/'+encodeURIComponent(id));
  if(!receipt.experiment_ids.length)throw Error(receipt.id?'实验记录已删除。':'暂未查到实验，后台可能仍在校验。');
  return receipt;
}
async function submitRun(form,url,payload){
  let id=uncertainRuns.get(form);
  if(!id){
    id=crypto.randomUUID().replaceAll('-','');
    rememberWork('submissions',[...pendingRunIds(),id]);
    try{
      const result=await api(url,{...payload,submission_id:id});
      forgetSubmission(id);
      return result;
    }catch(error){
      if(!error.unknown&&!(error instanceof SyntaxError||error instanceof TypeError)){
        forgetSubmission(id);
        throw error;
      }
      uncertainRuns.set(form,id);
    }
  }
  try{
    const receipt=await lookupSubmission(id);
    forgetSubmission(id);
    return {id:receipt.id,experiments:receipt.experiment_ids.map(id=>({id})),recovered:true};
  }catch{
    throw Error('提交结果未知。请关闭窗口，到「实验记录」查询原提交。此窗口不会再次提交。');
  }
}

async function submitExperiment(form,payload,questionCount){
  const estimate=form.querySelector('#run-estimate');
  const previous=estimate.innerHTML;
  const started=Date.now();
  const official=payload.dataset_ids.some(id=>id.startsWith('dab-'));
  const preventExit=event=>{event.preventDefault();event.returnValue='';};
  const showWait=()=>{
    const elapsed=Math.floor((Date.now()-started)/1000);
    const duration=Math.floor(elapsed/60)+' 分 '+String(elapsed%60).padStart(2,'0')+' 秒';
    estimate.textContent=(official?'等待官方数据校验和入队':'等待实验入队')+' · '+questionCount+' 题 · '+duration;
  };
  const info=document.createElement('div');
  info.className='submit-note';
  info.textContent=(official?'官方数据文件校验可能需要几分钟。':'')+'请勿刷新或重复提交。关闭页面不会撤销请求。';
  const actions=form.querySelector('.form-actions');
  actions.prepend(info);
  const cancel=actions.querySelector('[data-action=close]');
  cancel.hidden=true;
  const fields=[...form.children].filter(el=>el!==actions);
  fields.forEach(el=>el.inert=true);
  window.addEventListener('beforeunload',preventExit);
  showWait();
  const timer=setInterval(showWait,1000);
  try{
    return await submitRun(form,'/api/batches',payload);
  }finally{
    clearInterval(timer);
    window.removeEventListener('beforeunload',preventExit);
    fields.forEach(el=>el.inert=false);
    estimate.innerHTML=previous;
    info.remove();
    cancel.hidden=false;
  }
}

function experimentModes(){
  return `<div class="tabs" id="experiment-modes" aria-label="实验类型">
    <button type="button" class="tab active" data-action="experiment-mode" data-id="dataset" aria-pressed="true">数据集评测</button>
    <button type="button" class="tab" data-action="experiment-mode" data-id="performance" aria-pressed="false">并发性能测试</button>
  </div><div id="performance-panel" hidden></div>`;
}
function switchExperimentMode(mode){
  if(modalBusy)return;
  const panel=$('#performance-panel'), performance=mode==='performance';
  for(const button of $$('#experiment-modes button')){
    button.classList.toggle('active',button.dataset.id===mode);
    button.setAttribute('aria-pressed',String(button.dataset.id===mode));
  }
  panel.nextElementSibling.hidden=performance;
  panel.hidden=!performance;
  if(performance&&!panel.childElementCount){
    const preferred=$('#modal-form [name=model_ids]:checked')?.value;
    benchmarkForm(preferred||state.models.find(m=>m.has_key)?.id,panel);
  }
  setGuideHelp();
}
function newExperiment(clone,batch=[],datasetId=null,benchmark=null,options={}) {
  if(clone?.prompt_version)return promptWorkspace(state.experiments.filter(r=>r.batch_id===clone.batch_id));
  if(clone?.grading_kind==='benchmark')return benchmarkForm(clone.models[0].id,null,clone);
  const models=[...state.models].sort((a,b)=>(b.id==='default')-(a.id==='default'));
  const datasetSnapshots=new Map(state.datasets.map(d=>[d.id,d.snapshot_id]));
  const bank=experimentBank(clone,datasetId);
  // Generic forms start empty. Only explicit shortcuts, a dataset link or a
  // restored snapshot can select questions on behalf of the user.
  const suggest=!clone&&!datasetId&&!options.banks;
  if(options.banks){
    const targets=bank.groups.filter(g=>options.banks.includes(g.id)&&g.source===bank.source&&g.ready);
    if(targets.length!==options.banks.length)throw Error('所选题集已变化，请重新选择。');
    for(const g of targets){
      g.initial=true;
      g.selected=new Set(g.tasks.map(t=>t.id));
    }
  }
  if(benchmark?.quickRetail){
    const retail=bank.groups.find(g=>g.id==='demo-retail');
    if(retail)retail.selected=new Set(['revenue']);
  }
  if(!clone && !datasetId && route.page==='datasets' && bank.groups.some(g=>g.source===datasetView.source))bank.source=datasetView.source;
  const target=state.datasets.find(d=>d.id===datasetId);
  const authorMatch=(d,m)=>d?.authors?.some(a=>a.id===m.id||a.model===m.model);
  const sources=options.banks?state.datasets.filter(d=>options.banks.includes(d.id)):[target];
  const firstReady=benchmark?.id||models.find(m=>m.has_key&&!sources.some(d=>authorMatch(d,m)))?.id||models.find(m=>m.has_key)?.id;
  if (!bank.groups.length) {
    const message='请先安装官方数据集或导入本地题目。';
    modal('新建实验',experimentModes()+'<div>'+empty('准备实验',message,action('管理'+names.datasets,'setup','datasets','btn primary'))+'</div>');
    return;
  }
  const cfg=options.retest?.config||clone?.config||(benchmark?.quickRetail||target?.source==='scenario-table'?{architecture:'single'}:{}), available=state.capabilities?.python;
  const modes=new Set(batch.map(e=>e.config.thinking_mode||'default'));
  const thinking=modes.size>1?'compare':cfg.thinking_mode||'default';
  const chosenArchitectures=options.retest?.architectures||(['vision','text'].includes(cfg.architecture)?['react']:batch.length?batch.map(e=>e.config.architecture):[cfg.architecture||'react']);
  const python=batch.length?batch.some(e=>e.config.python_tool):cfg.python_tool;
  modal(options.retest?'补题复测':clone?.diagnostic?'诊断复跑':batch.length?'按此批次复跑':clone?'复跑实验':options.compare?'发起模型对比':'新建实验',`${clone?'':experimentModes()}<form id="modal-form" class="run-form">
    ${clone?.diagnostic?`<div class="note">只复跑来源实验中勾选的题目，使用当前连接和数据集。新成绩单独保存，点击「开始运行」后才会调用模型。${new Set(clone.models.map(m=>m.id)).size===1?' 请核对当前模型和参数。':''}</div>`:batch.length?batchReplayNote(clone,python):''}
    ${options.retest?`<div class="helper">已沿用原批次参数，复测新版全部题目。请核对思考模式、输出上限和调用预算。</div>`:''}
    ${clone?'':runToolbar()}${suggest?runShortcuts(bank):''}
    <div class="run-fields">
      <label class="field">名称<input name="name" required maxlength="120" value="${esc(clone?(clone.batch_name||clone.name)+(clone.diagnostic?uiText(' · 诊断复跑'):uiText(' · 复跑')):options.retest?target.name+uiText(' · 补题复测'):target?.source?.startsWith('scenario-')?target.name+uiText(' · 模型对比'):(uiLocale()==='en'?'Experiment ':'实验 ')+date(new Date().toISOString()))}"></label>
      <div class="repeat-field"><div class="repeat-title"><label for="run-repeats">重复次数</label>${action('设为 5 次','repeat-five','','text-btn')}</div><input id="run-repeats" aria-label="每题重复次数" name="repeats" type="number" min="1" max="20" value="${cfg.repeats||1}" required></div>
      <label class="field" title="各模型共用并发名额，评测同时统计正确率和请求性能"><span>并发数</span><input type="number" name="concurrency" min="1" max="${state.capabilities?.max_concurrency||128}" step="1" value="${cfg.concurrency||benchmark?.concurrency||1}" required></label>
    </div>
    <div class="form-section run-model-title">模型
      <button type="button" id="compare-next" class="text-btn" hidden></button>
      <button type="button" id="run-connect" class="text-btn">${firstReady?'添加模型':'配置模型'}</button>
    </div><div class="checks model-choices">${models.map(m=>runModelChoice(m,clone?clone.models.some(x=>x.id===m.id):options.modelIds?.length?options.modelIds.includes(m.id):m.id===firstReady)).join('')}</div>
    ${clone?'<div class="helper" id="run-feedback" role="status"></div>':'<div class="helper" id="comparison-hint" hidden></div>'}
    <label class="field baseline-field" id="baseline-field" hidden>基线模型<select name="baseline" id="baseline"></select></label>
    ${state.capabilities?.thinking?`<div class="thinking-controls">
      <label for="thinking-mode">思考模式</label>
      <select id="thinking-mode" name="thinking_mode">${Object.entries(state.capabilities.thinking_levels?{...thinkingNames,level:'指定思考等级'}:thinkingNames).map(([key,title])=>`<option value="${key}"${key===thinking?' selected':''}>${title}</option>`).join('')}</select>
      <label id="thinking-format" hidden>参数格式<select name="thinking_api">
        <option value="auto">按供应商自动适配</option>
        <option value="template" ${cfg.thinking_api==='template'?'selected':''}>vLLM · chat_template_kwargs</option>
        <option value="direct" ${cfg.thinking_api==='direct'?'selected':''}>顶层 · enable_thinking</option>
      </select></label>
      <small id="thinking-hint"></small>
      ${state.capabilities.thinking_levels?levelFields(models,cfg):''}
    </div>`:''}
    ${clone?'':`<div class="quick-count" id="quick-count" hidden><span>每题运行</span>
      <div class="run-modes" role="group" aria-label="每题运行次数">${[1,3,5].map(n=>`<button type="button" data-quick-repeat="${n}">${n} 次</button>`).join('')}</div></div>`}
    <div class="helper" id="author-note" hidden>所选模型参与过出题。建议加入独立模型，复核评分答案后再作选型判断。</div>
    <div id="db-architectures"><div class="form-section">架构 ${action('全选 SQL 与智能体','all-architectures','','text-btn')}</div>
    <div class="checks arch-choices${bank.groups.some(g=>g.source==='invoice')?' with-direct':''}">${Object.entries(arch).filter(([key])=>!['vision','text'].includes(key)).map(([key,label])=>`<label class="check" data-arch="${key}" title="${esc(archHelp[key])}"><input type="checkbox" name="architectures" value="${key}" ${chosenArchitectures.includes(key)?'checked':''}>${arch[key]}</label>`).join('')}
    ${bank.groups.some(g=>g.source==='invoice')?`<label class="check" data-arch="vision" title="${esc(archHelp.vision)}"><input type="checkbox" id="direct-llm" value="vision">Direct LLM</label>`:''}</div>
    <div class="helper" id="vision-help" hidden>整份票据 → 视觉模型 → 字段 JSON · 不调用工具</div>
    </div>${ocrPromptEditor(state.capabilities?.ocr_prompt,clone,state.capabilities?.ocr_prompt_limit)}${datasetChoices(bank)}
    <div id="run-warning" class="helper" role="status"></div>
    <details class="advanced"><summary>运行参数</summary><div class="form-grid">
    <label class="field">单题超时（秒）<input name="trial_timeout" type="number" min="10" max="1800" value="${cfg.trial_timeout||600}" required></label>
    <label class="field" id="steps-field">循环轮数上限（可选）<input name="max_steps" type="number" min="1" step="1" placeholder="留空不限轮数" value="${cfg.max_steps??''}"></label>
    <label class="field">Temperature<input name="temperature" type="number" min="0" max="2" step="0.1" value="${cfg.temperature??0}" required></label>
    <label class="field">最大响应 token<input name="max_tokens" type="number" min="128" max="16384" value="${cfg.max_tokens||4096}" required></label>
    <label class="field">批次调用次数上限（可选）<input name="max_batch_calls" type="number" min="1" max="2147483647" step="1" value="${cfg.max_batch_calls??''}" placeholder="留空不限次数"></label>
    <label class="field">单次试验累计 Token 停止线（可选）<input name="max_trial_tokens" type="number" min="1" max="2147483647" step="1" value="${cfg.max_trial_tokens??''}" placeholder="仅用于多轮调用"></label></div>
    <p class="helper">一个批次内的所有模型、架构与思考模式共用调用次数。请求发出前占用一次，失败或中断仍计入。单次试验按已返回的输入和输出合计，达到停止线或用量未知时不再追加调用，最后一次可能超出。</p>
    <div id="python-options"><label class="check simple"><input type="checkbox" name="python_tool" ${available&&python?'checked':''}>启用 Python 沙箱<span class="check-meta">${available?'仅限 ReAct 与 Plan-and-Execute':'当前不可用'}</span></label>
    ${state.capabilities?.python_runtime?`<div class="helper">${esc(state.capabilities.python_runtime)}</div>`:''}
    </div><p class="helper" id="token-budget"></p></details>
    ${formActions('开始运行','<div class="run-estimate" id="run-estimate" aria-live="polite"></div>')}</form>`);
  const form=$('#modal-form');
  const syncOcrPrompt=bindOcrPrompt(state.capabilities?.ocr_prompt,clone);
  const picker=bindQuestionBank(bank,updateEstimate);
  const syncSuggestions=suggest&&form.querySelectorAll?bindRunShortcuts(form,bank,picker):null;
  let reviewPlan,confirmed=false;
  const direct=$('#direct-llm'), dbChoices=$$('#modal-form [name=architectures]');
  let priorBank=bank.groups.find(g=>g.source!=='invoice')?.source;
  let priorChoices=null;
  if(direct) direct.onchange=()=>picker.switchSource(direct.checked||!priorBank?'invoice':priorBank);
  const syncLevels=bindLevels(form);
  const compareNext=$('#compare-next');
  let candidate,budgetWarning,chooseMode,recipe;
  const simple=()=>form.classList?.contains('quick-run');
  if(form.querySelectorAll)bindRunConnections(form,models,updateEstimate);
  if(compareNext)compareNext.onclick=()=>{
    const target=$$('#modal-form [name=model_ids]').find(el=>el.value===candidate?.id);
    if(!target||target.disabled||target.checked)return;
    target.checked=true;
    target.dispatchEvent(new Event('change',{bubbles:true}));
    target.focus({preventScroll:true});
  };
  form.addEventListener('click',event=>{
    const repeat=event.target.closest('[data-quick-repeat]');
    if(repeat){
      form.elements.repeats.value=repeat.dataset.quickRepeat;
      updateEstimate();
      return;
    }
    const fix=event.target.closest('[data-run-fix]');
    if(fix){
      const el=form.querySelector(fix.dataset.runFix);
      if(el?.id==='run-connect')return el.click();
      el?.focus({preventScroll:true});el?.scrollIntoView({block:'center'});
      return;
    }
    const cover=event.target.closest('[data-budget-cover]');
    if(cover&&budgetWarning){
      form.elements.max_batch_calls.value=budgetWarning.cover;
      updateEstimate();
      form.querySelector('[type=submit]').focus({preventScroll:true});
      return;
    }
    const button=event.target.closest('[data-run-limit]');
    if(!button)return;
    if(simple())chooseMode(false);
    const input=form.elements[button.dataset.runLimit];
    form.querySelector('.advanced').open=true;
    input.focus({preventScroll:true});
    input.scrollIntoView({block:'center'});
  });
  function updateEstimate(event) {
    const selected=$$('#modal-form [name=model_ids]:checked').map(x=>x.value);
    const vision=$('#data-source').value==='invoice', text=$('#data-source').value==='text';
    if(event?.target?.name==='architectures' && $('#data-source').value==='invoice' && priorBank){
      priorChoices=null;
      picker.switchSource(priorBank);
      return;
    }
    if((vision||text) && !priorChoices){
      priorChoices=dbChoices.filter(input=>input.checked).map(input=>input.value);
      dbChoices.forEach(input=>input.checked=false);
    } else if(!vision&&!text){
      priorBank=$('#data-source').value;
      if(priorChoices)dbChoices.forEach(input=>input.checked=priorChoices.includes(input.value));
      priorChoices=null;
    }
    if(direct) direct.checked=vision;
    syncOcrPrompt(vision,vision?picker.selectedInvoice():null);
    $('#vision-help').hidden=!vision&&(!text||simple());
    form.querySelector('.arch-choices').hidden=text;
    if(text)$('#vision-help').textContent='文本直答 · 每题一次调用，按文本、数值、集合或 JSON 自动评分';
    if(vision){
      const plain=models.some(m=>selected.includes(m.id) && /^http:\/\//i.test(m.base_url));
      $('#vision-help').textContent='整份票据 → 视觉模型 → 字段 JSON · 不调用工具'+(plain?'。所选接口含 HTTP，票据将明文传输。':'');
    }
    $('#python-options').hidden=vision||text;
    form.querySelector('[data-action=all-architectures]').hidden=vision||text;
    const plan=recommendedPlan($('#data-source').value);
    const quickCount=$('#quick-count');
    if(quickCount){
      quickCount.hidden=!simple()||!options.compare;
      if(!quickCount.hidden)for(const button of quickCount.querySelectorAll('button')){
        button.setAttribute('aria-pressed',String(button.dataset.quickRepeat===form.elements.repeats.value));
      }
    }
    if(simple())$('#quick-plan').textContent=!picker.selected().length?'选择题集后自动匹配评测方式。':($('#data-source').value==='demo'?'示例题仅用于自测 · ':'')+plan[1]+' · 串行 · 接口默认思考模式'+(form.elements.max_trial_tokens.value?' · 已保留 Token 停止线':'');
    const architectures=simple()?[plan[0]]:vision?['vision']:text?['text']:$$('#modal-form [name=architectures]:checked').map(x=>x.value);
    const {count,mongo,small,preview}=picker.update(event,architectures);
    const chosen=picker.selected();
    syncSuggestions?.(chosen);
    const chosenIds=new Set(chosen.map(s=>s.id));
    const author=m=>state.datasets.some(d=>chosenIds.has(d.id)&&authorMatch(d,m));
    $('#author-note').hidden=!models.some(m=>selected.includes(m.id)&&author(m));
    if(compareNext){
      const current=selected.length===1&&models.find(m=>m.id===selected[0]);
      const eligible=current?models.filter(m=>m.has_key&&m.id!==current.id&&!author(m)):[];
      candidate=eligible.find(m=>m.model!==current.model)||eligible[0];
      compareNext.hidden=!candidate;
      if(candidate)compareNext.textContent=compareNext.title=`加入 ${modelLabel(candidate)} 对比`;
    }
    const hint=$('#comparison-hint');
    if(hint){
      hint.hidden=!options.compare||selected.length!==1||form.elements.thinking_mode?.value==='compare';
      if(!hint.hidden)hint.textContent=candidate?'当前为单模型试跑，加入第二个模型即可对比。':
        models.some(m=>m.has_key&&!selected.includes(m.id)&&author(m))?'其他可用模型参与过出题，未自动勾选。可手动加入，或先单模型试跑。':
        '可以先用一个模型试跑，添加第二个模型后即可对比。';
    }
    const baseline=$('#baseline'),prior=baseline.value || clone?.models[0]?.id || options.modelIds?.[0];
    if (!event || event.target.name==='model_ids') {
      baseline.innerHTML=selected.map(id=>`<option value="${esc(id)}" ${id===prior?'selected':''}>${esc(modelLabel(models.find(m=>m.id===id)))}</option>`).join('');
      $('#baseline-field').hidden=selected.length<2;
    }
    const iterative=!vision && !text && architectures.some(k=>k!=='single');
    $('#steps-field').hidden=form.elements.max_steps.disabled=!iterative;
    form.elements.python_tool.disabled=!iterative || !available;
    const repeats=Number(form.elements.repeats.value);
    const mode=form.elements.thinking_mode?.value||'default';
    const compare=mode==='compare';
    if(form.elements.thinking_mode){
      $('#thinking-format').hidden=mode==='default'||mode==='level';
      syncLevels();
      $('#thinking-hint').textContent=mode==='level'?'每个模型可单独填写接口参数。':compare?'同一组题分别关闭、开启思考，试验次数翻倍。':mode==='default'?'不发送思考参数':'请确认模型接口支持所选参数。';
    }
    const budget=trialEstimate(architectures,selected.length*(compare?2:1),count,repeats,Number(form.elements.max_steps.value),Number(form.elements.max_tokens.value));
    const incompatible=mongo && architectures.includes('single');
    const tooMany=selected.length*count*repeats>10000;
    $('#run-warning').textContent=!selected.length?(models.some(m=>m.has_key)?'请至少选择一个模型。':'请先点击「配置模型」添加密钥。'):!architectures.length?'请至少选择一种架构。':!count?'请选择已就绪的题目。':incompatible?'Single-Pass SQL 不支持 MongoDB，请调整架构或题目。':tooMany?'每种架构最多 10,000 次试验，请减少模型、题目或重复次数。':!vision && selected.length>1 && (repeats<5||count<10||small)?'本轮可对比样本表现。选型建议至少 10 题，每库 2 题，每题 5 次。':'';
    $('#run-warning').classList.toggle('blocking',incompatible||tooMany);
    const timeout=Number(form.elements.trial_timeout?.value);
    const parallel=Math.min(count*selected.length*repeats,Number(form.elements.concurrency?.value||1));
    const callLimit=Number(form.elements.max_batch_calls?.value)||null;
    if(form.elements.max_trial_tokens)form.elements.max_trial_tokens.disabled=!iterative;
    const calls=callLimit?Math.min(callLimit,budget.calls??Infinity):budget.calls;
    const limit=calls==null?(timeout>0?`每题限时 ${fmt(timeout)} 秒，调用次数不限`:'请填写单题超时'):`最多 ${fmt(calls)} 次模型调用`;
    const shortfall=callLimit&&callLimit<budget.minimum;
    const reason=budget.minimum>budget.attempts?
      `规划和执行各需一次调用，完整覆盖至少需要 ${fmt(budget.minimum)} 次调用。`:
      `至少 ${fmt(budget.attempts-callLimit)} 次试验无法调用模型。`;
    budgetWarning=shortfall?{attempts:budget.attempts,limit:callLimit,shortfall:reason,cover:budget.calls||budget.minimum}:null;
    const adjust=shortfall?`<span class="run-shortfall">上限不足，${reason}</span> <button type="button" class="text-btn" data-budget-cover>${budget.calls?'调至':'至少设为'} ${fmt(budgetWarning.cover)} 次</button> <button type="button" class="text-btn" data-run-limit="max_batch_calls">手动调整</button>`:
      calls==null?'<button type="button" class="text-btn" data-run-limit="max_steps">限制轮数</button>':'';
    let estimateMarkup=!count?'请先选择数据集或题目':!budget.attempts?'请选择模型和架构':
      `<strong>${fmt(budget.attempts)} 次试验</strong> · ${limit}${parallel>1?' · 最多 '+parallel+' 路并发':''}<br>${architectures.length} 架构 × ${compare?'2 种模式 × ':''}${selected.length} 模型 × ${count} 题 × ${repeats} 次${adjust?(shortfall?'<br>':' · ')+adjust:' · 同步统计并发性能'}`;
    $('#token-budget').textContent=callLimit?
      (shortfall?'额度不足，部分试验将无法完成。':'')+'本批次最多输出 '+fmt(calls*Number(form.elements.max_tokens.value))+' Token，输入量取决于题目和工具返回。':
      budget.calls==null?'不限轮数，模型提交答案或达到单题时限时停止。调用次数和总 Token 用量不设固定上限。':`${iterative?'轮数或时间先达到上限时停止。':''}按每次响应上限计算，最多输出 ${fmt(budget.outputTokens)} token。`;
    if(preview&&count)$('#run-warning').textContent='正在预览题集。请点击「选用」替换已选题，或切回「题集预设」保留原选择。';
    const submit=form.querySelector('[type=submit]');
    submit.disabled=!!preview || incompatible || tooMany || budget.attempts<1;
    submit.title=submit.disabled?$('#run-warning').textContent||'请先选择可用的模型、架构和题目':shortfall?'本次预算不足，需再次确认':'';
    $('#run-warning').hidden=submit.disabled;
    submit.setAttribute?.('aria-describedby','run-estimate');
    if(submit.disabled&&submit.title){
      const link=!selected.length?(models.some(m=>m.has_key)?['[name=model_ids]:enabled','选择模型']:['#run-connect','配置模型']):
        !architectures.length?['[name=architectures]','选择架构']:!count?['[data-bank-source][aria-pressed=true]','前往选题']:null;
      estimateMarkup=esc(submit.title)+(link?` <button type="button" data-run-fix="${link[0]}" class="text-btn">${link[1]}</button>`:'');
    }
    if(form.querySelectorAll){
      const type=$('#data-source').value;
      const ordered=selected.map(id=>models.find(m=>m.id===id)).sort((a,b)=>(b.id===baseline.value)-(a.id===baseline.value));
      const sets=chosen.map(s=>{
        const name=bank.groups.find(g=>g.id===s.id&&g.source===type)?.name||s.id;
        const version=type==='plain'?' · 无提示':type==='official'?' · 带提示':scenarioRevision(state.datasets.find(d=>d.id===s.id));
        return {...s,name:name+version};
      });
      const modelNames=ordered.map(m=>modelLabel(m));
      const subject=ordered.length>1?modelNames[0]+'（基线） vs '+modelNames.slice(1).join('、'):ordered.length?modelNames[0]+(compare?' · 思考模式对比':' · 单模型试跑'):'';
      const names=sets.map(s=>s.name).join('、');
      if(!submit.disabled){
        const full=subject+' · '+names;
        const brief=(sets.length>1?sets[0].name+' 等 '+sets.length+' 组':names)+' · '+subject;
        estimateMarkup=`<span class="run-scope" title="${esc(full)}">${esc(brief)}</span>`+estimateMarkup;
      }
      submit.textContent=options.compare?(ordered.length===1?(compare?'核对思考模式对比':'核对单模型试跑'):'核对模型对比'):'开始运行';
      reviewPlan={sets,changes:options.retest?retestChanges(form,options.retest,architectures,ordered):null,
        compareThinking:compare,maxTokens:Number(form.elements.max_tokens.value),models:ordered,source:type,baseline:baseline.value,limit,count,repeats,attempts:budget.attempts,
        architectures,parallel,thinking:form.elements.thinking_mode?.selectedOptions?.[0]?.textContent,
        output:calls==null?null:calls*Number(form.elements.max_tokens.value),
        author:!$('#author-note').hidden,shortfall:budgetWarning?.shortfall};
    }
    // Blur emits "change" between pointerdown and click. Preserve the button
    // the user pressed if the estimate has not actually changed.
    const estimate=$('#run-estimate');
    if(estimate._markup!==estimateMarkup){
      estimate.innerHTML=estimateMarkup;
      estimate._markup=estimateMarkup;
    }
    recipe?.changed(event);
  }
  form.querySelector('[data-action=all-architectures]').addEventListener('click',()=>{
    $$('#modal-form [name=architectures]').forEach(input=>input.checked=true);
    updateEstimate();
  });
  form.querySelector('[data-action=repeat-five]').addEventListener('click',()=>{
    form.elements.repeats.value='5';
    updateEstimate();
  });
  form.addEventListener('change',updateEstimate);
  form.addEventListener('input',event=>{if(event.target.type==='number')updateEstimate(event);});
  if(!clone&&form.querySelectorAll){
    chooseMode=bindRunMode(form,!!options.quick,updateEstimate);
    if(options.compare&&!options.resume&&!options.modelIds?.length&&candidate)compareNext.click();
    recipe=bindRecipes(form,picker,chooseMode,updateEstimate,options);
  }else updateEstimate();
  bindForm(async f=>{
    const ids=f.getAll('model_ids'),base=f.get('baseline');
    const selection=picker.selected();
    if(!selection.length) throw Error('请先选择已就绪的题目。');
    const vision=$('#data-source').value==='invoice', text=$('#data-source').value==='text';
    const selectedArch=simple()?[recommendedPlan($('#data-source').value)[0]]:vision?['vision']:text?['text']:f.getAll('architectures');
    if(selectedArch.includes('single') && selection.some(d=>d.mongo)) throw Error('Single-Pass SQL 不支持 MongoDB。');
    const task_ids=Object.fromEntries(selection.filter(d=>d.ids.length).map(d=>[d.id,d.ids]));
    const payload={
      name:f.get('name'), model_ids:base?[base,...ids.filter(id=>id!==base)]:ids, architectures:selectedArch,
      thinking_mode:f.get('thinking_mode')||'default',thinking_api:f.get('thinking_api')||'template',...syncLevels(),
      dataset_ids:selection.map(d=>d.id),task_ids,python_tool:!vision && !text && f.has('python_tool'),repeats:Number(f.get('repeats')),concurrency:Number(f.get('concurrency')||1),
      max_steps:f.get('max_steps')?Number(f.get('max_steps')):null, max_tokens:Number(f.get('max_tokens')),
      temperature:Number(f.get('temperature')), trial_timeout:Number(f.get('trial_timeout'))
    };
    for(const key of ['max_batch_calls','max_trial_tokens'])if(f.get(key))payload[key]=Number(f.get(key));
    payload.snapshots={
      models:Object.fromEntries(payload.model_ids.map(id=>[id,models.find(m=>m.id===id)?.snapshot_id])),
      // A preset can install a new official bank while this form is open.
      datasets:Object.fromEntries(payload.dataset_ids.map(id=>[id,datasetSnapshots.has(id)?
        datasetSnapshots.get(id):state.datasets.find(d=>d.id===id)?.snapshot_id]))
    };
    const visual=state.datasets.find(d=>d.visual&&payload.dataset_ids.includes(d.id));
    if(visual&&!uncertainRuns.has(form)){
      if(!visual.visual.allow_images)throw Error(projectText('此文档仅限本地查看，未提交。','This document is local only.'));
      const destinations=payload.model_ids.map(id=>models.find(m=>m.id===id)).map(m=>modelLabel(m)+' · '+m.base_url);
      const notice=projectText('确认发送题面及全部裁剪页进行本次评测？模型调用可能计费。','Send the question and all cropped pages for this evaluation? Charges may apply.');
      if(!confirm([notice,visual.name+' · '+visual.revision+' · '+visual.visual.pages.length+projectText(' 页',' pages'),...destinations].join('\n'))){
        throw Error(projectText('未确认图片外发，未提交实验。','Image delivery cancelled.'));
      }
      payload.image_egress=visual.image_manifest_sha256;
    }
    const projectSets=state.datasets.filter(d=>d.project_source&&payload.dataset_ids.includes(d.id));
    if(projectSets.length&&!uncertainRuns.has(form)){
      const targets=payload.model_ids.map(id=>models.find(m=>m.id===id)).map(m=>modelLabel(m)+' · '+m.base_url);
      const notice=projectText('确认本次评测外发？将发送题目和表结构。使用智能体时也可能发送查询结果。','Allow this evaluation to send questions and the schema? Agent runs may also send query results.');
      if(!confirm([notice,...projectSets.map(d=>d.name+' · '+d.revision),...targets].join('\n'))){
        throw Error(projectText('未确认外发，未提交实验。','Submission cancelled. No data was sent.'));
      }
      payload.project_egress=true;
    }
    if(clone?.diagnostic)payload.diagnostic=clone.diagnostic;
    const prompt=syncOcrPrompt(vision,vision?picker.selectedInvoice():null);
    if(prompt)payload.ocr_prompt=prompt;
    const batch=await submitExperiment(form,payload,selection.reduce((n,d)=>n+d.count,0));
    recipe?.complete();
    if(!batch.recovered&&batch.id&&batch.experiments.length&&!watchedRuns.has(batch.id))watchedRuns.set(batch.id,{id:batch.id,done:0,total:batch.experiments.reduce((sum,e)=>sum+e.total,0)});
    location.hash=batch.experiments.length===1?'experiments/'+batch.experiments[0].id:'report/'+batch.id;
  },()=>{
    if(!options.compare)return runBudgetGuard(budgetWarning);
    if(confirmed)return true;
    runReview(form,{...reviewPlan,submit(){
      confirmed=true;
      try{form.requestSubmit();}finally{confirmed=false;}
    }});
    return false;
  });
}
