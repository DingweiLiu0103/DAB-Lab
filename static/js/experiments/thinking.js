const levelPresets={low:'低 · low',medium:'中 · medium',high:'高 · high',custom:'自定义'};
function levelFields(models,cfg){
  const level=cfg.thinking_level||'medium';
  const selected=Object.hasOwn(levelPresets,level)?level:'custom';
  return `<fieldset id="level-settings" hidden disabled>
    <div class="level-head"><label>思考等级<select id="level-preset">${Object.entries(levelPresets).map(([k,v])=>`<option value="${k}" ${k===selected?'selected':''}>${v}</option>`).join('')}</select></label>
    <input id="level-name" aria-label="自定义等级名称" maxlength="32" placeholder="等级名称，如 xhigh" value="${selected==='custom'?esc(level):''}" hidden></div>
    ${models.map(m=>{
      const param=cfg.thinking_params?.[m.id]||{path:'reasoning_effort',value:level};
      return `<div data-level-model="${esc(m.id)}" hidden>
        <strong>${esc(modelLabel(m))}</strong>
        <div class="level-inputs">
          <label>请求参数名<input class="level-path" value="${esc(param.path)}" placeholder="例如 reasoning.effort" maxlength="180" autocomplete="off" spellcheck="false" required></label>
          <label>值类型<select class="level-type"><option value="string">字符串</option><option value="number" ${typeof param.value==='number'?'selected':''}>数字</option></select></label>
          <label>参数值<input class="level-value" maxlength="64" value="${esc(param.value)}" required autocomplete="off" spellcheck="false"></label>
        </div>
        <code class="level-preview"></code>
      </div>`;
    }).join('')}
    <small>用点号表示嵌套字段。只发送上面预览的等级参数，不另加思考开关。参数将随报告保存，请勿填写密钥。</small>
  </fieldset>`;
}
function bindLevels(form){
  const box=form.querySelector('#level-settings');
  if(!box?.querySelectorAll)return ()=>({});
  const preset=box.querySelector('#level-preset'), name=box.querySelector('#level-name');
  const rows=()=>box.querySelectorAll('[data-level-model]');
  let prior=preset.value;
  function sync(){
    const active=form.elements.thinking_mode.value==='level';
    box.disabled=box.hidden=!active;
    name.disabled=name.hidden=preset.value!=='custom';
    name.required=!name.disabled;
    const label=preset.value==='custom'?name.value.trim():preset.value;
    const ids=new Set([...form.querySelectorAll('[name=model_ids]:checked')].map(e=>e.value));
    const params=[];
    for(const row of rows()){
      const id=row.dataset.levelModel;
      row.hidden=!ids.has(id);
      for(const e of row.querySelectorAll('input,select'))e.disabled=row.hidden;
      if(row.hidden)continue;
      const path=row.querySelector('.level-path').value.trim();
      const input=row.querySelector('.level-value'), numeric=row.querySelector('.level-type').value==='number';
      const raw=input.value.trim(),value=numeric?Number(raw):raw;
      input.setCustomValidity(uiText(!raw || (numeric && !Number.isFinite(value))?'请填写有效的等级值':''));
      const preview=path.split('.').reverse().reduce((v,k)=>({[k]:v}),value);
      row.querySelector('code').textContent=path && raw && (!numeric || Number.isFinite(value))?JSON.stringify(preview):'请填写参数名和参数值';
      params.push([id,{path,value}]);
    }
    return active?{thinking_level:label,thinking_params:Object.fromEntries(params)}:{};
  }
  preset.addEventListener('change',()=>{
    for(const row of rows()){
      const value=row.querySelector('.level-value');
      if(preset.value==='custom'){
        if(value.value===prior)value.value='';
      }else{
        row.querySelector('.level-type').value='string';
        value.value=preset.value;
      }
    }
    prior=preset.value;
    sync();
  });
  box.addEventListener('input',sync);
  return sync;
}
