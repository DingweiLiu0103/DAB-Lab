const privateFlags={tools:['工具','Tools'],vision:['图片','Images'],usage:['用量','Usage'],stream:['流式','Streaming']};
function privateSummary(m,test){
  const p=m.private_endpoint;
  if(!p)return '';
  const flags=Object.entries(privateFlags).filter(([k])=>p[k]).map(([,labels])=>projectLabel(...labels));
  const scope=p.scope==='loopback'?projectLabel('本机','Local'):projectLabel('内网','Private network');
  const cost=test?.ok?(test.cost==null?projectLabel('费用未知','Cost unknown'):'$'+esc(test.cost)):'';
  const usage=test?.ok&&!test.usage_known?projectLabel('用量未知','Usage unknown'):'';
  return '<div class="subline">'+[scope,esc(p.context)+' Token',...flags,usage,cost].filter(Boolean).join(' · ')+'</div>';
}
function modelRow(m) {
  const test=ui.connections[m.id];
  const [kind,status]=!m.has_key?['missing','未配置密钥']:test?.pending?['busy','测试中…']:
    test?.error?['error','连接失败']:test?['success','连接正常']:['idle','未测试'];
  const label=m.name||m.model;
  const idLine=[providerName(m),label!==m.model?m.model:'',m.version].filter(Boolean).join(' · ');
  const result=kind==='success'?`<div class="subline" title="${date(test.at)}">${esc(test.seconds)} s · ${date(test.at)}</div>`:'';
  return `<tr class="connection-row">
    <td class="connection-model"><div class="model-name"><span class="model-icon">${icon('model')}</span>
      <div><strong${modelNameAttr(m)}>${esc(label)}</strong>${privateSummary(m,test)}${idLine?`<div class="subline">${esc(idLine)}</div>`:''}</div></div></td>
    <td class="connection-url"><span class="mono">${esc(m.base_url)}</span>${/^http:\/\//i.test(m.base_url)?'<div class="subline transport-warn">HTTP · 传输未加密</div>':''}</td>
    <td class="connection-status" role="status"><span class="test-state ${kind}">${status}</span>${result}
      ${test?.error?`<details data-preserve="error-${esc(m.id)}"><summary>查看原因</summary><div>${esc(test.error)}</div></details>`:''}</td>
    <td class="connection-actions"><div class="row-actions">
      ${m.has_key?action('并发测试','benchmark-model',m.id,'text-btn'):''}
      ${m.has_key?`<button type="button" class="text-btn" data-action="test-model" data-id="${esc(m.id)}" title="向模型发送一次简短请求" ${test?.pending?'disabled':''}>${test?.error?'重新测试':'测试连接'}</button>`:''}
      <button type="button" class="btn small" data-action="edit-model" data-id="${esc(m.id)}" ${test?.pending?'disabled':''}>${icon('edit')}${m.has_key?'编辑':'配置密钥'}</button>
    </div></td></tr>`;
}
function modelsPage() {
  const add=action(uiLocale()==='en'?'LoRA jobs':'LoRA 微调','sft-jobs')+
    action(uiLocale()==='en'?'Private rollout':'私有端点发布','private-rollout')+
    action(icon('plus')+'添加模型','add-model','','btn primary');
  if(!state.models.length) return heading('模型连接',add)+empty('还没有模型','选择供应商并配置模型后即可开始评测。');
  const query=ui.modelSearch.trim().toLowerCase();
  const visible=state.models.filter(m=>[m.name,m.model,m.version,m.base_url,providerName(m)].join(' ').toLowerCase().includes(query));
  return heading('模型连接',add)+`<section class="panel records model-records">
    <div class="filters"><span class="model-count" role="status">${query?'匹配 '+visible.length+' / '+state.models.length:'共 '+state.models.length} 个连接</span>
      <label class="search-box">${icon('search')}<input id="model-search" type="search" placeholder="搜索模型或接口" aria-label="搜索模型或接口" value="${esc(ui.modelSearch)}"></label>
    </div>
    ${visible.length?`<div class="connections">
    <table aria-label="模型连接"><thead><tr><th>模型</th><th>接口地址</th><th>测试状态</th><th class="numeric">操作</th></tr></thead>
    <tbody>${visible.map(modelRow).join('')}</tbody></table></div>`:empty('没有匹配的模型','请尝试其他型号、版本或接口地址。',action('清除搜索','clear-model-search','','btn small'))}</section>`;
}

function providerName(model){
  return state.capabilities?.providers?.[model.provider||'custom']?.name||'自定义';
}
function bindProviderForm(form,model,catalog){
  const select=form.provider, url=form.base_url, key=form.api_key;
  const choices=$('#provider-models'), list=$('#provider-fetch'), note=$('#provider-note');
  let revision=0;
  const fill=ids=>{choices.innerHTML=ids.map(v=>`<option value="${esc(v)}"></option>`).join('');};
  function sync(changed){
    revision++;
    const spec=catalog[select.value], preset=select.value!=='custom';
    if(changed){
      url.value=spec.url;key.value='';form.model.value='';
      form.namedItem('name').value='';form.version.value='';
      form.price_configured.checked=false;
      form.price_configured.dispatchEvent(new Event('change'));
      form.input_price.value=form.output_price.value='0';
    }
    $('#private-profile').hidden=preset;
    if(changed)$('#private-scope').value='';
    $('#private-scope').dispatchEvent(new Event('change'));
    url.readOnly=preset&&!spec.region;
    list.hidden=!preset;list.disabled=false;
    fill(spec.models);
    form.model.placeholder=select.value==='ark'?'模型 ID 或 ep- 接入点 ID':spec.models[0]||'输入模型 ID';
    note.textContent=spec.region?'密钥须与地域一致。也可填写同地域的百炼业务空间专属地址。':preset?'可手动输入模型 ID，或用密钥获取列表。':'支持 vLLM 等兼容 Chat Completions 的服务。';
    url.dispatchEvent(new Event('input'));
    key.required=!model.has_key||select.value!==(model.provider||'custom')||url.value!==model.base_url;
    key.placeholder=key.required?'输入该供应商的密钥':'留空保留已保存的密钥';
  }
  select.onchange=()=>sync(true);
  for(const input of [key,url])input.addEventListener('input',()=>{
    revision++;list.disabled=false;list.textContent='获取模型列表';
    fill(catalog[select.value].models);
    key.required=!model.has_key||select.value!==(model.provider||'custom')||url.value.trim().replace(/\/+$/,'')!==model.base_url;
  });
  list.onclick=async()=>{
    if(!url.reportValidity()||!key.reportValidity())return;
    const ticket=++revision;
    list.disabled=true;list.textContent='获取中…';
    try{
      const data=await api('/api/models/list',{id:model.id,provider:select.value,base_url:url.value.trim(),api_key:key.value});
      if(ticket!==revision||!list.isConnected)return;
      fill(data.models);
      note.textContent='已获取 '+data.models.length+' 个模型，可输入关键词筛选。';
      form.model.focus();
      form.model.select();
      try{form.model.showPicker?.();}catch{}
    }catch(error){
      if(ticket===revision)note.textContent=error.message+'。也可手动输入模型 ID。';
    }finally{
      if(ticket===revision){list.disabled=false;list.textContent='获取模型列表';}
    }
  };
  sync(false);
}
function modelForm(id) {
  const catalog=state.capabilities?.providers||{custom:{name:'自定义 · OpenAI 兼容',url:'',models:[]}};
  const m=state.models.find(x=>x.id===id)||{};
  modal(id?'编辑模型':'添加模型',`<form id="modal-form" class="connection-form">
    <div class="form-grid">
      <label class="field wide">模型供应商<select name="provider">${Object.entries(catalog).map(([k,p])=>`<option value="${esc(k)}" ${k===(m.provider||'custom')?'selected':''}>${esc(p.name)}</option>`).join('')}</select></label>
      <label class="field wide">接口地址<input name="base_url" type="url" required spellcheck="false" value="${esc(m.base_url)}" placeholder="https://api.example.com/v1"></label>
      <label class="field wide">API Key<input name="api_key" type="password" autocomplete="new-password" ${!m.has_key?'required':''} placeholder="${m.has_key?'留空保留已保存的密钥':'输入密钥'}">
        <small id="key-transport">密钥在本机加密保存。</small></label>
      <div class="field provider-id"><div><label for="provider-model">模型 ID</label><button class="text-btn" type="button" id="provider-fetch">获取模型列表</button></div>
        <input id="provider-model" name="model" list="provider-models" required spellcheck="false" maxlength="200" autocomplete="off" value="${esc(m.model)}"><datalist id="provider-models"></datalist></div>
      <label class="field">显示名称<input name="name" maxlength="120" value="${esc(m.name)}" placeholder="默认使用模型 ID"></label>
      <small class="wide" id="provider-note" role="status"></small>
    </div>
    <details class="advanced"><summary>版本与计费${m.price_configured?'<small>已设置单价</small>':''}</summary>
      <div class="form-grid">
        <label class="field wide">版本标签<input name="version" maxlength="120" value="${esc(m.version)}" placeholder="快照日期或部署版本"></label>
        <label class="field">输入单价<input name="input_price" type="number" min="0" step="any" value="${esc(m.input_price??0)}"></label>
        <label class="field">输出单价<input name="output_price" type="number" min="0" step="any" value="${esc(m.output_price??0)}"></label>
      </div>
      <label class="check simple"><input type="checkbox" name="price_configured" ${m.price_configured?'checked':''}>按以上单价估算费用（美元 / 百万 Token）</label>
    </details>
    <details class="advanced" id="private-profile" ${m.private_endpoint?'open':''}>
      <summary>${projectLabel('私有推理端点（可选）','Private inference endpoint (optional)')}</summary>
      <small>${projectLabel('填写 IP 地址和版本标签，按服务实际能力勾选。保存时不发送请求。','Use an IP address and version label. Declare supported features. Saving sends no probe.')}</small>
      <div class="form-grid">
        <label class="field">${projectLabel('端点范围','Endpoint scope')}<select id="private-scope">
          <option value="">${projectText('普通连接','Standard connection')}</option>
          <option value="loopback">${projectText('本机回环','Loopback')}</option>
          <option value="private">${projectText('内网','Private network')}</option>
        </select></label>
        <label class="field">${projectLabel('上下文 Token 上限','Context limit in tokens')}<input id="private-context" type="number" required min="512" max="100000000" value="${esc(m.private_endpoint?.context??'')}"></label>
        ${Object.entries(privateFlags).map(([k,labels])=>`<label class="check simple"><input type="checkbox" id="private-${k}" ${m.private_endpoint?.[k]?'checked':''}>${projectLabel(...labels)}</label>`).join('')}
      </div>
    </details>${formActions('保存')}</form>`);
  const form=$('#modal-form').elements;
  const transportHint=()=>{
    const insecure=/^http:\/\//i.test(form.base_url.value.trim());
    const hint=$('#key-transport');
    hint.classList.toggle('transport-warn',insecure);
    hint.textContent=insecure?'当前接口使用 HTTP，密钥和输入内容将以明文传输。建议使用 HTTPS。':'密钥在本机加密保存。';
  };
  form.base_url.addEventListener('input',transportHint);
  transportHint();
  const requirePrices=()=>{form.input_price.required=form.output_price.required=form.price_configured.checked;};
  form.price_configured.addEventListener('change',requirePrices);
  requirePrices();
  if (m.has_key) {
    form.base_url.addEventListener('input',()=>{
      form.api_key.required=form.base_url.value.trim().replace(/\/+$/,'')!==m.base_url;
      form.api_key.placeholder=form.api_key.required?'更换地址后需重新输入密钥':'留空保留已保存的密钥';
    });
  }
  const scope=$('#private-scope');
  scope.value=m.private_endpoint?.scope||'';
  scope.onchange=()=>{
    for(const field of $$('#private-profile input'))field.disabled=!scope.value;
    if(scope.value)form.version.closest('details').open=true;
    form.version.required=!!scope.value;
  };
  bindProviderForm(form,m,catalog);
  bindForm(async f=>{
    const data=Object.fromEntries(f);
    data.private_endpoint=scope.value?{scope:scope.value,context:$('#private-context').valueAsNumber,
      ...Object.fromEntries(Object.keys(privateFlags).map(k=>[k,$('#private-'+k).checked]))}:null;
    data.model=data.model.trim();
    data.name=data.name.trim()||data.model;
    data.input_price ||= '0';
    data.output_price ||= '0';
    const saved=await api('/api/models',{...data,id,price_configured:f.has('price_configured')});
    delete ui.connections[id];
    if(!modelParent)toast('已保存模型连接');
    return saved;
  });
}
