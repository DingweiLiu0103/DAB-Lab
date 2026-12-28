// Only exact, locally available published versions may be forked. No question
// content is added to the assistant prompt or used to select a model endpoint.
function supplementDataset(scope){
  return state.datasets?.find(d=>d.id===scope.id&&d.revision&&d.revision===scope.revision&&
    ['scenario-text','scenario-table'].includes(d.source)&&d.task_count<100);
}
function supplementModels(run,ids){
  if(!run||!ids.length)return [];
  const models=ids.map(id=>state.models.find(m=>m.id===id&&m.has_key));
  const same=models.every(m=>m&&run.models.some(old=>old.id===m.id&&
    ['model','base_url','version','provider'].every(key=>(old[key]||'')===(m[key]||''))));
  return same?models:[];
}
function supplementSource(data,draftId){
  return data?.turns.findLast(t=>t.attachment?.draft_id===draftId&&t.references?.some(r=>r.kind==='experiment'));
}
function retestPlan(data,id){
  const item=data.actions.findLast(a=>a.embedded&&a.status==='approved'&&a.result.dataset_id===id);
  if(!item)return null;
  const source=supplementSource(data,item.preview.draft_id);
  if(!source)return null;
  const run=state.experiments.find(e=>e.id===source.references.find(r=>r.kind==='experiment').id);
  const models=supplementModels(run,source.references.filter(r=>r.kind==='model').map(r=>r.id));
  if(!models.length)return null;
  const batch=run.batch_id?state.experiments.filter(e=>e.batch_id===run.batch_id):[run];
  const modes=new Set(batch.map(e=>e.config.thinking_mode));
  const config={...run.config,python_tool:batch.some(e=>e.config.python_tool)};
  if(modes.has('on')&&modes.has('off'))config.thinking_mode='compare';
  const architectures=[...new Set(batch.map(e=>e.config.architecture))];
  return {models,config,architectures};
}
function retestModels(data,id){
  return retestPlan(data,id)?.models||[];
}
function retestChanges(form,plan,architectures,models){
  const original=plan.config,inputs=form.elements;
  const labels={thinking_mode:'思考模式',thinking_api:'参数格式',repeats:'重复次数',concurrency:'并发数',
    max_tokens:'输出上限',max_steps:'循环轮数',max_trial_tokens:'累计停止线',max_batch_calls:'调用预算',
    trial_timeout:'超时',temperature:'温度'};
  const changed=[];
  if(models.map(m=>m.id).join()!==plan.models.map(m=>m.id).join())changed.push('模型或基线');
  if([...architectures].sort().join()!==[...plan.architectures].sort().join())changed.push('架构');
  for(const [key,label] of Object.entries(labels)){
    const input=inputs[key];
    if(!input||input.disabled)continue;
    if(key==='thinking_api'&&['default','level'].includes(inputs.thinking_mode.value))continue;
    if(String(original[key]??'')!==input.value)changed.push(label);
  }
  if(!!original.python_tool!==(!inputs.python_tool.disabled&&inputs.python_tool.checked))changed.push('Python 工具');
  return changed;
}
function retestInstruction(plan){
  const {models,config:c,architectures}=plan;
  const settings={architectures,thinking_mode:c.thinking_mode,thinking_api:c.thinking_api,repeats:c.repeats,
    concurrency:c.concurrency,max_tokens:c.max_tokens,max_steps:c.max_steps,max_batch_calls:c.max_batch_calls};
  const params=Object.fromEntries(Object.entries(settings).filter(([,v])=>v!=null));
  if(uiLocale()==='en')return ' to retest all questions with the '+models.length+
    ' referenced models in order. Request approval with these settings: '+JSON.stringify(params)+
    '. Original temperature: '+c.temperature+'. Timeout: '+c.trial_timeout+
    ' seconds per question. If any settings are unsupported or the budget is insufficient, explain and wait for confirmation.';
  return '，使用引用的 '+models.length+' 个模型按顺序复测全部题目，按原参数 '+JSON.stringify(params)+
    ' 生成申请。原温度 '+c.temperature+'，单题超时 '+c.trial_timeout+' 秒。如工具不支持原设置或预算不足，请说明差异并等待确认。';
}
function supplementChoices(report,review){
  const choices=[];
  const panels=review?[review.panel]:questionPanels(report);
  for(const panel of panels){
    if(panel.history||panel.names)continue;
    collect(panel,false);
    if(!review&&panel.b)collect(panel,true);
  }
  return choices.sort((a,b)=>b.weak-a.weak);

  function collect(panel,reverse){
    const {g}=panel;
    const models=review?review.models:[panel.a,panel.b].filter(Boolean);
    const target=reverse?panel.a:models.at(-1);
    const run=state.experiments.find(e=>e.id===target.experiment_id);
    if(run?.status!=='completed')return;
    const rows=review?(review.view.chosen.size?review.rows.filter(r=>review.view.chosen.has(r.key)):review.visible):reviewRows(panel,reverse);
    for(const scope of g.scope){
      const ds=supplementDataset(scope);
      if(!ds)continue;
      const all=rows.filter(r=>r.a.dataset_id===ds.id&&r.prompt);
      if(!all.length)continue;
      const wrong=all.filter(r=>r.wrong);
      const losses=wrong.filter(r=>r.change==='loss'&&!r.missing&&!r.errors);
      if(reverse&&!wrong.length)continue;
      const sets=[];
      if(losses.length)sets.push(['退步题',losses]);
      if(wrong.length&&wrong.length!==losses.length)sets.push(['答错的题目',wrong]);
      const selected=review?.view.chosen.size;
      const coverage=[selected?'勾选题目':review?'当前筛选结果':'扩展已测题型',all];
      if(selected)sets.unshift(coverage);
      else if(all.length>wrong.length)sets.push(coverage);
      const ids=models.filter(m=>m.experiment_id===run.id).map(m=>m.model_id);
      const name=ds.name+scenarioRevision(ds);
      const label=modelLabel(target)+' · '+name+' · '+arch[g.architecture]+thinkingSuffix(g);
      choices.push({ds,run,target,models:supplementModels(run,ids),sets,label,weak:wrong.length});
    }
  }
}
function supplementButton(report,review=null){
  if(route.demo||route.history||!report?.groups?.some(g=>g.scope?.some(supplementDataset)))return '';
  const choices=supplementChoices(report,review);
  if(!choices.length)return '';
  return action(review?'据此补题':choices.some(c=>c.weak)?'针对弱项补题':'扩展题型',
    'assistant-supplement',review?'selection':'','text-btn supplement-link');
}
async function assistantSupplement(id){
  let report=reportView.result;
  const review=id==='selection'?reviewState():null;
  if(route.page==='assistant'){
    const run=state.experiments.find(e=>e.id===id);
    if(!run)throw Error('实验已变化，请重新打开报告。');
    report=await api('/api/reports',{experiment_ids:[id],baseline_id:run.models[0].id});
    if(route.page!=='assistant'||$('#dialog').open)return;
  }
  const choices=supplementChoices(report,review);
  if(!choices.length)throw Error('仅可基于当前已发布的场景版本补题。题集需少于 100 题。');
  modal('补题复测',`<form id="modal-form" class="agent-dialog supplement-form">
    <label class="field" ${choices.length>1?'':'hidden'}>评测对象与题集<select id="extra-target">${choices.map((c,i)=>`<option value="${i}">${esc(c.label)}</option>`).join('')}</select></label>
    <p id="extra-summary"></p>
    <div class="supplement-fields"><label class="field">参考范围<select id="extra-scope"></select></label>
      <label class="field">追加题数<input id="extra-count" name="count" type="number" min="1" required value="3"></label></div>
    <ol id="extra-questions"></ol><p class="helper" id="extra-plan" aria-live="polite"></p>
    <p class="helper" id="extra-privacy"></p>
    ${formActions('创建副本并填入助手')}
  </form>`);
  const target=$('#extra-target'),scope=$('#extra-scope'),count=$('#extra-count');
  const current=()=>choices[target.selectedIndex];
  function display(){
    const {ds,sets,models,target:model}=current(),rows=sets[scope.selectedIndex][1];
    $('#extra-summary').textContent=ds.name+scenarioRevision(ds)+' · 为 '+modelLabel(model)+' 补题';
    $('#extra-questions').innerHTML=rows.map(r=>`<li><b>${esc(r.a.task_id)}</b> ${esc(r.prompt.question)}
      ${r.prompt.tags?.length?`<small>${esc(r.prompt.tags.join(' · '))}</small>`:''}</li>`).join('');
    $('#extra-plan').textContent='将完整复制 '+fmt(ds.task_count)+' 题，原题集和成绩保留。'+(models.length?
      '发布后可用 '+models.map(modelLabel).join(' / ')+' 复测。':'原模型连接已变化，发布后请重新选择。');
    $('#extra-privacy').textContent='下一步只填入消息。发送后，助手可读取副本的全部题目、'+
      (ds.source==='scenario-text'?'标准答案与评分规则。':'表结构和参考 SQL，不含原始表格行。');
  }
  function change(){
    const {ds,sets}=current();
    scope.innerHTML=sets.map(([name,rows],i)=>`<option value="${i}">${name} · ${fmt(rows.length)} 题</option>`).join('');
    count.max=Math.min(20,100-ds.task_count);
    count.value=Math.min(Number(count.max),Number(count.value)||3);
    display();
  }
  target.onchange=change;
  scope.onchange=display;
  change();
  bindForm(async form=>{
    const {ds,run,models,sets,target:model,weak}=current();
    const [label,rows]=sets[scope.selectedIndex],ids=rows.map(r=>r.a.task_id);
    const doc=await scenarioApi('copy',{dataset_id:ds.id,revision:ds.revision,reference_experiment_id:run.id});
    const refs=[{kind:'experiment',id:run.id,name:run.name},...models.map(m=>({kind:'model',id:m.id,name:m.name}))];
    const prompt=uiLocale()==='en'?
      (weak?'Address weaknesses':'Expand question types')+' using the referenced experiment for '+modelLabel(model)+
      ' ('+uiText(label)+', IDs '+ids.join(', ')+'). Write '+form.get('count')+
      ' distinct questions covering relevant rules and edge cases. Read only the specified questions in the copy. Keep the originals, append and verify the new questions, then request publication. Wait for my review. Do not start evaluation.':
      `请${weak?'针对弱项补题':'扩展题型'}。参考引用实验中「${modelLabel(model)}」的${label}（题号 ${ids.join('、')}），设计 ${form.get('count')} 道不同的新题，覆盖相关规则和边界情况。只读取副本中的指定题号，保留全部原题，追加新题并校验后申请发布。等我核对，先不要启动评测。`;
    assistantContext(prompt,refs,{id:doc.id,version:doc.version,title:doc.title,task_count:doc.tasks.length},true);
  },canFillAssistant);
}
