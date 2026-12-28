// Only an explicit Save persists a recipe across sessions. Drafts are tab-scoped. Both use public IDs, never files, API URLs, keys or prompts.
function recipeKey(){return 'dab.recipes.v1.'+encodeURIComponent(state.username||'');}
function validRecipe(value){
  return value&&Array.isArray(value.models)&&Array.isArray(value.parameters?.architectures)&&
    Array.isArray(value.sets)&&value.sets.every(s=>typeof s?.id==='string'&&Array.isArray(s.ids));
}
// Read the previous single-draft format until the first edit in this tab.
function experimentDrafts(){
  const saved=recallWork('run');
  if(validRecipe(saved))return [{...saved,draftId:1}];
  return Array.isArray(saved)?saved.filter(d=>validRecipe(d)&&Number.isSafeInteger(d.draftId)):[];
}
function savedRecipes(){
  try{
    const items=JSON.parse(localStorage.getItem(recipeKey()));
    return Array.isArray(items)?items.filter(v=>typeof v?.label==='string'&&validRecipe(v)):[];
  }catch{return [];}
}
function bindRecipes(form,picker,chooseMode,update,options){
  const library=$('#run-recipes'),opener=$('#run-library'),name=$('#recipe-name');
  const feedback=$('#run-feedback'),list=$('#recipe-list');
  let pending=false,completed=false,owner=null;
  const status=$('#run-saved');
  const previous=experimentDrafts()[0];
  if(previous&&options.compare&&!options.resume){
    status.textContent='已保留草稿';
    status.title='「'+(previous.name||'未命名实验')+'」已保留。可以在实验模板与草稿中恢复。';
  }
  function persist(drafts){
    const stored=rememberWork('run',drafts.length?drafts:null);
    status.textContent=stored?'已暂存':'仅暂存在内存，刷新后可能丢失';
    status.title='仅在此标签页保留，可从实验模板中恢复或删除。';
    return stored;
  }
  function discard(id){
    persist(experimentDrafts().filter(item=>item.draftId!==id));
    if(owner===id){owner=null;status.textContent='';}
  }
  function snapshot(){
    const parameters=runParameters(form);
    const baseline=$('#baseline').value;
    const models=[...form.querySelectorAll('[name=model_ids]:checked')].map(el=>el.value);
    const sets=picker.selected().map(s=>({id:s.id,ids:s.ids,revision:state.datasets.find(ds=>ds.id===s.id)?.revision}));
    const custom=parameters.thinking_mode==='level'&&[...form.querySelectorAll('[data-level-model]:not([hidden])')].some(row=>
      row.querySelector('.level-path').value!=='reasoning_effort'||row.querySelector('.level-type').value!=='string'||row.querySelector('.level-value').value!==$('#level-preset').value);
    const level=custom?'custom':$('#level-preset')?.value;
    return {source:$('#data-source').value,sets,models,baseline,parameters,level,quick:form.classList.contains('quick-run'),compare:!!options.compare};
  }
  const read=()=>({...snapshot(),name:form.elements.name.value});
  let last=JSON.stringify(read());
  function changed(event){
    if(pending||completed||event?.target&&library.contains(event.target))return;
    pending=true;
    queueMicrotask(()=>{
      pending=false;
      if(completed||!form.isConnected)return;
      const values=read(),fingerprint=JSON.stringify(values);
      if(fingerprint===last)return;
      last=fingerprint;
      const drafts=experimentDrafts();
      if(owner===null)owner=Math.max(Date.now(),drafts.reduce((n,d)=>Math.max(n,d.draftId+1),1));
      const draft={...values,draftId:owner,at:Date.now()};
      persist([draft,...drafts.filter(d=>d.draftId!==owner)]);
      if(!library.hidden)draw();
    });
  }
  function apply(item){
    if(!validRecipe(item)){
      feedback.textContent='此配置不可用，请重新选择模型和题集。';
      return;
    }
    const issues=[];
    if(item.draftId!=null||item.compare){
      options.compare=!!item.compare;
      $('#dialog-title').textContent=options.compare?'发起模型对比':'新建实验';
    }
    chooseMode(false);
    const cfg={...item.parameters};
    if(cfg.thinking_mode==='level'&&item.level==='custom'){
      cfg.thinking_mode='default';
      issues.push('自定义思考参数未保存，已使用接口默认值');
    }
    if(!picker.restore(item.source,item.sets))issues.push('有题集版本已变或题目不可用，已跳过，请核对选题');
    if(['invoice','text'].includes($('#data-source').value))cfg.architectures=[];
    setRunParameters(form,cfg);
    if($('#level-preset')){
      form.querySelectorAll('.level-path').forEach(el=>el.value='reasoning_effort');
      $('#level-preset').value=['low','medium','high'].includes(item.level)?item.level:'medium';
      $('#level-preset').dispatchEvent(new Event('change',{bubbles:true}));
    }
    if(item.name)form.elements.name.value=item.name;
    else if(item.label)form.elements.name.value=item.label+' · '+date(new Date().toISOString());
    const selected=[...form.querySelectorAll('[name=model_ids]')];
    for(const el of selected)el.checked=!el.disabled&&item.models.includes(el.value);
    if(selected.filter(el=>el.checked).length!==item.models.length)issues.push('缺少部分模型，请重新选择');
    if(item.source==='invoice'){
      form.querySelector('[data-rule=reset]')?.click();
      issues.push('已采用题集默认提示词，请核对票据和提示词');
    }
    chooseMode(!!item.quick,item.quick&&item.compare?cfg.repeats:1);
    if(item.baseline&&selected.some(el=>el.checked&&el.value===item.baseline))$('#baseline').value=item.baseline;
    update();
    feedback.textContent=[item.label?'已应用「'+item.label+'」':'已恢复上次未完成的实验',...issues].join(' · ');
    feedback.classList.toggle('warn',!!issues.length);
    toggle(false);
    $('#dialog').scrollTop=0;
    // Resolving a missing connection, changed snapshot or custom setting may
    // change the form. Opening it alone must never rewrite the original draft.
    if(item.draftId!=null){
      owner=item.draftId;
      last=JSON.stringify(read());
      status.textContent='已恢复';
    }else{
      owner=null;
      status.textContent='';
      changed();
    }
  }
  function save(items){
    try{localStorage.setItem(recipeKey(),JSON.stringify(items));}
    catch{feedback.textContent='无法保存模板，请允许站点存储或清理浏览器空间。';return false;}
    draw();
    return true;
  }
  function draw(){
    const items=savedRecipes(),drafts=experimentDrafts().map(d=>({...d,temp:true,label:d.name||'未命名实验'}));
    const rows=[...drafts,...items];
    list.innerHTML=rows.map((item,i)=>
      `<div class="recipe-row"><span><strong>${esc(item.label)}</strong><small>${item.temp?'本页草稿 · '+date(item.at)+' · ':''}${item.quick?'快速':'专业'} · ${item.models.length} 个模型 · ${item.sets.length} 个题集</small></span>
        <button type="button" class="text-btn" data-recipe="${i}" aria-label="${item.temp?'恢复':'应用'}${esc(item.label)}">${item.temp?'恢复':'应用'}</button>
        <button type="button" class="text-btn" data-remove-recipe="${i}" aria-label="删除${esc(item.label)}">删除</button></div>`).join('');
    list.onclick=e=>{
      const b=e.target.closest('button');
      if(!b)return;
      const index=Number(b.dataset.recipe??b.dataset.removeRecipe);
      const i=index-drafts.length,item=rows[index];
      if(!item)return;
      if(b.dataset.recipe!=null){
        if(!uiConfirm('用所选配置替换当前表单吗？请核对模型、题目和预算后再运行。'))return;
        apply(item);
        opener.focus();
      }else if(uiConfirm('确定删除这份'+(i<0?'暂存配置':'模板')+'吗？已运行的实验不受影响。')){
        if(i<0){discard(item.draftId);draw();}
        else save(items.filter((_,n)=>n!==i));
        name.focus();
      }
    };
  }
  function toggle(open){
    opener.setAttribute('aria-expanded',String(open));library.hidden=!open;
    if(open)draw();
  }
  opener.onclick=()=>toggle(library.hidden);
  $('#save-recipe').onclick=()=>{
    feedback.classList.remove('warn');
    const label=name.value.trim();
    if(!label){feedback.textContent='请先填写模板名称。';name.focus();return;}
    const item=snapshot(),items=savedRecipes();
    if(!item.sets.length||!item.models.length||form.querySelector('[type=submit]').disabled||!form.reportValidity()){
      feedback.textContent='请先选择可用模型和题集，并检查运行参数。';return;
    }
    if(items.some(r=>r.label===label)&&!uiConfirm('已存在同名模板，确定更新吗？'))return;
    if(save([{...item,label},...items.filter(r=>r.label!==label)])){
      feedback.textContent='已保存模板「'+label+'」';
      name.value='';
    }
  };
  name.onkeydown=e=>{
    if(e.key==='Enter'&&!e.isComposing){e.preventDefault();$('#save-recipe').click();}
  };
  form.addEventListener('input',e=>{if(!library.contains(e.target))changed();});
  form.addEventListener('click',e=>{
    if(e.target.closest('[data-run-mode], [data-rule], [data-remove-set], .bank-presets button, [data-budget-cover], [data-action=repeat-five], [data-action=all-architectures]'))changed();
  });
  if(options.resume)apply(experimentDrafts()[0]);
  if(options.templates)toggle(true);
  return {changed,complete(){completed=true;if(owner!==null)discard(owner);}};
}
