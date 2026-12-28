function runModelChoice(m,checked){
  return `<label class="check"><input type="checkbox" name="model_ids" value="${esc(m.id)}" ${m.has_key?'':'disabled'} ${checked&&m.has_key?'checked':''}><span class="check-label"${modelNameAttr(m)}>${esc(modelLabel(m))}</span><span class="check-meta">${m.has_key?esc(m.provider&&m.provider!=='custom'?providerName(m):m.model):'需先配置密钥'}</span></label>`;
}
function bindRunConnections(form,models,update){
  const connect=$('#run-connect');
  if(!connect)return;
  function attach(saved){
    const index=models.findIndex(m=>m.id===saved.id);
    if(index===-1)models.push(saved);else models[index]=saved;
    const row=[...form.querySelectorAll('[name=model_ids]')].find(input=>input.value===saved.id);
    if(row)row.closest('label').outerHTML=runModelChoice(saved,true);
    else form.querySelector('.model-choices').insertAdjacentHTML('beforeend',runModelChoice(saved,true));
    const box=$('#level-settings');
    if(box){
      const level=[...box.querySelectorAll('[data-level-model]')].find(el=>el.dataset.levelModel===saved.id);
      if(level)level.querySelector('strong').textContent=modelLabel(saved);
      else{
        const fragment=document.createElement('template');
        fragment.innerHTML=levelFields([saved],{thinking_level:$('#level-preset').value});
        box.lastElementChild.before(fragment.content.querySelector('[data-level-model]'));
      }
    }
    const performance=$('#performance-panel');
    if(performance?.childElementCount){
      const choices=performance.querySelector('[name=connection]');
      if(choices){
        let option=[...choices.options].find(o=>o.value===saved.id);
        if(!option){option=new Option(modelLabel(saved),saved.id);choices.add(option);}
        option.textContent=modelLabel(saved);
        option.dataset.snapshot=saved.snapshot_id;
      }else benchmarkForm(saved.id,performance);
    }
    connect.textContent='添加模型';
    $('#run-feedback').textContent='已保存并选中 '+modelLabel(saved);
    update();
  }
  connect.onclick=()=>configureInPlace(attach,models.some(m=>m.has_key)?undefined:models[0]?.id);
  const performance=$('#performance-panel');
  if(performance)performance.addEventListener('click',e=>{
    if(!e.target.closest('[data-connect-load]'))return;
    configureInPlace(saved=>{attach(saved);setGuideHelp();},models[0]?.id);
  });
}

function runBudgetGuard(estimate){
  if(!estimate||!estimate.shortfall)return true;
  if(uiLocale()==='en')return confirm('Planned trials: '+estimate.attempts+'. Call limit: '+estimate.limit+'. '+uiText(estimate.shortfall)+' Results may be incomplete. Run with the current limit?');
  return uiConfirm(`计划 ${estimate.attempts} 次试验，调用上限为 ${estimate.limit} 次。${estimate.shortfall}结果可能不完整。仍按原上限运行吗？`);
}
const recipeFields=['repeats','concurrency','thinking_mode','thinking_api','trial_timeout','max_steps','temperature','max_tokens','max_batch_calls','max_trial_tokens'];
function runParameters(form){
  const cfg={};
  for(const key of recipeFields)if(form.elements[key])cfg[key]=form.elements[key].value;
  cfg.architectures=[...form.querySelectorAll('[name=architectures]:checked')].map(el=>el.value);
  cfg.python_tool=form.elements.python_tool.checked;
  return cfg;
}
function setRunParameters(form,cfg){
  for(const key of recipeFields)if(form.elements[key]&&cfg[key]!=null)form.elements[key].value=cfg[key];
  for(const choice of form.querySelectorAll('[name=architectures]'))choice.checked=cfg.architectures?.includes(choice.value);
  form.elements.python_tool.checked=!!cfg.python_tool;
}
function runToolbar(){
  return `<div class="run-toolbar">
    <div class="run-modes" role="group" aria-label="配置方式">
      <button type="button" data-run-mode="quick">快速评测</button><button type="button" data-run-mode="pro">专业评测</button>
    </div>
    <span class="run-library"><small id="run-saved"></small><button class="text-btn" type="button" id="run-library" aria-controls="run-recipes" aria-expanded="false">实验模板与草稿</button></span>
  </div>
  <div class="helper" role="status" id="run-feedback"></div>
  <section id="run-recipes" hidden>
    <div class="recipe-save"><input aria-label="模板名称" maxlength="48" placeholder="给配置起个名字" id="recipe-name"><button class="btn small" type="button" id="save-recipe">保存为模板</button></div>
    <small>仅在本浏览器保存模型、选题和运行参数。不会保存密钥、文件或自定义提示词。</small>
    <div id="recipe-list"></div>
  </section>
  <div id="quick-plan" class="helper" hidden></div>`;
}
function recommendedPlan(source){
  if(source==='invoice')return ['vision','视觉识别 · 每份票据一次调用'];
  if(source==='text')return ['text','文本直答 · 每题一次调用'];
  if(source==='demo'||source==='table')return ['single','Single-Pass SQL · 每题一次调用'];
  return ['react','ReAct · 每题最多 5 轮'];
}
function bindRunMode(form,quick,update){
  const buttons=[...form.querySelectorAll('[data-run-mode]')];
  let pro=null,quickRepeats=1;
  function choose(simple,restored){
    if(restored!==undefined)quickRepeats=[1,3,5].includes(Number(restored))?Number(restored):1;
    if(simple&&!pro){
      pro=runParameters(form);
      setRunParameters(form,{...pro,thinking_mode:'default',thinking_api:'auto',repeats:quickRepeats,concurrency:1,max_steps:5,
        trial_timeout:600,temperature:0,max_tokens:4096,python_tool:false});
    }else if(!simple&&pro){
      quickRepeats=Number(form.elements.repeats.value);
      pro.max_batch_calls=form.elements.max_batch_calls.value;
      setRunParameters(form,pro);
      pro=null;
    }
    form.classList.toggle('quick-run',simple);
    for(const b of buttons)b.setAttribute('aria-pressed',String((b.dataset.runMode==='quick')===simple));
    $('#quick-plan').hidden=!simple;
    update();
  }
  form.addEventListener('invalid',e=>{
    if(form.classList.contains('quick-run')&&e.target.closest('details.advanced'))choose(false);
  },true);
  for(const button of buttons)button.onclick=()=>choose(button.dataset.runMode==='quick');
  choose(quick);
  return choose;
}
